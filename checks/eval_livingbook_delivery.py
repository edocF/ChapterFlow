"""Langfuse experiment: can Livingbook reliably deliver a saved first chapter, and what does it cost?

Each dataset item runs through the normal book HTTP API in an isolated storage root with its own
model-call budget. Code evaluators (no judge model) record delivery, failure type, model calls and
tokens as Langfuse scores; Langfuse itself shows latency and cost per item and per run.
"""

import argparse
import asyncio
import json
import math
import sys
import time
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import AIMessage
from opentelemetry import propagate

from chapterflow.agent.factory import make_chat_model
from chapterflow.api.app import create_app
from chapterflow.config import load_config
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from chapterflow.tracing import flush_langfuse, get_langfuse_client, init_langfuse

DATASET = "livingbook-delivery"
ITEMS = [
    {
        "id": "first-chapter-async-loops",
        "input": {
            "title": "Python 异步入门",
            "goal": "我会写普通 Python 函数和循环。希望理解 async/await，并逐步学会限制并发请求数量。",
            "message": "请直接写第一章，只交付一章。用中文，约五分钟，主题是事件循环和 await。读者会写普通 Python 函数和循环，"
            "最终目标是限制并发请求数量。用一个无需联网的可运行 asyncio 示例，包含一道单选题和一道开放解释题。"
            "先讲等待时任务怎样交替，暂不讲并发限制。例子、练习和解析应精炼。需求已明确。",
        },
        "metadata": {"kind": "first_chapter", "topic": "python-async", "learner": "loops"},
    },
    {
        "id": "first-chapter-exceptions-loops",
        "input": {
            "title": "Python 异常处理",
            "goal": "我会写循环，希望能写出「输入错误时提示并重试」的程序。",
            "message": "请直接写第一章，只交付一章。用中文，约五分钟，主题是 try/except 捕获 ValueError。读者会写循环，"
            "目标是写出输入错误时提示并重试、合法输入后退出的程序。用一个可运行示例，包含一道单选题和一道开放解释题。"
            "例子、练习和解析应精炼。需求已明确。",
        },
        "metadata": {"kind": "first_chapter", "topic": "python-exceptions", "learner": "loops"},
    },
    {
        "id": "first-chapter-sqlite-beginner",
        "input": {
            "title": "SQLite 查询入门",
            "goal": "我会用 Excel 筛选数据，没写过 SQL。希望能用 SELECT 从一张表里按条件查询和排序。",
            "message": "请直接写第一章，只交付一章。用中文，约五分钟，主题是 SELECT、WHERE 和 ORDER BY。读者没写过 SQL，"
            "熟悉 Excel 筛选。用一张小表的可运行 sqlite3 示例，包含一道单选题和一道开放解释题。例子、练习和解析应精炼。需求已明确。",
        },
        "metadata": {"kind": "first_chapter", "topic": "sqlite-select", "learner": "beginner"},
    },
]


class CallRecorder(AsyncCallbackHandler):
    """Callback cap plus per-call facts for scoring."""

    def __init__(self, limit):
        self.limit = limit
        self.calls = []
        self._starts = {}

    async def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        if len(self.calls) >= self.limit:
            raise RuntimeError("Evaluation safety budget reached")
        self._starts[run_id] = time.monotonic()

    async def on_llm_end(self, response, *, run_id, **kwargs):
        started = self._starts.pop(run_id, time.monotonic())
        msg = response.generations[0][0].message if response.generations and response.generations[0] else None
        if not isinstance(msg, AIMessage):
            return
        usage = msg.usage_metadata or {}
        self.calls.append({
            "finish_reason": msg.response_metadata.get("finish_reason", "unknown"),
            "seconds": round(time.monotonic() - started, 1),
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "cache_read_tokens": (usage.get("input_token_details") or {}).get("cache_read", 0),
            "reasoning_tokens": (usage.get("output_token_details") or {}).get("reasoning", 0),
            "tools": [call["name"] for call in msg.tool_calls],
            "invalid_tool_calls": len(msg.invalid_tool_calls),
        })
        call = self.calls[-1]
        print(f"  call {len(self.calls)}: {call['finish_reason']}, {len(call['tools'])} tools, "
              f"in {call['input_tokens']} / out {call['output_tokens']}", flush=True)


def estimate_rmb(input_tokens: int, cache_read_tokens: int, output_tokens: int) -> tuple[float, float]:
    """Compute deepseek-flash cost in RMB (peak, off-peak) from token counts."""
    miss = max(0, input_tokens - cache_read_tokens)
    peak = round((miss * 2.0 + cache_read_tokens * 0.04 + output_tokens * 8.0) / 1_000_000, 4)
    offpeak = round((miss * 1.0 + cache_read_tokens * 0.02 + output_tokens * 4.0) / 1_000_000, 4)
    return peak, offpeak


def classify(output):
    if output["delivered"]:
        return "none"
    error = (output.get("error") or "").lower()
    reasons = output["finish_reasons"]
    if output["turn_status"] == "waiting":
        return "asked_user"
    if output["turn_status"] == "timeout":
        return "timeout"
    if "budget" in error:
        return "budget"
    if reasons.get("error"):
        return "provider_error"
    if reasons.get("length"):
        return "truncated"
    if output["invalid_tool_calls"]:
        return "invalid_tool_call"
    if "sandbox" in error:
        return "sandbox"
    return "other"


def make_task(run_root: Path, limit: int, timeout: int):
    async def deliver(*, item, **_):
        data = item["input"] if isinstance(item, dict) else item.input
        meta = (item.get("metadata") if isinstance(item, dict) else item.metadata) or {}
        root = run_root / f"{meta.get('topic', 'item')}-{uuid.uuid4().hex[:6]}"
        root.mkdir(parents=True)
        config = load_config()
        base = config.storage_root
        if config.sandbox.host_storage_root:
            config.sandbox.host_storage_root = config.sandbox.host_storage_root.rstrip("/") + "/" + root.relative_to(base).as_posix()
        config.storage.root = root
        config.checkpoint.sqlite_path = None
        recorder = CallRecorder(limit)
        chat_model = make_chat_model(config, max_retries=0).model_copy(update={"callbacks": [recorder]})
        output = {"delivered": False, "turn_status": "not_started", "error": None, "book_id": None, "chapters": 0}
        print(f"Item {meta.get('topic')}: artifacts in {root}", flush=True)
        start = time.monotonic()
        try:
            async with asyncio.timeout(timeout):
                store = LibraryStore(config.library_path)
                await store.setup()
                async with open_checkpointer(config.checkpoint_path) as saver:
                    agent = make_livingbook_agent(config, chat_model, saver, store, user_input=True)
                    runtime = AgentRuntime(agent)
                    app = create_app(config=config, runtime=runtime)
                    session = None
                    try:
                        headers: dict[str, str] = {}
                        propagate.inject(headers)
                        async with app.router.lifespan_context(app), AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1", headers=headers) as client:
                            created = await client.post("/books", json={"title": data["title"], "goal": data["goal"]})
                            created.raise_for_status()
                            book = created.json()
                            output["book_id"], session = book["book_id"], book["session_key"]
                            started = await client.post(f"/books/{book['book_id']}/turns", json={"required_output": "book", "message": data["message"]})
                            started.raise_for_status()
                            turn = runtime.active_turn
                            assert turn is not None
                            output["turn_status"] = "running"
                            await turn.wait()
                            output["turn_status"] = turn.status
                            catalog = await store.get_book_catalog(book["book_id"])
                            output["chapters"] = len(catalog["chapters"]) if catalog else 0
                            output["delivered"] = turn.status == "completed" and output["chapters"] >= 1
                            if not output["delivered"]:
                                output["error"] = turn.error or (turn.result or "")[:500]
                    finally:
                        if session:
                            binding = (await agent.inspect_state(session)).values.get("sandbox")
                            if binding:
                                try:
                                    await agent.sandbox.destroy(session, binding)
                                except Exception as error:
                                    print(f"  sandbox cleanup: {type(error).__name__}", flush=True)
                        await agent.close()
        except TimeoutError:
            output.update(turn_status="timeout", error=f"Timed out after {timeout}s")
        except Exception as error:
            output["error"] = f"{type(error).__name__}: {str(error)[:300]}"
        calls = recorder.calls
        input_tokens = sum(call["input_tokens"] for call in calls)
        output_tokens = sum(call["output_tokens"] for call in calls)
        cache_read_tokens = sum(call["cache_read_tokens"] for call in calls)
        cost_peak, cost_offpeak = estimate_rmb(input_tokens, cache_read_tokens, output_tokens)
        output.update(
            elapsed_seconds=round(time.monotonic() - start, 1),
            model_calls=len(calls),
            finish_reasons=dict(Counter(call["finish_reason"] for call in calls)),
            invalid_tool_calls=sum(call["invalid_tool_calls"] for call in calls),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            reasoning_tokens=sum(call["reasoning_tokens"] for call in calls),
            cost_rmb_peak=cost_peak,
            cost_rmb_offpeak=cost_offpeak,
            tool_counts=dict(Counter(name for call in calls for name in call["tools"])),
        )
        output["failure_type"] = classify(output)
        (root / "eval-output.json").write_text(json.dumps({**output, "calls": calls}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Item {meta.get('topic')}: delivered={output['delivered']} failure={output['failure_type']} "
              f"calls={output['model_calls']} {output['elapsed_seconds']}s", flush=True)
        return output

    return deliver


def delivery_scores(*, output, **_):
    from langfuse import Evaluation

    if not isinstance(output, dict):
        return [Evaluation(name="delivered", value=0, data_type="BOOLEAN", comment="task raised")]
    numeric = (
        "model_calls",
        "elapsed_seconds",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "reasoning_tokens",
        "invalid_tool_calls",
        "cost_rmb_peak",
        "cost_rmb_offpeak",
    )
    return [
        Evaluation(name="delivered", value=1 if output["delivered"] else 0, data_type="BOOLEAN", comment=output.get("error")),
        Evaluation(name="failure_type", value=output["failure_type"], data_type="CATEGORICAL"),
        Evaluation(name="truncations", value=output["finish_reasons"].get("length", 0), data_type="NUMERIC"),
        *(Evaluation(name=key, value=output[key], data_type="NUMERIC") for key in numeric),
    ]


def run_summary(*, item_results, **_):
    from langfuse import Evaluation

    outputs = [result.output for result in item_results if isinstance(result.output, dict)]
    if not outputs:
        return []
    done = [o for o in outputs if o["delivered"]]
    elapsed = sorted(o["elapsed_seconds"] for o in outputs)
    p90 = elapsed[min(len(elapsed) - 1, math.ceil(0.9 * len(elapsed)) - 1)]
    failures = Counter(o["failure_type"] for o in outputs if not o["delivered"])
    return [
        Evaluation(name="success_rate", value=len(done) / len(outputs), comment=f"{len(done)}/{len(outputs)} delivered; failures {dict(failures)}"),
        Evaluation(name="avg_model_calls", value=sum(o["model_calls"] for o in outputs) / len(outputs)),
        Evaluation(name="avg_cost_rmb_peak", value=round(sum(o["cost_rmb_peak"] for o in outputs) / len(outputs), 4)),
        Evaluation(name="p90_elapsed_seconds", value=p90),
    ]


def sync_dataset(langfuse):
    langfuse.create_dataset(name=DATASET, description="Livingbook delivery reliability and cost: one saved chapter per item.")
    for item in ITEMS:
        langfuse.create_dataset_item(dataset_name=DATASET, id=item["id"], input=item["input"], metadata=item["metadata"])
    return langfuse.get_dataset(DATASET).items


def main(args):
    config = load_config()
    init_langfuse(config.langfuse)
    langfuse = get_langfuse_client()
    if langfuse is None:
        raise SystemExit("Langfuse tracing is disabled or missing keys")
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    items = [item for item in sync_dataset(langfuse) if not args.item or item.id in args.item]
    items = sorted(items, key=lambda item: [i["id"] for i in ITEMS].index(item.id) if item.id in [i["id"] for i in ITEMS] else 99)
    if args.limit:
        items = items[: args.limit]
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    run_root = config.storage_root / "acceptance" / "eval" / run_id
    print(f"Run {run_id}: {len(items)} item(s), model {config.agents.defaults.model}", flush=True)
    try:
        result = langfuse.run_experiment(
            name=DATASET,
            run_name=args.run_name or f"{config.agents.defaults.model} {run_id}",
            description=args.description,
            data=items,
            task=make_task(run_root, args.max_model_calls, args.timeout_seconds),
            evaluators=[delivery_scores],
            run_evaluators=[run_summary],
            max_concurrency=1,
            metadata={"model": config.agents.defaults.model, "max_model_calls": str(args.max_model_calls), "local_run": run_id},
        )
    finally:
        flush_langfuse()
    summary = {
        "run_id": run_id,
        "experiment_url": result.experiment_url,
        "items": [{"item": getattr(r.item, "id", None), "trace_id": r.trace_id, **{k: v for k, v in (r.output or {}).items() if k != "tool_counts"}}
                  for r in result.item_results],
        "run_scores": [{"name": e.name, "value": e.value, "comment": e.comment} for e in result.run_evaluations],
    }
    run_root.mkdir(parents=True, exist_ok=True)
    (run_root / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if all((r.output or {}).get("delivered") for r in result.item_results) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Run only the first N dataset items")
    parser.add_argument("--item", action="append", help="Run only this dataset item id (repeatable)")
    parser.add_argument("--max-model-calls", type=int, default=40, help="Safety cap per item, above the agent's own budget")
    parser.add_argument("--timeout-seconds", type=int, default=900)
    parser.add_argument("--run-name")
    parser.add_argument("--description")
    raise SystemExit(main(parser.parse_args()))

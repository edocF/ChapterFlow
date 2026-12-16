r"""DeepResearch Bench（中文 50 题 + FACT 指标）Langfuse Experiment 评测脚本。

用法示例：
  .\.conda\python.exe scripts\eval_deepresearch_bench.py --limit 3 --concurrency 2
  .\.conda\python.exe scripts\eval_deepresearch_bench.py --limit 10 --concurrency 3 --run-name drb-zh-baseline
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langfuse import Evaluation

from chapterflow.agent.factory import make_provider
from chapterflow.agent.tools.search import WebSearchTool
from chapterflow.config import load_config
from chapterflow.providers.base import LLMProvider
from chapterflow.research.agent import DeepSearchAgent
from chapterflow.tracing import build_run_config, flush_langfuse, get_langfuse_client, init_langfuse

DRB_QUERY_URL = "https://raw.githubusercontent.com/Ayanami0730/deep_research_bench/main/data/prompt_data/query.jsonl"
DEFAULT_CACHE_PATH = Path(".chapterflow/benchmarks/deepresearch_bench/query.jsonl")
DEFAULT_RESULTS_DIR = Path(".chapterflow/benchmarks/deepresearch_bench/runs")
DEFAULT_DATASET_NAME = "deepresearch-bench-zh"
DEFAULT_EXPERIMENT_NAME = "deepresearch-bench-zh-fact"

_FACT_JUDGE_SYSTEM = """You are a strict citation auditor for DeepResearch Bench (FACT evaluation).
For each item, check whether the `claim` (including any numbers, entities, dates, and causal claims) is genuinely substantiated by its `excerpt` and `qualification`.
Do NOT reward claims that over-extrapolate, contradict, or invent details missing from the `excerpt`.

Output one line per item in exact format:
<idx>: SUPPORTED | <brief reason>
or
<idx>: UNSUPPORTED | <brief reason>"""


def load_zh_tasks(cache_path: Path) -> list[dict[str, Any]]:
    """下载（或从本地缓存读取）DeepResearch Bench 官方 query.jsonl，筛选全部 50 道中文题。"""
    if not cache_path.exists():
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        resp = httpx.get(DRB_QUERY_URL, timeout=30.0, follow_redirects=True)
        resp.raise_for_status()
        cache_path.write_text(resp.text, encoding="utf-8")

    tasks: list[dict[str, Any]] = []
    for line in cache_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("language") == "zh":
            tasks.append(row)
    return tasks


def select_diverse_tasks(tasks: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """跨领域均匀抽取指定数量的任务，避免只测单一领域。"""
    if limit <= 0 or limit >= len(tasks):
        return list(tasks)

    by_topic: dict[str, list[dict[str, Any]]] = {}
    for row in tasks:
        by_topic.setdefault(str(row.get("topic") or "Other"), []).append(row)

    selected: list[dict[str, Any]] = []
    topic_queues = list(by_topic.values())
    idx = 0
    while len(selected) < limit and any(topic_queues):
        queue = topic_queues[idx % len(topic_queues)]
        if queue:
            selected.append(queue.pop(0))
        idx += 1
        if idx > limit * len(topic_queues) + len(topic_queues):
            break
    return selected[:limit]


def sync_langfuse_dataset(langfuse: Any, dataset_name: str, tasks: list[dict[str, Any]]) -> Any:
    """将中文评测集同步为 Langfuse Dataset，并按确定性 ID 幂等写入题目。"""
    try:
        langfuse.create_dataset(
            name=dataset_name,
            description="DeepResearch Bench (Chinese 50 PhD-level research tasks across domains) for FACT & DeepSearch evaluation.",
            metadata={"benchmark": "deep_research_bench", "language": "zh"},
        )
    except Exception:
        pass

    for row in tasks:
        task_id = row["id"]
        topic = str(row.get("topic") or "General")
        prompt = str(row.get("prompt") or "").strip()
        langfuse.create_dataset_item(
            dataset_name=dataset_name,
            id=f"drb-zh-{task_id}",
            input={"id": task_id, "topic": topic, "prompt": prompt},
            metadata={"benchmark": "deep_research_bench", "language": "zh", "topic": topic},
        )
    return langfuse.get_dataset(dataset_name)


def _extract_input_fields(item: Any) -> tuple[str, str, str]:
    raw_in = item.input if hasattr(item, "input") else item.get("input", {})
    if isinstance(raw_in, dict):
        return (
            str(raw_in.get("id", "unknown")),
            str(raw_in.get("topic", "General")),
            str(raw_in.get("prompt", "")),
        )
    return ("unknown", "General", str(raw_in))


def _judge_lines(raw_text: str, count: int) -> list[bool]:
    verdicts: dict[int, bool] = {}
    for line in raw_text.splitlines():
        m = re.match(r"^\s*(\d+)\s*[:：.]\s*(SUPPORTED|UNSUPPORTED)\b", line, re.IGNORECASE)
        if m:
            idx = int(m.group(1))
            if 1 <= idx <= count:
                verdicts[idx] = m.group(2).upper() == "SUPPORTED"
    return [verdicts.get(i, False) for i in range(1, count + 1)]


async def _evaluate_fact_batch(
    provider: LLMProvider,
    model: str | None,
    findings: list[dict[str, Any]],
) -> tuple[int, list[str]]:
    if not findings:
        return 0, []

    supported = 0
    notes: list[str] = []
    batch_size = 15
    for start in range(0, len(findings), batch_size):
        chunk = findings[start : start + batch_size]
        lines = []
        for idx, f in enumerate(chunk, start=1):
            lines.append(
                f"[{idx}] claim: {f.get('claim', '')}\n"
                f"    excerpt: {f.get('excerpt', '')}\n"
                f"    qualification: {f.get('qualification', '')}"
            )
        resp = await provider.chat(
            messages=[
                SystemMessage(content=_FACT_JUDGE_SYSTEM),
                HumanMessage(content="\n\n".join(lines)),
            ],
            model=model,
            max_tokens=8192,
            temperature=0.0,
        )
        if resp.response_metadata.get("finish_reason") == "error":
            raise RuntimeError(f"FACT judge failed: {resp.content}")
        raw = resp.content if isinstance(resp.content, str) else ""
        verdicts = _judge_lines(raw, len(chunk))
        supported += sum(1 for v in verdicts if v)
        for idx, ok in enumerate(verdicts):
            if not ok:
                notes.append(f"{chunk[idx].get('id', '?')}: unsupported")
    return supported, notes


def _count_dropped_excerpts(warnings: list[str]) -> int:
    return sum(1 for w in warnings if w.startswith("已舍弃来源"))


def _count_extract_failures(warnings: list[str]) -> int:
    return sum(1 for w in warnings if "无法解析的证据输出" in w or "无法解析的证据 JSON" in w)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run DeepResearch Bench (zh) FACT experiment on Langfuse.")
    parser.add_argument("--limit", type=int, default=3, help="Number of Chinese tasks to run (0 = all 50).")
    parser.add_argument("--concurrency", type=int, default=2, help="Max concurrent DeepSearch tasks.")
    parser.add_argument("--dataset-name", default=DEFAULT_DATASET_NAME, help="Langfuse dataset name.")
    parser.add_argument("--experiment-name", default=DEFAULT_EXPERIMENT_NAME, help="Langfuse experiment name.")
    parser.add_argument("--run-name", default="", help="Optional custom experiment run name.")
    parser.add_argument("--cache-path", type=Path, default=DEFAULT_CACHE_PATH, help="Local cache for query.jsonl.")
    args = parser.parse_args()

    cfg = load_config()
    if not cfg.get_api_key():
        raise RuntimeError("Missing LLM API key in config / .env")
    search_cfg = cfg.tools.web.search
    if not search_cfg.text_provider:
        raise RuntimeError("Missing web search configuration (DeepSeek or SearXNG)")

    init_langfuse(cfg.langfuse)
    langfuse = get_langfuse_client()
    if langfuse is None:
        raise RuntimeError("Langfuse is disabled or missing credentials; enable it in config/.env first.")

    all_zh = load_zh_tasks(args.cache_path)
    selected_tasks = select_diverse_tasks(all_zh, args.limit)
    selected_ids = {f"drb-zh-{row['id']}" for row in selected_tasks}

    print(f"Loaded {len(all_zh)} Chinese DRB tasks; syncing dataset '{args.dataset_name}' and selecting {len(selected_ids)} items...")
    dataset = sync_langfuse_dataset(langfuse, args.dataset_name, all_zh)
    selected_items = [item for item in dataset.items if item.id in selected_ids]
    selected_items.sort(key=lambda it: str(it.id))

    provider = make_provider(cfg)
    rcfg = cfg.tools.research
    planner_model = rcfg.planner_model or cfg.agents.defaults.model
    worker_model = rcfg.worker_model or cfg.agents.defaults.model
    run_name = args.run_name.strip() or f"drb-zh-n{len(selected_items)}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"

    async def run_deepsearch_task(*, item: Any, **kwargs: Any) -> dict[str, Any]:
        task_id, domain_topic, prompt = _extract_input_fields(item)
        search_tool = WebSearchTool(settings=search_cfg)
        agent = DeepSearchAgent(
            provider,
            search_tool=search_tool,
            fetch_tool=None,
            planner_model=planner_model,
            worker_model=worker_model,
            max_iterations=rcfg.max_iterations,
            max_concurrent_units=rcfg.max_concurrent_units,
            max_researcher_iterations=rcfg.max_researcher_iterations,
            timeout_seconds=rcfg.timeout_seconds,
            worker_timeout_seconds=rcfg.worker_timeout_seconds,
        )
        run_cfg = build_run_config(
            f"eval:{run_name}:{task_id}",
            user_id="eval",
            tags=["deep_search", "deepresearch_bench", "zh"],
        )
        run_cfg = {
            **run_cfg,
            "metadata": {**run_cfg.get("metadata", {}), "drb_id": task_id, "drb_topic": domain_topic},
            "run_name": f"drb_zh_{task_id}",
        }
        started = time.monotonic()
        try:
            pack = await agent.run(prompt, config=run_cfg)  # type: ignore[arg-type]
            elapsed = round(time.monotonic() - started, 2)
            return {
                "status": "completed",
                "task_id": task_id,
                "domain": domain_topic,
                "duration_seconds": elapsed,
                "finding_count": len(pack.findings),
                "source_count": len(pack.source_docs),
                "gap_count": len(pack.gaps),
                "warnings": list(pack.warnings),
                "findings": [
                    {
                        "id": f.id,
                        "claim": f.claim,
                        "source_url": f.source_url,
                        "excerpt": f.excerpt,
                        "qualification": f.qualification,
                    }
                    for f in pack.findings
                ],
                "source_docs": [
                    {"id": s.id, "url": s.url, "title": s.title}
                    for s in pack.source_docs
                ],
                "error": None,
            }
        except Exception as exc:
            elapsed = round(time.monotonic() - started, 2)
            return {
                "status": "failed",
                "task_id": task_id,
                "domain": domain_topic,
                "duration_seconds": elapsed,
                "finding_count": 0,
                "source_count": 0,
                "gap_count": 0,
                "warnings": [],
                "findings": [],
                "source_docs": [],
                "error": f"{type(exc).__name__}: {exc}",
            }

    async def fact_judge_evaluator(
        *,
        input: Any,
        output: Any,
        expected_output: Any,
        metadata: dict[str, Any] | None,
        **kwargs: Any,
    ) -> list[Evaluation]:
        if not isinstance(output, dict) or output.get("status") != "completed":
            return [
                Evaluation(name="fact_effective_citations", value=0, comment="Run did not complete"),
                Evaluation(name="fact_citation_accuracy", value=0.0, comment="Run did not complete"),
            ]
        findings = list(output.get("findings") or [])
        if not findings:
            return [
                Evaluation(name="fact_effective_citations", value=0, comment="No verified findings"),
                Evaluation(name="fact_citation_accuracy", value=0.0, comment="No verified findings"),
            ]
        supported, notes = await _evaluate_fact_batch(provider, planner_model, findings)
        acc = round(supported / len(findings), 4)
        comment = f"{supported}/{len(findings)} findings semantically supported by verbatim excerpts"
        if notes:
            comment += " | issues: " + "; ".join(notes[:5])
        return [
            Evaluation(name="fact_effective_citations", value=supported, comment=comment),
            Evaluation(name="fact_citation_accuracy", value=acc, comment=comment),
        ]

    def operational_evaluator(
        *,
        input: Any,
        output: Any,
        expected_output: Any,
        metadata: dict[str, Any] | None,
        **kwargs: Any,
    ) -> list[Evaluation]:
        if not isinstance(output, dict):
            return [Evaluation(name="completed", value=0.0)]
        warnings = list(output.get("warnings") or [])
        finding_count = int(output.get("finding_count") or 0)
        dropped = _count_dropped_excerpts(warnings)
        denom = finding_count + dropped
        retention = round(finding_count / denom, 4) if denom > 0 else 1.0
        extract_fails = _count_extract_failures(warnings)
        completed = 1.0 if output.get("status") == "completed" else 0.0
        return [
            Evaluation(name="completed", value=completed),
            Evaluation(name="finding_count", value=finding_count),
            Evaluation(name="source_count", value=int(output.get("source_count") or 0)),
            Evaluation(name="verbatim_retention_rate", value=retention, comment=f"dropped={dropped}"),
            Evaluation(name="extract_failures", value=extract_fails),
            Evaluation(name="duration_seconds", value=float(output.get("duration_seconds") or 0.0)),
        ]

    def aggregate_run_evaluator(*, item_results: list[Any], **kwargs: Any) -> list[Evaluation]:
        n = len(item_results)
        if n == 0:
            return []

        def avg_metric(metric_name: str) -> float:
            vals: list[float] = []
            for ir in item_results:
                for ev in ir.evaluations:
                    if ev.name == metric_name and isinstance(ev.value, (int, float)):
                        vals.append(float(ev.value))
            return round(sum(vals) / len(vals), 4) if vals else 0.0

        return [
            Evaluation(name="avg_fact_effective_citations", value=avg_metric("fact_effective_citations")),
            Evaluation(name="avg_fact_citation_accuracy", value=avg_metric("fact_citation_accuracy")),
            Evaluation(name="avg_source_count", value=avg_metric("source_count")),
            Evaluation(name="avg_verbatim_retention_rate", value=avg_metric("verbatim_retention_rate")),
            Evaluation(name="avg_duration_seconds", value=avg_metric("duration_seconds")),
            Evaluation(name="completion_rate", value=avg_metric("completed")),
        ]

    print(f"Starting Langfuse experiment '{args.experiment_name}' (run_name='{run_name}', concurrency={args.concurrency})...")
    result = langfuse.run_experiment(
        name=args.experiment_name,
        run_name=run_name,
        description=f"Small-scale DeepResearch Bench (zh) FACT evaluation ({len(selected_items)} tasks)",
        data=selected_items,
        task=run_deepsearch_task,
        evaluators=[fact_judge_evaluator, operational_evaluator],
        run_evaluators=[aggregate_run_evaluator],
        max_concurrency=args.concurrency,
        metadata={
            "planner_model": str(planner_model),
            "worker_model": str(worker_model),
            "max_iterations": str(rcfg.max_iterations),
            "max_concurrent_units": str(rcfg.max_concurrent_units),
            "max_researcher_iterations": str(rcfg.max_researcher_iterations),
            "limit": str(len(selected_items)),
        },
        _dataset_version=dataset.version,
    )
    flush_langfuse()

    DEFAULT_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = DEFAULT_RESULTS_DIR / f"{run_name}.json"
    summary_payload = {
        "experiment_name": args.experiment_name,
        "run_name": run_name,
        "dataset_name": args.dataset_name,
        "experiment_id": getattr(result, "experiment_id", None) or result.dataset_run_id,
        "experiment_url": getattr(result, "experiment_url", None) or result.dataset_run_url,
        "run_evaluations": [
            {"name": e.name, "value": e.value, "comment": e.comment}
            for e in (getattr(result, "run_evaluations", None) or [])
        ],
        "items": [
            {
                "item_id": getattr(ir.item, "id", None),
                "trace_id": ir.trace_id,
                "output": ir.output,
                "evaluations": [
                    {"name": e.name, "value": e.value, "comment": e.comment}
                    for e in ir.evaluations
                ],
            }
            for ir in result.item_results
        ],
    }
    out_file.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== Experiment Summary ===")
    print(result.format())
    print("Saved JSON report:", out_file)


if __name__ == "__main__":
    main()

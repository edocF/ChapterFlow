"""Run the Task 10 cases through the normal book HTTP API and retain reviewable artifacts."""

import argparse
import asyncio
import json
import re
import shutil
import time
import uuid
from datetime import UTC, datetime

from httpx import ASGITransport, AsyncClient

from chapterflow.agent.factory import make_provider
from chapterflow.api.app import create_app
from chapterflow.config import load_config
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.sources import assemble_local_book
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer, run_async
from chapterflow.tracing import flush_langfuse, init_langfuse

CASES = {
    "A": ("too_hard", "我仍不明白一个任务等待时，其他任务怎么能继续。"),
    "B": ("just_right", "基础部分理解了，希望进入并发控制，学习如何限制同时执行的任务数量。"),
    "C": None,
}
GOAL = "我会写普通 Python 函数和循环。希望理解 async/await，并逐步学会限制并发请求数量。"


class BudgetedProvider:
    def __init__(self, provider, limit):
        self.provider = provider
        self.limit = limit
        self.calls = 0
        self.prompt_versions = {}

    def get_default_model(self):
        return self.provider.get_default_model()

    async def chat(self, **kwargs):
        if self.calls >= self.limit:
            raise RuntimeError("Task 10 model request budget reached")
        self.calls += 1
        metadata = (kwargs.get("config") or {}).get("metadata", {})
        self.prompt_versions.update(metadata.get("prompt_versions", {}))
        result = await self.provider.chat(**kwargs)
        print(f"Model request {self.calls}: {result.response_metadata.get('finish_reason', 'unknown')}, {len(result.tool_calls)} tools", flush=True)
        return result


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


async def accepted(response, expected=200):
    if response.status_code != expected:
        detail = response.json().get("detail", {})
        raise RuntimeError(f"Expected HTTP {expected}, got {response.status_code}: {detail.get('code', '') if isinstance(detail, dict) else ''}")
    return response.json()


async def finish_turn(client, runtime, url, body):
    await accepted(await client.post(url + "/turns", json=body), 202)
    turn = runtime.active_turn
    assert turn is not None
    await turn.wait()
    if turn.status != "completed":
        raise RuntimeError(f"Turn status: {turn.status}. {turn.error or ''}")
    return turn.result


def sample_answer(chapter, correct):
    for component in chapter["render_spec"]["elements"].values():
        if component["type"] != "ChoiceQuestion" or component["props"]["selection"] != "single":
            continue
        props = component["props"]
        interaction = props["interaction_id"]
        ids = chapter["assessment"][interaction]["correct_option_ids"]
        wrong = next((option["id"] for option in props["options"] if option["id"] not in ids), None)
        if len(ids) == 1 and wrong is not None:
            return interaction, ids[0] if correct else wrong
    raise RuntimeError("The first chapter needs a single-choice item with correct and incorrect alternatives")


async def learning_events(client, url, chapter, case):
    if CASES[case] is None:
        return
    difficulty, comment = CASES[case]
    interaction, option = sample_answer(chapter, correct=case == "B")
    common = {"occurred_at": datetime.now(UTC).isoformat(), "chapter_id": chapter["chapter_id"], "chapter_version": chapter["version"]}
    events = [
        {**common, "event_id": uuid.uuid4().hex, "type": "answer_submitted", "interaction_id": interaction,
         "attempt": 1, "payload": {"selected": [option]}},
        {**common, "event_id": uuid.uuid4().hex, "type": "chapter_feedback_submitted", "payload": {"difficulty": difficulty, "comment": comment}},
    ]
    receipt = await accepted(await client.post(url + "/events", json={"input_id": str(uuid.uuid4()), "events": events}))
    assert receipt["inserted_count"] == 2


async def first_delivery(client, runtime, store, root, sessions, seed):
    if seed is not None:
        previous = json.loads((seed / "report.json").read_text(encoding="utf-8"))["first_chapter"]
        source = BookWorkspace(seed, previous["book_id"])
        snapshot = await assemble_local_book(source)
        seed_store = LibraryStore(seed / "library.sqlite")
        chapter = await seed_store.get_chapter(previous["book_id"], previous["chapter_id"], version=previous["version"])
        if chapter is None or snapshot["issues"] or len(snapshot["chapters"]) != 1:
            raise RuntimeError("Reuse requires a saved and readable first chapter")
        content = {key: value for key, value in chapter.items() if key not in {"chapter_id", "version"}}
        if snapshot["chapters"][0]["content"] != content:
            raise RuntimeError("The saved first chapter differs from its source")
        return source, snapshot, chapter, previous
    first = await accepted(await client.post("/books", json={"title": "Python 异步入门", "goal": GOAL}), 201)
    source_id = first["book_id"]
    sessions.append(first["session_key"])
    print("Generating the common first chapter", flush=True)
    result = await finish_turn(client, runtime, "/books/" + source_id, {"required_output": "book", "message":
        "请直接写第一章，只交付一章。用中文，约五分钟，主题是事件循环和 await。读者会写普通 Python 函数和循环，"
        "最终目标是限制并发请求数量。用一个无需联网的可运行 asyncio 示例，包含一道单选题和一道开放解释题。"
        "先讲等待时任务怎样交替，暂不讲并发限制。例子、练习和解析应精炼。需求已明确。"})
    source = BookWorkspace(root, source_id)
    snapshot = await assemble_local_book(source)
    assert not snapshot["issues"] and len(snapshot["chapters"]) == 1
    catalog = await store.get_book_catalog(source_id)
    assert catalog and catalog["book_revision"] == 1
    outline = catalog["chapters"][0]
    chapter = await store.get_chapter(source_id, outline["chapter_id"])
    assert chapter is not None
    return source, snapshot, chapter, {**outline, "book_id": source_id, "result": result}


async def run_cases(config, provider, root, cases, report, *, sandbox=None, seed=None):
    store = LibraryStore(config.library_path)
    await store.setup()
    async with open_checkpointer(config.checkpoint_path) as saver:
        agent = make_livingbook_agent(config, provider, saver, store, sandbox=sandbox, user_input=True)
        runtime = AgentRuntime(agent)
        app = create_app(config=config, runtime=runtime)
        sessions = []
        try:
            async with app.router.lifespan_context(app), AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as client:
                source, snapshot, first_chapter, first_identity = await first_delivery(client, runtime, store, root, sessions, seed)
                write_json(root / "first-chapter.json", first_chapter)
                sample_answer(first_chapter, True)
                assert any(c["type"] == "ShortAnswer" for c in first_chapter["render_spec"]["elements"].values())
                report["first_chapter"] = first_identity
                for case in cases:
                    if isinstance(provider, BudgetedProvider) and provider.calls >= provider.limit:
                        report["cases"][case] = {"status": "skipped", "reason": "model request budget exhausted"}
                        continue
                    print(f"Generating case {case}", flush=True)
                    manifest = create_book(root, title=snapshot["title"], goal=GOAL)
                    book_id = manifest["book_id"]
                    sessions.append(manifest["session_key"])
                    target = BookWorkspace(root, book_id)
                    for name in ("work", "notes"):
                        shutil.copytree(source.directory / name, target.directory / name, dirs_exist_ok=True)
                    for name in ("goal.md", "roadmap.md"):
                        shutil.copyfile(source.directory / name, target.directory / name)
                    initial = await store.save_book(book_id, {**snapshot, "book_id": book_id}, expected_revision=0)
                    before = initial["chapters"][0]
                    chapter = await store.get_chapter(book_id, before["chapter_id"])
                    assert chapter is not None
                    url = "/books/" + book_id
                    await learning_events(client, url, chapter, case)
                    query = {"chapter_id": before["chapter_id"], "chapter_version": before["version"]}
                    preview = await accepted(await client.get(url + "/learning-feedback", params=query))
                    write_json(root / f"{case}-feedback.json", preview)
                    report["cases"][case] = {"book_id": book_id, "events": preview["event_count"], "status": "running"}
                    try:
                        result = await finish_turn(client, runtime, url, {"message": "请结合确实收到的第一章记录写下一章。保持第一章原样，只新增一章。"
                            "新章约五分钟，包含一段带代码围栏的可运行标准库示例和一道能检查本章目标的练习。"
                            "第一章讨论了事件循环和 await 的让出机制，完整内容已有保存，先读索引和相关摘录即可。"
                            "请使用已有文件工具，尽量把可以独立写入的新组件放在同一批调用。先简述采用的依据，再交付书稿。",
                            "chapter_action": "append_one", "required_output": "book", "expected_book_revision": 1,
                            "learning_feedback": {**query, "through_seq": preview["through_seq"]}})
                        final = await store.get_book_catalog(book_id)
                        assert final and final["book_revision"] == 2 and len(final["chapters"]) == 2 and final["chapters"][0] == before
                        added = final["chapters"][1]
                        assert added["version"] == 1
                        package = await accepted(await client.get(url + "/chapters/" + added["chapter_id"]))
                        write_json(root / f"{case}-chapter.json", package)
                        report["cases"][case].update(status="saved", chapter=added, result=result)
                    except (RuntimeError, AssertionError) as error:
                        report["cases"][case].update(status="failed", error=str(error))
        finally:
            for session in sessions:
                state = await agent.inspect_state(session)
                binding = state.values.get("sandbox")
                if binding:
                    try:
                        await agent.sandbox.destroy(session, binding)
                    except Exception as error:
                        print(f"Sandbox cleanup: {type(error).__name__}", flush=True)
            await agent.close()


async def main(args):
    config = load_config()
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
    acceptance = config.storage_root / "acceptance" / "task10"
    if args.from_run and not re.fullmatch(r"\d{8}T\d{6}-[a-f0-9]{8}", args.from_run):
        raise SystemExit("--from-run requires a previous Task 10 run ID")
    seed = acceptance / args.from_run if args.from_run else None
    root = acceptance / run_id
    root.mkdir(parents=True)
    if config.sandbox.host_storage_root:
        config.sandbox.host_storage_root = config.sandbox.host_storage_root.rstrip("/") + "/acceptance/task10/" + run_id
    config.storage.root = root
    config.checkpoint.sqlite_path = None
    report = {"model": config.agents.defaults.model, "cases": {}, "quality_review": "unscored"}
    if seed is not None:
        report["first_chapter_run"] = seed.name
    start = time.monotonic()
    provider = None
    print(f"Artifacts: {root}", flush=True)
    try:
        provider = BudgetedProvider(make_provider(config, max_retries=0), args.max_model_calls)
        init_langfuse(config.langfuse)
        async with asyncio.timeout(args.timeout_seconds):
            await run_cases(config, provider, root, CASES if args.case == "all" else [args.case], report, seed=seed)
    except Exception as error:
        report["error"] = f"{type(error).__name__}: {str(error)[:300]}" if isinstance(error, RuntimeError) else type(error).__name__
        print(f"Acceptance stopped: {report['error']}", flush=True)
    finally:
        report.update(model_requests=provider.calls if provider else 0, elapsed_seconds=round(time.monotonic() - start, 1),
                      prompt_versions=provider.prompt_versions if provider else {})
        write_json(root / "report.json", report)
        flush_langfuse()
    print(f"Saved branches: {sum(row['status'] == 'saved' for row in report['cases'].values())}/{len(report['cases'])}; quality review pending", flush=True)
    return bool(report.get("error") or not report["cases"] or any(row["status"] != "saved" for row in report["cases"].values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=["all", *CASES], default="all")
    parser.add_argument("--from-run", help="Reuse the validated first chapter from a prior isolated run")
    parser.add_argument("--max-model-calls", type=int, choices=range(1, 33), default=32, metavar="1..32")
    parser.add_argument("--timeout-seconds", type=int, choices=range(1, 1201), default=1200, metavar="1..1200")
    raise SystemExit(run_async(main(parser.parse_args())))

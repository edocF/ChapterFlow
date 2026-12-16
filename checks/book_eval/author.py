"""Generate a single isolated arm using the same HTTP turns as the reader."""

import asyncio
import hashlib
import json
import time
from collections import Counter

from httpx import ASGITransport, AsyncClient
from opentelemetry import propagate

from chapterflow.agent.factory import make_provider
from chapterflow.api.app import create_app
from chapterflow.config import load_config
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer


def save(path, data):
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


class Budget:
    def __init__(self, provider, limit):
        self.provider = provider
        self.limit = limit
        self.stats = Counter()
        self.tools = Counter()

    def get_default_model(self):
        return self.provider.get_default_model()

    async def chat(self, **kwargs):
        if self.stats["calls"] >= self.limit:
            raise RuntimeError("book model budget exhausted")
        self.stats["calls"] += 1
        result = await self.provider.chat(**kwargs)
        self.tools.update(call["name"] for call in result.tool_calls)
        for k in ("input_tokens", "output_tokens"):
            self.stats[k] += (result.usage_metadata or {}).get(k, 0)
        return result


def request(data, catalog):
    common = "全书三章，中文，每章约 20–25 分钟，含实例和带反馈的练习。"
    if not catalog:
        return {
            "required_output": "book",
            "message": data["goal"]
            + "\n"
            + common
            + "根据读者基础规划从理解概念到独立应用的学习路线。需求已明确。只写并保存第一章。",
        }
    last = catalog["chapters"][-1]
    return {
        "required_output": "book",
        "chapter_action": "append_one",
        "message": common
        + "保留已有章节，仅追加并保存下一章。"
        + (
            "本章让读者整合前两章所学，独立完成与最终目标相符的新任务。"
            if len(catalog["chapters"]) == 2
            else "本章在已学概念上推进实践。"
        ),
        "expected_book_revision": catalog["book_revision"],
        "learning_feedback": {
            "chapter_id": last["chapter_id"],
            "chapter_version": last["version"],
            "through_seq": 0,
        },
    }


async def write_book(client, runtime, store, book, data):
    url = "/books/" + book["book_id"]
    catalog = None
    answered = False
    for n in range(1, 4):
        body = request(data, catalog)
        while True:
            (await client.post(url + "/turns", json=body)).raise_for_status()
            turn = runtime.active_turn
            await turn.wait()
            if turn.status == "completed":
                break
            if turn.status != "waiting" or answered:
                raise RuntimeError("turn " + turn.status)
            pending = (
                (await client.get(url + "/execution")).raise_for_status().json()["pending_question"]
            )
            rid = pending["request_id"]
            answers = {
                q["id"]: {"answers": [data["goal"] + "。其余按你的建议。"]}
                for q in pending["questions"]
            }
            (
                await client.post(f"{url}/questions/{rid}/answer", json={"answers": answers})
            ).raise_for_status()
            body = {"resume": True, "resume_question_id": rid}
            answered = True
        prev = catalog["chapters"] if catalog else []
        catalog = await store.get_book_catalog(book["book_id"])
        if not catalog or len(catalog["chapters"]) != n or catalog["chapters"][:-1] != prev:
            raise RuntimeError("invalid append")
    chapters = [
        await store.get_chapter(book["book_id"], ch["chapter_id"], version=ch["version"])
        for ch in catalog["chapters"]
    ]
    if not all(chapters):
        raise RuntimeError("missing chapter")
    return chapters


async def generate(folder, arm, data, limit, seconds):
    folder.mkdir(parents=True)
    cfg = load_config()
    if cfg.sandbox.host_storage_root:
        suffix = folder.relative_to(cfg.storage_root).as_posix()
        cfg.sandbox.host_storage_root = cfg.sandbox.host_storage_root.rstrip("/") + "/" + suffix
    cfg.storage.root = folder
    cfg.checkpoint.sqlite_path = None
    budget = Budget(make_provider(cfg, max_retries=0), limit)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    result = {"delivered": False}
    start = time.monotonic()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        agent = make_livingbook_agent(cfg, budget, saver, store, user_input=True)
        if arm == "A":
            agent.tools.unregister("deep_search")
        names = sorted(t.name for t in agent.tools.get_definitions())
        if ("deep_search" in names) != (arm == "B") or not {"web_search", "web_fetch"} <= set(
            names
        ):
            raise RuntimeError("invalid tool registry")
        result["tools"] = names
        runtime = AgentRuntime(agent)
        app = create_app(config=cfg, runtime=runtime)
        headers = {}
        propagate.inject(headers)
        async with (
            app.router.lifespan_context(app),
            AsyncClient(
                transport=ASGITransport(app=app), base_url="http://127.0.0.1", headers=headers
            ) as client,
        ):
            book = (await client.post("/books", json=data)).raise_for_status().json()
            session = book["session_key"]
            try:
                async with asyncio.timeout(seconds):
                    chapters = await write_book(client, runtime, store, book, data)
                    result["sha256"] = save(folder / "book.json", chapters)
                    result["delivered"] = True
            except Exception as exc:
                result["error"] = type(exc).__name__
                (folder / "failure.txt").write_text(str(exc)[:500], encoding="utf8")
            finally:
                if runtime.active_turn and not runtime.active_turn.done:
                    await runtime.active_turn.cancel()
                binding = (await agent.inspect_state(session)).values.get("sandbox")
                if binding:
                    await agent.sandbox.destroy(session, binding)
    result.update(
        budget.stats,
        elapsed_seconds=round(time.monotonic() - start, 2),
        tool_requests=dict(budget.tools),
    )
    save(folder / "result.json", result)
    return result

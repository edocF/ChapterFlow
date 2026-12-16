import asyncio
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from chapterflow.api.app import create_app
from chapterflow.livingbook.agent import make_livingbook_agent
from chapterflow.livingbook.database import LibraryStore
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from checks import eval_book_quality as runner
from checks.book_eval.author import Budget, request, save, write_book
from checks.book_eval.judge import METRICS, Verdict, delta, reconcile
from checks.book_eval.report import item_scores, summary
from tests.integration.test_book_completion import Provider
from tests.integration.test_book_http import client_for, config
from tests.integration.test_livingbook_adaptive_loop import (
    MountedFiles,
    chapter_sources,
    write_sources,
)


@pytest.mark.asyncio
async def test_three_persisted_chapters_no_events(tmp_path):
    cfg = config(tmp_path)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    messages = []
    for i in range(1, 4):
        data = chapter_sources(f"0{i}", f"章{i}")
        data["/workspace/work/book.json"] = {"chapters": [f"0{j}" for j in range(1, i + 1)]}
        messages.extend([write_sources(data), AIMessage(content="已完成")])
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        agent = make_livingbook_agent(
            cfg, Provider(messages), saver, store, sandbox=MountedFiles(tmp_path), user_input=True
        )
        runtime = AgentRuntime(agent)
        async with client_for(create_app(config=cfg, runtime=runtime)) as client:
            public = runner.read(runner.PILOT)[0]["input"]
            book = (await client.post("/books", json=public)).json()
            chapters = await write_book(client, runtime, store, book, public)
            assert [c["title"] for c in chapters] == ["章1", "章2", "章3"]


def verdict(x, y):
    def assessment(n):
        return {
            **{k: {"score": n, "evidence": "第一章定位"} for k in METRICS},
            "checks": [{"status": "正确", "location": "1", "quote": "内容"}] * 5,
            "concerns": [],
        }

    return Verdict.model_validate({"X": assessment(x), "Y": assessment(y)})


def test_arms_and_scores():
    a, b = verdict(1, 2), verdict(2, 1)
    assert reconcile(a, b)["pair_delta"] == 1
    assert reconcile(a, a)["needs_review"]
    assert reconcile(verdict(0, 2), verdict(2, 0))["needs_review"]
    assert delta(dict.fromkeys(METRICS, 1), {**dict.fromkeys(METRICS, 2), "facts": 0}) == -1
    assert delta(a.X.scores(), a.X.scores()) == 0
    cases = runner.read(runner.PILOT)
    assert len({case["domain"] for case in cases}) == len(cases) == 12
    for case in cases:
        transfer = case["reference"]["transfer"]
        assert transfer["scenario"] and len(transfer["success_criteria"]) >= 2
        prompt = request(case["input"], None)["message"]
        assert "20–25 分钟" in prompt and transfer["scenario"] not in prompt
        assert set(case["input"]) == {"title", "goal"}
    orders = runner.schedule(cases, 42)
    for layer in {c["stratum"] for c in cases}:
        assert sorted(orders[c["id"]][0] for c in cases if c["stratum"] == layer) == [
            "AB",
            "AB",
            "BA",
            "BA",
        ]


@pytest.mark.asyncio
async def test_parallel_budget():
    class Fake:
        async def chat(self, **kwargs):
            await asyncio.sleep(0)
            return AIMessage(content="ok")

    budget = Budget(Fake(), 1)
    results = await asyncio.gather(budget.chat(), budget.chat(), return_exceptions=True)
    assert sum(isinstance(x, RuntimeError) for x in results) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("order", ["AB", "BA"])
async def test_pair_and_replay(tmp_path, monkeypatch, order):
    case = runner.read(runner.PILOT)[0]

    async def generate(folder, arm, data, *args):
        assert set(data) == {"goal", "title"}
        folder.mkdir(parents=True)
        stats = {
            "tools": ["deep_search"] if arm == "B" else [],
            "delivered": True,
            "elapsed_seconds": 3,
            "tool_requests": {},
            "sha256": save(folder / "book.json", [arm] * 3),
        }
        save(folder / "result.json", stats)
        return stats

    async def render(assets, chapters, path):
        for i in range(1, 4):
            (path / f"ch{i}.png").write_bytes(b"img")
        return chapters

    async def judge(client, model, parts):
        assert "deep_search" not in str(parts)
        return verdict(1, 2) if parts[1]["text"].endswith("A") else verdict(2, 1)

    monkeypatch.setenv("EVAL_JUDGE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("EVAL_JUDGE_KEY", "fake")
    monkeypatch.setattr(runner, "generate", generate)
    monkeypatch.setattr(runner, "render", render)
    monkeypatch.setattr(runner, "judge", judge)
    args = SimpleNamespace(replay=None, final=False, judge="fake", limit=4, timeout=5)
    result = await runner.pair(case, ["BA", order], tmp_path, args, None)
    assert result["pair_delta"] == 1
    assert len([s for s in item_scores(output=result) if s.name[2:] in METRICS]) == 8
    failed = {**result, "A": {**result["A"], "delivered": False}}
    failed.pop("pair_delta")
    report = summary([result, failed], draws=100)
    assert (
        report["wins"] == 1
        and report["ties"] == 0
        and report["net"] == 1
        and report["A_delivery"] == 0.5
    )
    save(tmp_path / case["id"] / "pair.json", result)
    args.replay = tmp_path
    args.final = True
    assert await runner.pair(case, ["BA", order], tmp_path, args, None) == result


def test_langfuse_offline_sdk():
    from langfuse import Langfuse

    from checks.book_eval.report import run_scores

    client = Langfuse(public_key="pk-lf-offline-eval", secret_key="local", tracing_enabled=False)

    async def task(*, item):
        arm = {"delivered": True, "elapsed_seconds": 1, "tool_requests": {}}
        return {"A": arm, "B": arm, "stratum": "stable", **reconcile(verdict(1, 2), verdict(2, 1))}

    result = client.run_experiment(
        name="offline",
        data=[{"input": "fixture"}],
        task=task,
        evaluators=[item_scores],
        run_evaluators=[run_scores],
        max_concurrency=1,
    )
    assert {s.name: s.value for s in result.run_evaluations}["run_net"] == 1
    assert {s.name: s.value for s in result.item_results[0].evaluations}["b_facts"] == 2

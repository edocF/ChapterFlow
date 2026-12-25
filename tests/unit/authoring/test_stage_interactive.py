"""Unit tests for Stage 3B PlaywrightRenderWorker and InteractiveSpecialist node."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from chapterflow.agent.tools.inspect_image import InspectImageTool
from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.models import (
    ChapterScript,
    InteractiveArtifact,
    InteractiveSpec,
    SectionSpec,
)
from chapterflow.authoring.render_worker import (
    PlaywrightRenderWorker,
    RenderResult,
    _build_scenario_chapter_package,
    build_scenario_harness_html,
    build_simulator_harness_html,
)
from chapterflow.authoring.stage_agent import (
    InspectLocalRenderTool,
    StageAgentSpec,
    build_stage_agent,
    run_stage_agent,
)
from chapterflow.authoring.stages.interactive import make_interactive_node
from chapterflow.livingbook.chapter_contract import validate_chapter
from tests.fakes.chat_model import FakeChatModel


class _FakeRenderWorker:
    def __init__(self, outcomes: list[RenderResult]) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0
        self.seen_artifacts: list[InteractiveArtifact] = []
        self.seen_out_dirs: list[Path] = []

    async def render_interactive(
        self,
        artifact: InteractiveArtifact,
        out_dir: Path,
    ) -> RenderResult:
        res = self._outcomes[min(self.calls, len(self._outcomes) - 1)]
        self.calls += 1
        self.seen_artifacts.append(artifact)
        self.seen_out_dirs.append(out_dir)
        return res


def _make_chapter_script(chapter_key: str = "01") -> ChapterScript:
    return ChapterScript(
        chapter_key=chapter_key,
        title="Event Loop Mechanics",
        running_example="Single-threaded web fetcher",
        glossary={"ready_queue": "FIFO runnable queue"},
        sections=[
            SectionSpec(
                section_id=f"s{i}",
                title=f"Section {i}",
                entry_state="start",
                conflict="tension",
                target_leap="leap",
                hook="next",
            )
            for i in (1, 2, 3)
        ],
        interactions=[
            InteractiveSpec(
                component_id="sim1",
                section_id="s2",
                kind="simulator",
                placement="before_explain",
                title="Ready Queue Stepper",
                prompt_goal="Step through ready queue execution",
                initial_state={"queue": ["t1", "t2"]},
                controls=["step", "reset"],
                expected_insight="Only one coroutine runs between awaits",
                telemetry_fields=["step"],
            ),
            InteractiveSpec(
                component_id="sc1",
                section_id="s3",
                kind="scenario",
                placement="after_explain",
                title="Latency Spike Triage",
                prompt_goal="Diagnose an event loop freeze",
                initial_state={"latency_ms": 950},
                controls=["choose"],
                expected_insight="Move CPU parsing off the loop thread",
                telemetry_fields=["choice"],
            ),
        ],
        hidden_transfer_task={
            "scenario": "SECRET_TRANSFER_TASK_DO_NOT_LEAK",
            "criteria": ["Offload sync CPU work"],
        },
    )


def test_build_simulator_harness_html_sandboxes_iframe_and_captures_postmessage() -> None:
    artifact = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html='<div id="app"><button onclick="window.parent.postMessage({type:\'chapterflow:telemetry\',interaction_id:\'sim1\',payload:{step:1}},\'*\')">Step</button></div>',
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=False,
        issues=[],
    )

    harness = build_simulator_harness_html(artifact)

    assert "<iframe" in harness
    assert 'sandbox="allow-scripts"' in harness
    assert "allow-same-origin" not in harness
    assert "srcdoc=" in harness
    assert "addEventListener" in harness
    assert "message" in harness
    assert "connect-src 'none'" in harness
    assert "--cf-bg" in harness
    assert "--cf-fg" in harness
    assert "--cf-accent" in harness
    assert "data-theme" in harness


def test_build_scenario_harness_html_renders_steps_and_telemetry() -> None:
    artifact = InteractiveArtifact(
        component_id="sc1",
        kind="scenario",
        html=None,
        scenario_dsl={
            "steps": [
                {
                    "id": "step1",
                    "prompt": "Pick an action",
                    "options": [
                        {
                            "id": "opt_a",
                            "label": "Offload to executor",
                            "next_state": {"latency_ms": 40},
                            "feedback": "Loop stays responsive.",
                        }
                    ],
                }
            ],
            "summary": "Keep CPU work off the event loop.",
        },
        telemetry_schema={"fields": ["choice"]},
        verification_passed=False,
        issues=[],
    )

    harness = build_scenario_harness_html(artifact)

    assert "Pick an action" in harness
    assert "Offload to executor" in harness
    assert "chapterflow:telemetry" in harness
    assert "--cf-bg" in harness


def test_harness_escapes_closing_script_tags_in_inline_json() -> None:
    sc_artifact = InteractiveArtifact(
        component_id='sc</script><script>alert(1)</script>',
        kind="scenario",
        html=None,
        scenario_dsl={
            "steps": [
                {
                    "id": "s1",
                    "prompt": "Check </script> injection",
                    "options": [{"id": "a", "label": "Safe"}],
                }
            ]
        },
        telemetry_schema={"fields": ["choice"]},
        verification_passed=False,
        issues=[],
    )
    sc_harness = build_scenario_harness_html(sc_artifact)
    assert sc_harness.count("</script>") == 1
    assert "<\\/script>" in sc_harness

    sim_artifact = InteractiveArtifact(
        component_id='sim</script><script>alert(2)</script>',
        kind="simulator",
        html="<div>ok</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=False,
        issues=[],
    )
    sim_harness = build_simulator_harness_html(sim_artifact)
    assert sim_harness.count("</script>") == 1
    assert "<\\/script>" in sim_harness


def test_playwright_render_worker_init_defaults() -> None:
    worker = PlaywrightRenderWorker()
    assert worker.viewport_width == 900
    assert worker.viewport_height == 1100
    assert callable(worker.render_interactive)
    assert callable(worker.render_chapter)


@pytest.mark.asyncio
async def test_interactive_node_self_repairs_simulator_up_to_two_rounds_and_builds_scenario_dsl(
    tmp_path: Path,
) -> None:
    img_light = tmp_path / "light.png"
    img_dark = tmp_path / "dark.png"
    img_light.write_bytes(b"png-light")
    img_dark.write_bytes(b"png-dark")

    script = _make_chapter_script()
    sim_bad = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html="<div>bad</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=False,
        issues=[],
    )
    sim_ok = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html="<div>ok</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=True,
        issues=[],
    )
    sc_ok = InteractiveArtifact(
        component_id="sc1",
        kind="scenario",
        html=None,
        scenario_dsl={
            "steps": [
                {
                    "id": "step1",
                    "prompt": "Choose",
                    "options": [
                        {
                            "id": "a",
                            "label": "Fix",
                            "next_state": {},
                            "feedback": "Good",
                        }
                    ],
                }
            ]
        },
        telemetry_schema={"fields": ["choice"]},
        verification_passed=True,
        issues=[],
    )
    model = FakeChatModel(
        replies=[
            AIMessage(content=f"```json\n{sim_bad.model_dump_json()}\n```"),
            AIMessage(content=sim_ok.model_dump_json()),
            AIMessage(content=sc_ok.model_dump_json()),
        ]
    )
    worker = _FakeRenderWorker(
        [
            RenderResult(
                light_png=img_light,
                dark_png=img_dark,
                console_errors=["ReferenceError: x"],
                page_errors=[],
                interaction_events=[],
            ),
            RenderResult(
                light_png=img_light,
                dark_png=img_dark,
                console_errors=[],
                page_errors=[],
                interaction_events=[{"step": 1}],
            ),
            RenderResult(
                light_png=img_light,
                dark_png=img_dark,
                console_errors=[],
                page_errors=[],
                interaction_events=[{"choice": "a"}],
            ),
        ]
    )
    events: list[tuple[str, dict[str, Any]]] = []
    frozen_env = "<env turn_started_at='2026-12-18T10:00:00Z'/>"
    node = make_interactive_node(model, render_worker=worker, artifact_root=tmp_path)

    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": frozen_env,
            "chapter_script": script,
        },
        {
            "configurable": {
                "thread_id": "b1:01",
                "on_progress": lambda kind, **kw: events.append((kind, kw)),
            }
        },
    )

    assert "current_stage" not in out
    assert out["pending_repair"] is None
    assert out["interactive_artifacts"]["sim1"].verification_passed is True
    assert out["interactive_artifacts"]["sim1"].issues == []
    assert out["interactive_artifacts"]["sc1"].verification_passed is True
    assert out["interactive_artifacts"]["sc1"].scenario_dsl is not None
    assert worker.calls == 3
    assert len(model.calls) == 3

    # Verify same-thread self-repair preserves prefix and omits frozen_env on follow-up turn.
    first_msg = str(model.calls[0]["messages"][1].content)
    assert first_msg.startswith(frozen_env)
    assert "SECRET_TRANSFER_TASK_DO_NOT_LEAK" not in first_msg

    repair_call_msgs = model.calls[1]["messages"]
    assert repair_call_msgs[:2] == model.calls[0]["messages"][:2]
    repair_human = str(repair_call_msgs[-1].content)
    assert not repair_human.startswith(frozen_env)
    assert "ReferenceError: x" in repair_human
    assert json.dumps(str(img_light)) in repair_human
    assert json.dumps(str(img_dark)) in repair_human
    assert "interaction_events" in repair_human

    # Artifacts persisted in ArtifactStore.
    store = ArtifactStore(tmp_path, "b1", "01")
    saved_sim = store.load_json("interactive/sim1.json", InteractiveArtifact)
    saved_sc = store.load_json("interactive/sc1.json", InteractiveArtifact)
    assert saved_sim is not None and saved_sim.verification_passed is True
    assert saved_sc is not None and saved_sc.scenario_dsl is not None

    started_actors = [
        kw.get("actor")
        for kind, kw in events
        if kind == "stage_started" and kw.get("stage") == "interactive"
    ]
    assert started_actors == [
        "InteractiveSpecialist:sim1",
        "InteractiveSpecialist:sim1",
        "InteractiveSpecialist:sc1",
    ]


@pytest.mark.asyncio
async def test_interactive_node_exhausts_two_repair_rounds_records_issues_and_persists(
    tmp_path: Path,
) -> None:
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")

    script = _make_chapter_script().model_copy(
        update={
            "interactions": [
                _make_chapter_script().interactions[0],
            ]
        }
    )
    sim_attempt = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html="<div>broken</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=True,  # Node must overwrite with actual render verification result.
        issues=[],
    )
    model = FakeChatModel(
        replies=[
            AIMessage(content=sim_attempt.model_dump_json()),
            AIMessage(content=sim_attempt.model_dump_json()),
            AIMessage(content=sim_attempt.model_dump_json()),
        ]
    )
    worker = _FakeRenderWorker(
        [
            RenderResult(
                light_png=img,
                dark_png=img,
                console_errors=["SyntaxError: bad"],
                page_errors=[],
                interaction_events=[],
            ),
            RenderResult(
                light_png=img,
                dark_png=img,
                console_errors=[],
                page_errors=["TypeError: undefined"],
                interaction_events=[],
            ),
            RenderResult(
                light_png=img,
                dark_png=img,
                console_errors=[],
                page_errors=["TypeError: still broken"],
                interaction_events=[],
            ),
        ]
    )
    node = make_interactive_node(model, render_worker=worker, artifact_root=tmp_path)

    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "chapter_script": script,
        },
        {"configurable": {"thread_id": "b1:01"}},
    )

    assert worker.calls == 3
    assert len(model.calls) == 3
    sim_out = out["interactive_artifacts"]["sim1"]
    assert sim_out.verification_passed is False
    assert sim_out.issues
    assert any("still broken" in issue for issue in sim_out.issues)

    store = ArtifactStore(tmp_path, "b1", "01")
    persisted = store.load_json("interactive/sim1.json", InteractiveArtifact)
    assert persisted is not None
    assert persisted.verification_passed is False
    assert persisted.issues == sim_out.issues


@pytest.mark.asyncio
async def test_interactive_node_reuses_cached_artifacts_and_targeted_repair(
    tmp_path: Path,
) -> None:
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")
    script = _make_chapter_script()
    store = ArtifactStore(tmp_path, "b1", "01")

    cached_sim = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html="<div>sim-v1</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=True,
        issues=[],
    )
    cached_sc = InteractiveArtifact(
        component_id="sc1",
        kind="scenario",
        html=None,
        scenario_dsl={"steps": [{"id": "s1", "prompt": "Q", "options": [{"id": "a", "label": "A"}]}]},
        telemetry_schema={"fields": ["choice"]},
        verification_passed=True,
        issues=[],
    )
    store.save_json("interactive/sim1.json", cached_sim)
    store.save_json("interactive/sc1.json", cached_sc)

    # 1. No repair (and unrelated author repair) -> 0 LLM calls, 0 render calls.
    no_call_model = FakeChatModel(replies=[RuntimeError("should not call LLM")])
    no_call_worker = _FakeRenderWorker([])
    cached_node = make_interactive_node(no_call_model, no_call_worker, tmp_path)

    res_cached = await cached_node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "chapter_script": script,
            "pending_repair": {"target_stage": "author", "section_ids": ["s1"]},
        },
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert len(no_call_model.calls) == 0
    assert no_call_worker.calls == 0
    assert res_cached["interactive_artifacts"] == {"sim1": cached_sim, "sc1": cached_sc}

    # 2. Targeted repair for component_ids=["sim1"] rebuilds sim1 only and preserves sc1.
    repaired_sim = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html="<div>sim-v2</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=True,
        issues=[],
    )
    repair_model = FakeChatModel(replies=[AIMessage(content=repaired_sim.model_dump_json())])
    repair_worker = _FakeRenderWorker(
        [
            RenderResult(
                light_png=img,
                dark_png=img,
                console_errors=[],
                page_errors=[],
                interaction_events=[{"step": 1}],
            )
        ]
    )
    repair_node = make_interactive_node(repair_model, repair_worker, tmp_path)

    res_repaired = await repair_node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "chapter_script": script,
            "revision_round": 1,
            "pending_repair": {
                "target_stage": "interactive",
                "component_ids": ["sim1"],
                "feedback": "Fix dark mode contrast",
            },
        },
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert len(repair_model.calls) == 1
    assert repair_worker.calls == 1
    assert "Fix dark mode contrast" in str(repair_model.calls[0]["messages"][1].content)
    assert res_repaired["interactive_artifacts"]["sim1"].html == "<div>sim-v2</div>"
    assert res_repaired["interactive_artifacts"]["sc1"] == cached_sc


@pytest.mark.asyncio
async def test_interactive_node_schema_retry_and_optional_image_tools(tmp_path: Path) -> None:
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")
    script = _make_chapter_script().model_copy(
        update={"interactions": [_make_chapter_script().interactions[0]]}
    )

    @tool
    def image_search(query: str) -> str:
        """Fake image search."""
        return json.dumps({"results": []})

    async def _noop_state(_session: str) -> Any:
        raise AssertionError("not invoked in this test")

    inspect_tool = InspectImageTool(inspect_state=_noop_state, model="deepseek-flash")

    omitted_id_payload = {
        "html": "<div>recovered</div>",
        "scenario_dsl": None,
        "telemetry_schema": {"fields": ["step"]},
        "image_urls": ["https://upload.wikimedia.org/example.png"],
    }
    model = FakeChatModel(
        replies=[
            AIMessage(content="not valid json {"),
            AIMessage(content=json.dumps(omitted_id_payload)),
        ]
    )
    worker = _FakeRenderWorker(
        [
            RenderResult(
                light_png=img,
                dark_png=img,
                console_errors=[],
                page_errors=[],
                interaction_events=[{"step": 1}],
            )
        ]
    )
    node = make_interactive_node(
        model,
        worker,
        tmp_path,
        image_search_tool=image_search,
        inspect_tool=inspect_tool,
    )

    frozen_env = "<env turn_started_at='2026-12-18T10:00:00Z'/>"
    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": frozen_env,
            "chapter_script": script,
        },
        {"configurable": {"thread_id": "b1:01"}},
    )

    assert len(model.calls) == 2
    tool_names = [t.name for t in model.calls[0]["tools"]]
    assert "image_search" in tool_names
    assert "inspect_image" in tool_names

    # Schema retry stays on same thread with frozen_env="".
    retry_msgs = model.calls[1]["messages"]
    assert retry_msgs[:2] == model.calls[0]["messages"][:2]
    assert not str(retry_msgs[-1].content).startswith(frozen_env)

    sim = out["interactive_artifacts"]["sim1"]
    assert sim.component_id == "sim1"
    assert sim.kind == "simulator"
    assert sim.image_urls == ["https://upload.wikimedia.org/example.png"]
    assert sim.verification_passed is True


@pytest.mark.asyncio
async def test_playwright_render_worker_isolates_routes_and_captures_screenshots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    from chapterflow.authoring.stages import make_interactive_node as exported_builder

    assert exported_builder is make_interactive_node

    recorded_routes: list[str] = []
    emulated_schemes: list[str] = []
    screenshots: list[Path] = []
    console_handlers: list[Any] = []

    class _FakeLocator:
        async def count(self) -> int:
            return 0

    class _FakeScope:
        def locator(self, _selector: str, **_kwargs: Any) -> _FakeLocator:
            return _FakeLocator()

    class _FakePage:
        def on(self, event: str, handler: Any) -> None:
            if event == "console":
                console_handlers.append(handler)

        async def route(self, pattern: str, _handler: Any) -> None:
            recorded_routes.append(pattern)

        async def goto(self, _url: str) -> None:
            return None

        async def add_style_tag(self, *, content: str) -> None:
            assert content

        async def evaluate(self, expr: str, *_args: Any) -> Any:
            if "window.__cfEvents" in expr:
                return [{"type": "chapterflow:telemetry", "payload": {"step": 1}}]
            return None

        async def wait_for_function(self, _expr: str) -> None:
            return None

        async def wait_for_timeout(self, _ms: int) -> None:
            return None

        async def screenshot(self, *, path: Path, **_kwargs: Any) -> None:
            await asyncio.to_thread(path.write_bytes, b"fake-png")
            screenshots.append(path)

        def frame(self, *, name: str) -> _FakeScope:
            assert name == "cf-simulator-frame"
            return _FakeScope()

        def locator(self, _selector: str, **_kwargs: Any) -> _FakeLocator:
            return _FakeLocator()

        async def emulate_media(self, *, color_scheme: str) -> None:
            emulated_schemes.append(color_scheme)

    class _FakeContext:
        async def new_page(self) -> _FakePage:
            return _FakePage()

        async def close(self) -> None:
            return None

    class _FakeBrowser:
        async def new_context(self, **_kwargs: Any) -> _FakeContext:
            return _FakeContext()

        async def close(self) -> None:
            return None

    class _FakeChromium:
        async def launch(self, *, channel: str | None = None) -> _FakeBrowser:
            return _FakeBrowser()

    class _FakeDriver:
        chromium = _FakeChromium()

        async def __aenter__(self) -> _FakeDriver:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

    fake_playwright_mod = types.ModuleType("playwright")
    fake_async_api_mod = types.ModuleType("playwright.async_api")
    fake_async_api_mod.async_playwright = lambda: _FakeDriver()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", fake_playwright_mod)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_async_api_mod)

    worker = PlaywrightRenderWorker(
        ui_bundle_loader=lambda: {".css": "body{}", ".js": "window.renderBook=()=>{};"}
    )
    sim = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html="<div>sim</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=False,
        issues=[],
    )

    sim_res = await worker.render_interactive(sim, tmp_path / "sim_out")
    assert recorded_routes[:2] == ["**/*", "https://render.invalid/"]
    assert sim_res.light_png.name == "light.png"
    assert sim_res.dark_png.name == "dark.png"
    assert sim_res.light_png.is_file()
    assert sim_res.dark_png.is_file()
    assert sim_res.interaction_events == [{"type": "chapterflow:telemetry", "payload": {"step": 1}}]
    assert "dark" in emulated_schemes

    chap_res = await worker.render_chapter({"title": "Loop", "sections": []}, tmp_path / "chap_out")
    assert chap_res.light_png.name == "chapter_light.png"
    assert chap_res.dark_png.name == "chapter_dark.png"
    assert chap_res.light_png.is_file()
    assert chap_res.dark_png.is_file()
    assert chap_res.page_errors == []


@pytest.mark.asyncio
async def test_playwright_render_worker_ui_bundle_scenario_captures_events_and_chapter_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    eval_calls: list[str] = []
    chapter_error_count = 0

    class _FakeErrorLocator:
        def __init__(self, count_val: int) -> None:
            self._count_val = count_val
            self.first = self

        async def count(self) -> int:
            return self._count_val

        async def inner_text(self) -> str:
            return "Schema validation failed"

    class _FakeEmptyLocator:
        async def count(self) -> int:
            return 0

    class _FakePage:
        def on(self, _event: str, _handler: Any) -> None:
            return None

        async def route(self, _pattern: str, _handler: Any) -> None:
            return None

        async def goto(self, _url: str) -> None:
            return None

        async def add_style_tag(self, *, content: str) -> None:
            assert content

        async def evaluate(self, expr: str, *_args: Any) -> Any:
            eval_calls.append(expr)
            if "window.__cfEvents || []" in expr and "addEventListener" not in expr:
                return [{"type": "chapterflow:telemetry", "payload": {"choice": "a"}}]
            return None

        async def wait_for_function(self, _expr: str) -> None:
            return None

        async def wait_for_timeout(self, _ms: int) -> None:
            return None

        async def screenshot(self, *, path: Path, **_kwargs: Any) -> None:
            await asyncio.to_thread(path.write_bytes, b"fake-png")

        def locator(self, selector: str, **_kwargs: Any) -> Any:
            if selector == ".chapter-error":
                return _FakeErrorLocator(chapter_error_count)
            return _FakeEmptyLocator()

        async def emulate_media(self, *, color_scheme: str) -> None:
            return None

    class _FakeContext:
        async def new_page(self) -> _FakePage:
            return _FakePage()

        async def close(self) -> None:
            return None

    class _FakeBrowser:
        async def new_context(self, **_kwargs: Any) -> _FakeContext:
            return _FakeContext()

        async def close(self) -> None:
            return None

    class _FakeChromium:
        async def launch(self, *, channel: str | None = None) -> _FakeBrowser:
            return _FakeBrowser()

    class _FakeDriver:
        chromium = _FakeChromium()

        async def __aenter__(self) -> _FakeDriver:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

    fake_playwright_mod = types.ModuleType("playwright")
    fake_async_api_mod = types.ModuleType("playwright.async_api")
    fake_async_api_mod.async_playwright = lambda: _FakeDriver()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", fake_playwright_mod)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_async_api_mod)

    worker = PlaywrightRenderWorker(
        ui_bundle_loader=lambda: {".css": "body{}", ".js": "window.renderBook=()=>{};"}
    )
    scenario = InteractiveArtifact(
        component_id="sc1",
        kind="scenario",
        html=None,
        scenario_dsl={"steps": [{"id": "s1", "prompt": "Q", "options": [{"id": "a", "label": "A"}]}]},
        telemetry_schema={"fields": ["choice"]},
        verification_passed=False,
        issues=[],
    )

    # 1. Scenario via UI bundle initializes __cfEvents listener before renderBook and captures events.
    sc_res = await worker.render_interactive(scenario, tmp_path / "sc_ok")
    init_idx = next(i for i, e in enumerate(eval_calls) if "addEventListener" in e)
    render_idx = next(i for i, e in enumerate(eval_calls) if "window.renderBook" in e)
    assert init_idx < render_idx
    assert sc_res.interaction_events == [{"type": "chapterflow:telemetry", "payload": {"choice": "a"}}]
    assert sc_res.page_errors == []

    # 2. .chapter-error is recorded into page_errors for both render_interactive and render_chapter.
    chapter_error_count = 1
    sc_err = await worker.render_interactive(scenario, tmp_path / "sc_err")
    assert any(".chapter-error" in err and "Schema validation failed" in err for err in sc_err.page_errors)

    chap_err = await worker.render_chapter({"title": "Bad"}, tmp_path / "chap_err")
    assert any(".chapter-error" in err and "Schema validation failed" in err for err in chap_err.page_errors)


@pytest.mark.asyncio
async def test_interactive_node_rejects_mismatched_component_id_or_kind_and_retries(
    tmp_path: Path,
) -> None:
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")
    script = _make_chapter_script().model_copy(
        update={"interactions": [_make_chapter_script().interactions[0]]}
    )

    wrong_id = InteractiveArtifact(
        component_id="wrong_id",
        kind="simulator",
        html="<div>wrong</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=False,
        issues=[],
    )
    valid_sim = InteractiveArtifact(
        component_id="sim1",
        kind="simulator",
        html="<div>right</div>",
        scenario_dsl=None,
        telemetry_schema={"fields": ["step"]},
        verification_passed=True,
        issues=[],
    )
    model = FakeChatModel(
        replies=[
            AIMessage(content=wrong_id.model_dump_json()),
            AIMessage(content=valid_sim.model_dump_json()),
        ]
    )
    worker = _FakeRenderWorker(
        [
            RenderResult(
                light_png=img,
                dark_png=img,
                console_errors=[],
                page_errors=[],
                interaction_events=[{"step": 1}],
            )
        ]
    )
    node = make_interactive_node(model, worker, tmp_path)

    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "chapter_script": script,
        },
        {"configurable": {"thread_id": "b1:01"}},
    )

    assert len(model.calls) == 2
    assert "does not match expected 'sim1'" in str(model.calls[1]["messages"][-1].content)
    assert out["interactive_artifacts"]["sim1"].html == "<div>right</div>"
    assert out["interactive_artifacts"]["sim1"].verification_passed is True


def test_build_scenario_chapter_package_passes_validate_chapter() -> None:
    scenario = InteractiveArtifact(
        component_id="sc1",
        kind="scenario",
        html=None,
        scenario_dsl={
            "steps": [
                {
                    "id": "step1",
                    "prompt": "Choose next move",
                    "options": [{"id": "a", "label": "Offload"}],
                }
            ],
            "summary": "Keep loop unblocked.",
        },
        telemetry_schema={"fields": ["choice"]},
        verification_passed=False,
        issues=[],
    )
    pkg = _build_scenario_chapter_package(scenario)
    assert pkg["schema_version"] == "chapter-package-v1"
    assert pkg["render_spec"]["elements"]["scenario"]["type"] == "ScenarioSandbox"
    assert validate_chapter(pkg) == []

    empty_scenario = scenario.model_copy(update={"scenario_dsl": {}})
    empty_pkg = _build_scenario_chapter_package(empty_scenario)
    assert validate_chapter(empty_pkg) == []


@pytest.mark.asyncio
async def test_inspect_local_render_tool_reads_png_and_rejects_traversal(tmp_path: Path) -> None:
    renders_root = tmp_path / "books" / "b1" / "authoring" / "01" / "renders"
    target_dir = renders_root / "sim1" / "round_0"
    target_dir.mkdir(parents=True, exist_ok=True)
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
    valid_png = target_dir / "light.png"
    valid_png.write_bytes(png_bytes)

    outside_png = tmp_path / "outside.png"
    outside_png.write_bytes(png_bytes)

    bad_png = renders_root / "not_png.png"
    bad_png.write_bytes(b"plain text, not png")

    tool_inst = InspectLocalRenderTool(renders_root=renders_root)

    ok_abs = json.loads(await tool_inst.ainvoke({"path": str(valid_png)}))
    assert ok_abs["status"] == "pending"
    assert ok_abs["bytes"] == len(png_bytes)

    ok_rel = json.loads(await tool_inst.ainvoke({"path": "sim1/round_0/light.png"}))
    assert ok_rel["status"] == "pending"

    for bad_path in ("../outside.png", str(outside_png), str(bad_png), str(renders_root / "missing.png")):
        res = json.loads(await tool_inst.ainvoke({"path": bad_path}))
        assert res["status"] == "unavailable"

    # Middleware injects multimodal image_url and sets DeepSeek thinking=disabled when api_base matches.
    model = FakeChatModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "inspect_render_image",
                        "args": {"path": str(valid_png)},
                        "id": "call_r1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Screenshot looks sharp."),
        ]
    )
    model.openai_api_base = "https://api.deepseek.com"
    agent = build_stage_agent(
        StageAgentSpec(
            stage="interactive",
            actor="InteractiveSpecialist:sim1",
            system_prompt="Inspect renders.",
            tools=[tool_inst],
            use_local_render_image=True,
        ),
        chat_model=model,
        local_render_tool=tool_inst,
    )
    res = await run_stage_agent(
        agent,
        "Check screenshot",
        stage="interactive",
        actor="InteractiveSpecialist:sim1",
        thread_id="b1:01:local-render",
        frozen_env="<env/>",
    )
    assert res["output_text"] == "Screenshot looks sharp."
    second_call = model.calls[1]
    assert second_call["bound_kwargs"].get("extra_body") == {"thinking": {"type": "disabled"}}
    tool_msg = next(m for m in second_call["messages"] if m.type == "tool" and m.name == "inspect_render_image")
    assert isinstance(tool_msg.content, list)
    assert any(
        isinstance(part, dict)
        and part.get("type") == "image_url"
        and str(part.get("image_url", {}).get("url", "")).startswith("data:image/png;base64,")
        for part in tool_msg.content
    )


@pytest.mark.asyncio
async def test_render_chapter_clicks_launch_interactive_buttons(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    clicked: list[str] = []

    class _LaunchButtonLocator:
        def __init__(self) -> None:
            self.remaining = 2
            self.first = self

        async def count(self) -> int:
            return self.remaining

        async def is_visible(self) -> bool:
            return self.remaining > 0

        async def is_enabled(self) -> bool:
            return self.remaining > 0

        async def click(self, **_kwargs: Any) -> None:
            self.remaining -= 1
            clicked.append("启动交互")

    class _EmptyLocator:
        async def count(self) -> int:
            return 0

    class _FakePage:
        def on(self, _event: str, _handler: Any) -> None:
            return None

        async def route(self, _pattern: str, _handler: Any) -> None:
            return None

        async def goto(self, _url: str) -> None:
            return None

        async def add_style_tag(self, *, content: str) -> None:
            return None

        async def evaluate(self, _expr: str, *_args: Any) -> Any:
            return None

        async def wait_for_function(self, _expr: str) -> None:
            return None

        async def wait_for_timeout(self, _ms: int) -> None:
            return None

        async def screenshot(self, *, path: Path, **_kwargs: Any) -> None:
            await asyncio.to_thread(path.write_bytes, b"fake-png")

        def locator(self, selector: str, **kwargs: Any) -> Any:
            if selector == "button" and kwargs.get("has_text") == "启动交互":
                return _LaunchButtonLocator()
            return _EmptyLocator()

        async def emulate_media(self, *, color_scheme: str) -> None:
            return None

    class _FakeContext:
        async def new_page(self) -> _FakePage:
            return _FakePage()

        async def close(self) -> None:
            return None

    class _FakeBrowser:
        async def new_context(self, **_kwargs: Any) -> _FakeContext:
            return _FakeContext()

        async def close(self) -> None:
            return None

    class _FakeChromium:
        async def launch(self, *, channel: str | None = None) -> _FakeBrowser:
            return _FakeBrowser()

    class _FakeDriver:
        chromium = _FakeChromium()

        async def __aenter__(self) -> _FakeDriver:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

    fake_playwright_mod = types.ModuleType("playwright")
    fake_async_api_mod = types.ModuleType("playwright.async_api")
    fake_async_api_mod.async_playwright = lambda: _FakeDriver()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", fake_playwright_mod)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_async_api_mod)

    worker = PlaywrightRenderWorker(
        ui_bundle_loader=lambda: {".css": "body{}", ".js": "window.renderBook=()=>{};"}
    )
    await worker.render_chapter({"schema_version": "chapter-package-v1"}, tmp_path / "out")
    assert clicked == ["启动交互", "启动交互"]

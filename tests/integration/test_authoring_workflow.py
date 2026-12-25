"""Integration tests for outer LangGraph AuthoringWorkflow, resume, and prompt-cache prefix."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from chapterflow.authoring.models import (
    BlueprintChapter,
    BookBlueprint,
    ChapterScript,
    InteractiveArtifact,
    InteractiveSpec,
    ResearchBrief,
    ResearchFinding,
    SectionDraft,
    SectionSpec,
)
from chapterflow.authoring.render_worker import RenderResult
from chapterflow.authoring.workflow import (
    AuthoringOutcome,
    AuthoringWorkflow,
    compile_candidate_package,
)
from chapterflow.livingbook.chapter_contract import validate_chapter
from chapterflow.livingbook.database import LibraryStore
from chapterflow.session.checkpoint import open_checkpointer
from tests.fakes.chat_model import FakeChatModel


class _StubRenderWorker:
    def __init__(self, png_path: Path) -> None:
        self._png_path = png_path
        self.component_calls: list[str] = []
        self.chapter_calls: list[Path] = []

    async def render_interactive(
        self,
        artifact: InteractiveArtifact,
        out_dir: Path,
    ) -> RenderResult:
        self.component_calls.append(artifact.component_id)
        return RenderResult(
            light_png=self._png_path,
            dark_png=self._png_path,
            console_errors=[],
            page_errors=[],
            interaction_events=[{"type": "chapterflow:telemetry", "interaction_id": artifact.component_id}],
        )

    async def render_chapter(
        self,
        chapter_package: dict[str, Any],
        out_dir: Path,
    ) -> RenderResult:
        self.chapter_calls.append(out_dir)
        return RenderResult(
            light_png=self._png_path,
            dark_png=self._png_path,
            console_errors=[],
            page_errors=[],
            interaction_events=[],
        )


def _make_blueprint(book_id: str | None = None) -> BookBlueprint:
    return BookBlueprint(
        book_id=book_id or ("a" * 32),
        title="Async Python Internals",
        goal="Understand cooperative concurrency in Python",
        chapters=[
            BlueprintChapter(
                chapter_key="01",
                title="Event Loop Mechanics",
                intent="Explain cooperative yielding and ready queues",
                status="in_progress",
            ),
            BlueprintChapter(
                chapter_key="02",
                title="Cancellation & Backpressure",
                intent="Explain structured cancellation",
                status="pending",
            ),
        ],
    )


def _make_research_brief(chapter_key: str = "01") -> ResearchBrief:
    return ResearchBrief(
        chapter_key=chapter_key,
        findings=[
            ResearchFinding(
                track="primary_docs",
                claim="The asyncio event loop runs one callback at a time.",
                quote="runs one callback at a time",
                url="https://docs.python.org/3/library/asyncio-eventloop.html",
                applicability="Single-threaded event loop",
            )
        ],
        analogies=["Single barista handling ticket orders"],
        case_studies=["Single-threaded HTTP crawler"],
        misconceptions=["await runs code on a separate OS thread"],
        evidence_gaps=[],
    )


def _make_chapter_script(chapter_key: str = "01") -> ChapterScript:
    return ChapterScript(
        chapter_key=chapter_key,
        title="Event Loop Mechanics",
        running_example="Single-threaded HTTP crawler",
        glossary={"ready_queue": "FIFO queue of runnable callbacks"},
        sections=[
            SectionSpec(
                section_id="s1",
                title="Why Blocking Stalls",
                entry_state="Knows sync requests",
                conflict="Sequential HTTP waits waste time",
                target_leap="Cooperative yielding at I/O waits",
                hook="Where do waiting tasks go?",
                key_takeaway_anchors=["Yield on I/O"],
            ),
            SectionSpec(
                section_id="s2",
                title="Inside the Ready Queue",
                entry_state="Knows I/O yields",
                conflict="How tasks wake up in order",
                target_leap="Trace FIFO ready_queue turns",
                hook="What freezes the loop?",
                key_takeaway_anchors=["FIFO ready_queue"],
            ),
            SectionSpec(
                section_id="s3",
                title="Avoiding Starvation",
                entry_state="Understands ready_queue",
                conflict="CPU-bound work blocks peers",
                target_leap="Offload CPU work to executors",
                hook="Apply to crawler throttling",
                key_takeaway_anchors=["Keep callbacks short"],
            ),
        ],
        interactions=[
            InteractiveSpec(
                component_id="sim1",
                section_id="s2",
                kind="simulator",
                placement="before_explain",
                title="Ready Queue Stepper",
                prompt_goal="Step through ready_queue turns",
                initial_state={"queue": ["t1", "t2"]},
                controls=["step"],
                expected_insight="One callback runs per turn",
                telemetry_fields=["step"],
            ),
            InteractiveSpec(
                component_id="sc1",
                section_id="s3",
                kind="scenario",
                placement="after_explain",
                title="Crawler Freeze Triage",
                prompt_goal="Diagnose loop stall",
                initial_state={"latency_ms": 900},
                controls=["choose"],
                expected_insight="Move CPU parsing off the loop",
                telemetry_fields=["choice"],
            ),
        ],
        hidden_transfer_task={
            "scenario": "A Telegram bot stalls whenever parsing 100MB XML.",
            "criteria": ["Identify CPU blocking", "Offload XML parsing"],
        },
    )


def _make_section_draft(section_id: str) -> SectionDraft:
    placeholder = ""
    anchors: list[str] = []
    if section_id == "s2":
        placeholder = "\n\n{{interaction:sim1}}\n\n"
        anchors = ["sim1"]
    elif section_id == "s3":
        placeholder = "\n\n{{interaction:sc1}}\n\n"
        anchors = ["sc1"]
    return SectionDraft(
        section_id=section_id,
        title=f"Section {section_id}",
        markdown=f"Prose for {section_id}.{placeholder}Takeaway for {section_id}.",
        summary_for_next=f"Summary after {section_id}",
        interaction_anchors=anchors,
    )


def _make_assessment() -> dict[str, Any]:
    return {
        "questions": [
            {
                "id": "q1",
                "prompt": "Why does synchronous JSON parsing freeze other coroutines?",
                "choices": [
                    {"id": "a", "label": "It never yields back to the event loop."},
                    {"id": "b", "label": "Python limits threads to one core."},
                ],
                "answer": "a",
                "explanation": "Synchronous code holds the single event-loop thread until completion.",
            }
        ]
    }


def _make_interactive_artifact(component_id: str) -> InteractiveArtifact:
    if component_id == "sim1":
        return InteractiveArtifact(
            component_id="sim1",
            kind="simulator",
            html="<div><button id='step'>Step</button></div><script>window.parent.postMessage({type:'chapterflow:telemetry',interaction_id:'sim1',payload:{}},'*')</script>",
            scenario_dsl=None,
            telemetry_schema={"fields": ["step"]},
            verification_passed=False,
            issues=[],
            image_urls=[],
        )
    return InteractiveArtifact(
        component_id="sc1",
        kind="scenario",
        html=None,
        scenario_dsl={
            "steps": [
                {
                    "id": "step1",
                    "prompt": "Bot stalls on XML.",
                    "options": [
                        {"id": "offload", "label": "Use to_thread", "next_state": "ok", "feedback": "Good!"}
                    ],
                }
            ],
            "summary": "Offload CPU work.",
        },
        telemetry_schema={"fields": ["choice"]},
        verification_passed=False,
        issues=[],
        image_urls=[],
    )


def _make_candidate_chapter() -> dict[str, Any]:
    return {
        "schema_version": "chapter-package-v2",
        "title": "Event Loop Mechanics",
        "sections": [
            {
                "section_id": "s1",
                "title": "Why Blocking Stalls",
                "lead_question": "Why does one slow call stall others?",
                "mental_model": "Cooperative tasks yield explicitly at awaits.",
                "blocks": [
                    {"type": "RichText", "content": "Blocking calls freeze the loop."},
                    {"type": "CodeBlock", "language": "python", "code": "await asyncio.sleep(0.1)"},
                ],
            },
            {
                "section_id": "s2",
                "title": "Inside the Ready Queue",
                "lead_question": "How are ready tasks scheduled?",
                "mental_model": "Callbacks run one at a time from a FIFO queue.",
                "blocks": [
                    {"type": "InteractiveSimulator", "component_id": "sim1", "title": "Ready Queue Stepper"},
                    {"type": "RichText", "content": "Notice how sim1 advances one step."},
                ],
            },
            {
                "section_id": "s3",
                "title": "Avoiding Starvation",
                "lead_question": "How do we protect loop latency?",
                "mental_model": "Offload CPU work off the loop thread.",
                "blocks": [
                    {"type": "PitfallBox", "title": "CPU Pitfall", "content": "Avoid heavy sync parsing."},
                    {"type": "InteractiveScenario", "component_id": "sc1", "title": "Crawler Freeze Triage"},
                ],
            },
        ],
        "takeaway_checklist": ["Yield on I/O", "Offload CPU parsing"],
    }


def _actor_from_call(call: dict[str, Any]) -> str:
    messages = call.get("messages", [])
    sys_text = str(messages[0].content) if messages else ""
    human_text = "\n".join(str(m.content) for m in messages[1:])

    for track in ("primary_docs", "pedagogy", "real_cases", "misconceptions"):
        if f"Track: {track}" in sys_text:
            return f"Researcher:{track}"
    if "Synthesize multi-track research" in sys_text:
        return "ResearchSynthesizer"
    if "Pedagogical Architect" in sys_text:
        return "PedagogicalArchitect"
    if "LeadAuthor" in sys_text:
        for sid in ("s1", "s2", "s3"):
            if f"Author section '{sid}'" in human_text:
                return f"LeadAuthor:{sid}"
        if "assessment" in human_text:
            return "LeadAuthor:assessment"
    if "InteractiveSpecialist" in sys_text:
        for cid in ("sim1", "sc1"):
            if f"component '{cid}'" in human_text:
                return f"InteractiveSpecialist:{cid}"
    if "ContentEditor" in sys_text:
        return "ContentEditor"
    if "VisualLayoutCritic" in sys_text:
        return "VisualLayoutCritic"
    return ""


@pytest.mark.asyncio
async def test_workflow_resumes_from_mid_section_cancellation_with_frozen_env_and_publishes(
    tmp_path: Path,
) -> None:
    png_path = tmp_path / "dummy.png"
    png_path.write_bytes(b"png")
    render_worker = _StubRenderWorker(png_path)
    book_id = "a" * 32
    blueprint = _make_blueprint(book_id)

    call_counts: dict[str, int] = {}
    s2_prompts: list[list[tuple[str, str]]] = []
    s2_started = asyncio.Event()
    cancel_once = {"armed": True}
    events: list[tuple[str, dict[str, Any]]] = []

    async def dispatch(call: dict[str, Any]) -> AIMessage:
        actor = _actor_from_call(call)
        call_counts[actor] = call_counts.get(actor, 0) + 1

        if actor.startswith("Researcher:"):
            return AIMessage(content=json.dumps({"track": actor, "notes": "verified"}))
        if actor == "ResearchSynthesizer":
            return AIMessage(content=_make_research_brief().model_dump_json())
        if actor == "PedagogicalArchitect":
            return AIMessage(content=_make_chapter_script().model_dump_json())
        if actor == "LeadAuthor:s1":
            return AIMessage(content=_make_section_draft("s1").model_dump_json())
        if actor == "LeadAuthor:s2":
            serialized = [(type(m).__name__, str(m.content)) for m in call["messages"]]
            s2_prompts.append(serialized)
            if cancel_once["armed"]:
                cancel_once["armed"] = False
                s2_started.set()
                await asyncio.sleep(10)
            return AIMessage(content=_make_section_draft("s2").model_dump_json())
        if actor == "LeadAuthor:s3":
            return AIMessage(content=_make_section_draft("s3").model_dump_json())
        if actor == "LeadAuthor:assessment":
            return AIMessage(content=json.dumps(_make_assessment()))
        if actor == "InteractiveSpecialist:sim1":
            return AIMessage(content=_make_interactive_artifact("sim1").model_dump_json())
        if actor == "InteractiveSpecialist:sc1":
            return AIMessage(content=_make_interactive_artifact("sc1").model_dump_json())
        if actor == "ContentEditor":
            return AIMessage(content=json.dumps({"findings": [], "transfer_passed": True}))
        if actor == "VisualLayoutCritic":
            return AIMessage(content=json.dumps({"findings": []}))
        raise AssertionError(f"Unexpected actor: {actor}")

    model = FakeChatModel(replies=[dispatch])
    store = LibraryStore(tmp_path / "library.db")
    await store.setup()

    async with open_checkpointer(tmp_path / "cp.sqlite") as saver:
        workflow = AuthoringWorkflow(
            artifact_root=tmp_path / "artifacts",
            chat_model=model,
            checkpointer=saver,
            store=store,
            render_worker=render_worker,
        )

        task = asyncio.create_task(
            workflow.run_chapter(
                book_id,
                "01",
                blueprint,
                on_progress=lambda kind, **kw: events.append((kind, kw)),
            )
        )
        await asyncio.wait_for(s2_started.wait(), timeout=5.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Calling run_chapter again on an unfinished checkpoint should refuse and tell caller to resume.
        with pytest.raises(RuntimeError, match="resume_chapter"):
            await workflow.run_chapter(book_id, "01", blueprint)

        # Resume on the same checkpointer & thread_id
        outcome = await workflow.resume_chapter(
            book_id,
            "01",
            on_progress=lambda kind, **kw: events.append((kind, kw)),
        )

    assert isinstance(outcome, AuthoringOutcome)
    assert outcome.status == "published"
    assert outcome.saved_catalog is not None
    assert outcome.saved_catalog["book_revision"] == 1
    assert outcome.revision_round == 0

    # Review Focus #2: Stage 1, Stage 2, and Section 1 are NOT re-executed on resume.
    assert call_counts["Researcher:primary_docs"] == 1
    assert call_counts["ResearchSynthesizer"] == 1
    assert call_counts["PedagogicalArchitect"] == 1
    assert call_counts["LeadAuthor:s1"] == 1
    assert call_counts["LeadAuthor:s2"] == 2
    assert call_counts["LeadAuthor:s3"] == 1

    # Prompt-Cache rule: Section 2 prompt (including frozen turn_started_at) is byte-identical across cancel & resume.
    assert len(s2_prompts) == 2
    assert s2_prompts[0] == s2_prompts[1]
    assert "turn_started_at=" in s2_prompts[0][1][1]

    # Persisted cleanly in LibraryStore and passes v1 contract
    catalog = await store.get_book_catalog(book_id)
    assert catalog is not None
    assert len(catalog["chapters"]) == 1
    chapter_id = catalog["chapters"][0]["chapter_id"]
    stored_pkg = await store.get_chapter(book_id, chapter_id)
    assert stored_pkg is not None
    assert validate_chapter(stored_pkg) == []
    assert any(k == "book_saved" for k, _ in events)


@pytest.mark.asyncio
async def test_workflow_revision_loop_repairs_interactive_and_publishes(
    tmp_path: Path,
) -> None:
    png_path = tmp_path / "dummy.png"
    png_path.write_bytes(b"png")
    render_worker = _StubRenderWorker(png_path)
    book_id = "b" * 32
    blueprint = _make_blueprint(book_id)

    call_counts: dict[str, int] = {}
    visual_round = {"count": 0}

    def dispatch(call: dict[str, Any]) -> AIMessage:
        actor = _actor_from_call(call)
        call_counts[actor] = call_counts.get(actor, 0) + 1

        if actor.startswith("Researcher:"):
            return AIMessage(content=json.dumps({"track": actor, "notes": "verified"}))
        if actor == "ResearchSynthesizer":
            return AIMessage(content=_make_research_brief().model_dump_json())
        if actor == "PedagogicalArchitect":
            return AIMessage(content=_make_chapter_script().model_dump_json())
        if actor == "LeadAuthor:s1":
            return AIMessage(content=_make_section_draft("s1").model_dump_json())
        if actor == "LeadAuthor:s2":
            return AIMessage(content=_make_section_draft("s2").model_dump_json())
        if actor == "LeadAuthor:s3":
            return AIMessage(content=_make_section_draft("s3").model_dump_json())
        if actor == "LeadAuthor:assessment":
            return AIMessage(content=json.dumps(_make_assessment()))
        if actor == "InteractiveSpecialist:sim1":
            return AIMessage(content=_make_interactive_artifact("sim1").model_dump_json())
        if actor == "InteractiveSpecialist:sc1":
            return AIMessage(content=_make_interactive_artifact("sc1").model_dump_json())
        if actor == "ContentEditor":
            return AIMessage(content=json.dumps({"findings": [], "transfer_passed": True}))
        if actor == "VisualLayoutCritic":
            idx = visual_round["count"]
            visual_round["count"] += 1
            if idx == 0:
                return AIMessage(
                    content=json.dumps(
                        {
                            "findings": [
                                {
                                    "critic": "visual",
                                    "category": "render_failure",
                                    "evidence": "Fixture reproduces the blocking issue.",
                                    "severity": "blocker",
                                    "target_stage": "interactive",
                                    "target_id": "sim1",
                                    "message": "Step button overflows container on mobile",
                                }
                            ]
                        }
                    )
                )
            return AIMessage(content=json.dumps({"findings": []}))
        raise AssertionError(f"Unexpected actor: {actor}")

    model = FakeChatModel(replies=[dispatch])
    store = LibraryStore(tmp_path / "library.db")
    await store.setup()

    async with open_checkpointer(tmp_path / "cp.sqlite") as saver:
        workflow = AuthoringWorkflow(
            artifact_root=tmp_path / "artifacts",
            chat_model=model,
            checkpointer=saver,
            store=store,
            render_worker=render_worker,
        )
        outcome = await workflow.run_chapter(book_id, "01", blueprint)

    assert outcome.status == "published"
    assert outcome.revision_round == 1
    assert outcome.review_report is not None
    assert outcome.review_report.passed is True
    # Only targeted interactive sim1 + review re-ran; research/architect/author/sc1 did NOT re-run.
    assert call_counts["ResearchSynthesizer"] == 1
    assert call_counts["PedagogicalArchitect"] == 1
    assert call_counts["LeadAuthor:s1"] == 1
    assert call_counts["InteractiveSpecialist:sc1"] == 1
    assert call_counts["InteractiveSpecialist:sim1"] == 2
    assert call_counts["VisualLayoutCritic"] == 2
    catalog = await store.get_book_catalog(book_id)
    assert catalog is not None
    assert len(catalog["chapters"]) == 1


@pytest.mark.asyncio
async def test_workflow_halts_at_revision_cap_without_publishing(tmp_path: Path) -> None:
    png_path = tmp_path / "dummy.png"
    png_path.write_bytes(b"png")
    render_worker = _StubRenderWorker(png_path)
    book_id = "c" * 32
    blueprint = _make_blueprint(book_id)

    def dispatch(call: dict[str, Any]) -> AIMessage:
        actor = _actor_from_call(call)
        if actor.startswith("Researcher:"):
            return AIMessage(content=json.dumps({"track": actor, "notes": "verified"}))
        if actor == "ResearchSynthesizer":
            return AIMessage(content=_make_research_brief().model_dump_json())
        if actor == "PedagogicalArchitect":
            return AIMessage(content=_make_chapter_script().model_dump_json())
        if actor.startswith("LeadAuthor:s"):
            sid = actor.split(":", 1)[1]
            return AIMessage(content=_make_section_draft(sid).model_dump_json())
        if actor == "LeadAuthor:assessment":
            return AIMessage(content=json.dumps(_make_assessment()))
        if actor == "InteractiveSpecialist:sim1":
            return AIMessage(content=_make_interactive_artifact("sim1").model_dump_json())
        if actor == "InteractiveSpecialist:sc1":
            return AIMessage(content=_make_interactive_artifact("sc1").model_dump_json())
        if actor == "ContentEditor":
            return AIMessage(
                content=json.dumps(
                    {
                        "findings": [
                            {
                                "critic": "reader",
                                "category": "core_error",
                                "evidence": "Fixture reproduces the blocking issue.",
                                "severity": "blocker",
                                "target_stage": "author",
                                "target_id": "s2",
                                "message": "Ready queue transition still skips key prerequisite.",
                            }
                        ],
                        "transfer_passed": False,
                    }
                )
            )
        if actor == "VisualLayoutCritic":
            return AIMessage(content=json.dumps({"findings": []}))
        raise AssertionError(f"Unexpected actor: {actor}")

    model = FakeChatModel(replies=[dispatch])
    store = LibraryStore(tmp_path / "library.db")
    await store.setup()

    async with open_checkpointer(tmp_path / "cp.sqlite") as saver:
        workflow = AuthoringWorkflow(
            artifact_root=tmp_path / "artifacts",
            chat_model=model,
            checkpointer=saver,
            store=store,
            render_worker=render_worker,
        )
        outcome = await workflow.run_chapter(book_id, "01", blueprint)

    assert outcome.status == "halted"
    assert outcome.revision_round == 2
    assert outcome.review_report is not None
    assert outcome.review_report.passed is False
    assert outcome.saved_catalog is None
    assert await store.get_book_catalog(book_id) is None


@pytest.mark.asyncio
async def test_workflow_degrades_interactive_at_revision_cap_and_publishes(
    tmp_path: Path,
) -> None:
    png_path = tmp_path / "dummy.png"
    png_path.write_bytes(b"png")
    render_worker = _StubRenderWorker(png_path)
    book_id = "d" * 32
    blueprint = _make_blueprint(book_id)

    def dispatch(call: dict[str, Any]) -> AIMessage:
        actor = _actor_from_call(call)
        if actor.startswith("Researcher:"):
            return AIMessage(content=json.dumps({"track": actor, "notes": "verified"}))
        if actor == "ResearchSynthesizer":
            return AIMessage(content=_make_research_brief().model_dump_json())
        if actor == "PedagogicalArchitect":
            return AIMessage(content=_make_chapter_script().model_dump_json())
        if actor.startswith("LeadAuthor:s"):
            sid = actor.split(":", 1)[1]
            return AIMessage(content=_make_section_draft(sid).model_dump_json())
        if actor == "LeadAuthor:assessment":
            return AIMessage(content=json.dumps(_make_assessment()))
        if actor == "InteractiveSpecialist:sim1":
            return AIMessage(content=_make_interactive_artifact("sim1").model_dump_json())
        if actor == "InteractiveSpecialist:sc1":
            return AIMessage(content=_make_interactive_artifact("sc1").model_dump_json())
        if actor == "ContentEditor":
            return AIMessage(content=json.dumps({"findings": [], "transfer_passed": True}))
        if actor == "VisualLayoutCritic":
            return AIMessage(
                content=json.dumps(
                    {
                        "findings": [
                            {
                                "critic": "visual",
                                "category": "render_failure",
                                "evidence": "Fixture reproduces the blocking issue.",
                                "severity": "blocker",
                                "target_stage": "interactive",
                                "target_id": "sim1",
                                "message": "Widget canvas clipped in dark mode",
                            }
                        ]
                    }
                )
            )
        raise AssertionError(f"Unexpected actor: {actor}")

    model = FakeChatModel(replies=[dispatch])
    store = LibraryStore(tmp_path / "library.db")
    await store.setup()

    async with open_checkpointer(tmp_path / "cp.sqlite") as saver:
        workflow = AuthoringWorkflow(
            artifact_root=tmp_path / "artifacts",
            chat_model=model,
            checkpointer=saver,
            store=store,
            render_worker=render_worker,
        )
        outcome = await workflow.run_chapter(book_id, "01", blueprint)

    assert outcome.status == "degraded"
    assert outcome.revision_round == 2
    assert outcome.warnings
    assert outcome.saved_catalog is not None
    catalog = await store.get_book_catalog(book_id)
    assert catalog is not None and len(catalog["chapters"]) == 1
    stored_pkg = await store.get_chapter(book_id, catalog["chapters"][0]["chapter_id"])
    assert stored_pkg is not None
    assert validate_chapter(stored_pkg) == []


def test_compile_candidate_package_handles_all_v2_blocks_and_passes_v1_contract() -> None:
    candidate = {
        "schema_version": "chapter-package-v2",
        "chapter_key": "01",
        "title": "Event Loop Mechanics",
        "learning_goal": "Master single-threaded async scheduling",
        "estimated_minutes": 18,
        "sources": [
            {"source_id": "src1", "title": "Python asyncio docs", "url": "https://docs.python.org/3/library/asyncio.html"}
        ],
        "sections": [
            {
                "section_id": "s1",
                "title": "Foundations",
                "lead_question": "Why does one loop suffice?",
                "mental_model": "Cooperative multitasking yields explicitly.",
                "blocks": [
                    {"type": "RichText", "content": "Intro paragraph."},
                    {"type": "CodeBlock", "language": "python", "title": "Loop", "code": "asyncio.run(main())"},
                    {
                        "type": "ComparisonTable",
                        "headers": ["Mode", "Blocking"],
                        "rows": [["Sync", "Yes"], ["Async", "No"]],
                    },
                    {"type": "PitfallBox", "title": "Watch out", "content": "Do not call time.sleep."},
                    {"type": "CollapsibleNote", "title": "Deep dive", "content": "Uses epoll/kqueue."},
                    {"type": "ImageBlock", "url": "https://example.org/loop.png", "alt": "Loop diagram"},
                    {
                        "type": "InteractiveSimulator",
                        "component_id": "sim1",
                        "title": "Stepper",
                        "html": "<div>Stepper</div>",
                        "verification_passed": True,
                    },
                    {
                        "type": "InteractiveScenario",
                        "component_id": "sc1",
                        "title": "Triage",
                        "scenario_dsl": {"steps": [{"id": "1", "prompt": "Pick", "options": []}], "summary": "Done"},
                        "verification_passed": True,
                    },
                ],
            }
        ],
        "takeaway_checklist": ["Never block the loop", "Use executors for CPU work"],
        "assessment": {
            "questions": [
                {
                    "id": "q1",
                    "prompt": "Which call blocks the loop?",
                    "choices": ["time.sleep(1)", "await asyncio.sleep(1)"],
                    "answer": "time.sleep(1)",
                    "explanation": "time.sleep blocks the OS thread.",
                },
                {
                    "id": "q2",
                    "prompt": "Explain why CPU work needs an executor.",
                },
            ]
        },
    }

    compiled = compile_candidate_package(
        candidate,
        chapter_script=_make_chapter_script(),
        blueprint=_make_blueprint(),
    )
    assert compiled["schema_version"] == "chapter-package-v1"
    assert "chapter_id" not in compiled
    assert "version" not in compiled
    issues = validate_chapter({**compiled, "chapter_id": "validation-only", "version": 1})
    assert issues == []


@pytest.mark.asyncio
async def test_workflow_publishes_second_chapter_preserving_existing_chapters(
    tmp_path: Path,
) -> None:
    png_path = tmp_path / "dummy.png"
    png_path.write_bytes(b"png")
    render_worker = _StubRenderWorker(png_path)
    book_id = "e" * 32
    blueprint = _make_blueprint(book_id)

    def dispatch(call: dict[str, Any]) -> AIMessage:
        actor = _actor_from_call(call)
        if actor.startswith("Researcher:"):
            return AIMessage(content=json.dumps({"track": actor, "notes": "verified"}))
        if actor == "ResearchSynthesizer":
            return AIMessage(content=_make_research_brief("02").model_dump_json())
        if actor == "PedagogicalArchitect":
            return AIMessage(content=_make_chapter_script("02").model_dump_json())
        if actor.startswith("LeadAuthor:s"):
            sid = actor.split(":", 1)[1]
            return AIMessage(content=_make_section_draft(sid).model_dump_json())
        if actor == "LeadAuthor:assessment":
            return AIMessage(content=json.dumps(_make_assessment()))
        if actor == "InteractiveSpecialist:sim1":
            return AIMessage(content=_make_interactive_artifact("sim1").model_dump_json())
        if actor == "InteractiveSpecialist:sc1":
            return AIMessage(content=_make_interactive_artifact("sc1").model_dump_json())
        if actor == "ContentEditor":
            return AIMessage(content=json.dumps({"findings": [], "transfer_passed": True}))
        if actor == "VisualLayoutCritic":
            return AIMessage(content=json.dumps({"findings": []}))
        raise AssertionError(f"Unexpected actor: {actor}")

    store = LibraryStore(tmp_path / "library.db")
    await store.setup()
    ch1_pkg = compile_candidate_package(
        _make_candidate_chapter(),
        chapter_script=_make_chapter_script("01"),
        blueprint=blueprint,
    )
    await store.save_book(
        book_id,
        {
            "book_id": book_id,
            "title": blueprint.title,
            "chapters": [{"source_key": "01", "content": ch1_pkg}],
        },
        expected_revision=0,
    )

    model = FakeChatModel(replies=[dispatch])
    async with open_checkpointer(tmp_path / "cp.sqlite") as saver:
        workflow = AuthoringWorkflow(
            artifact_root=tmp_path / "artifacts",
            chat_model=model,
            checkpointer=saver,
            store=store,
            render_worker=render_worker,
        )
        outcome = await workflow.run_chapter(book_id, "02", blueprint)

    assert outcome.status == "published"
    assert outcome.saved_catalog is not None
    assert outcome.saved_catalog["book_revision"] == 2
    assert [c["source_key"] for c in outcome.saved_catalog["chapters"]] == ["01", "02"]

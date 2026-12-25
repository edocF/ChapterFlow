"""Unit tests for Stage 5 dual-critic blind review gate, routing, and tiered fallback."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel, ConfigDict, ValidationError

from chapterflow.agent.tools.inspect_image import InspectImageTool
from chapterflow.authoring.artifacts import (
    ArtifactStore,
)
from chapterflow.authoring.models import (
    BlueprintChapter,
    BookBlueprint,
    ChapterScript,
    InteractiveArtifact,
    InteractiveSpec,
    ResearchBrief,
    ResearchFinding,
    ReviewReport,
    SectionDraft,
    SectionSpec,
)
from chapterflow.authoring.render_worker import RenderResult
from chapterflow.authoring.stages.review import (
    _VISUAL_SYSTEM_PROMPT,
    make_review_node,
    route_after_review,
)
from chapterflow.livingbook.chapter_contract import validate_chapter
from tests.fakes.chat_model import FakeChatModel


class _CandidateDoc(BaseModel):
    model_config = ConfigDict(extra="allow")


class _StubRenderWorker:
    def __init__(
        self,
        png: Path,
        *,
        console_errors: list[str] | None = None,
        page_errors: list[str] | None = None,
    ) -> None:
        self._png = png
        self._console_errors = list(console_errors or [])
        self._page_errors = list(page_errors or [])
        self.calls: list[tuple[dict[str, Any], Path]] = []

    async def render_chapter(
        self,
        chapter_package: dict[str, Any],
        out_dir: Path,
    ) -> RenderResult:
        self.calls.append((chapter_package, out_dir))
        return RenderResult(
            light_png=self._png,
            dark_png=self._png,
            console_errors=list(self._console_errors),
            page_errors=list(self._page_errors),
            interaction_events=[],
        )


def _make_blueprint() -> BookBlueprint:
    return BookBlueprint(
        book_id="b1",
        title="Async Python Internals",
        goal="Master single-threaded concurrency",
        chapters=[
            BlueprintChapter(
                chapter_key="01",
                title="Event Loop Mechanics",
                intent="Explain cooperative multitasking",
                status="in_progress",
            )
        ],
    )


def _make_chapter_script(*, with_interactions: bool = True) -> ChapterScript:
    interactions = (
        [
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
        ]
        if with_interactions
        else []
    )
    return ChapterScript(
        chapter_key="01",
        title="Event Loop Mechanics",
        running_example="Single-threaded web fetcher",
        glossary={"ready_queue": "FIFO runnable queue"},
        sections=[
            SectionSpec(
                section_id="s1",
                title="Why Single Threads Stall",
                entry_state="Knows sync I/O",
                conflict="Socket waits waste CPU",
                target_leap="Cooperative yielding",
                hook="How does the loop schedule tasks?",
            ),
            SectionSpec(
                section_id="s2",
                title="Inside the Ready Queue",
                entry_state="Understands yielding",
                conflict="Order of resumption",
                target_leap="FIFO turn-taking",
                hook="What blocks the loop?",
            ),
            SectionSpec(
                section_id="s3",
                title="Spotting Loop Starvation",
                entry_state="Knows FIFO turns",
                conflict="Sync CPU work freezes all tasks",
                target_leap="Offload CPU work",
                hook="Apply to production service",
            ),
        ],
        interactions=interactions,
        hidden_transfer_task={
            "scenario": "A webhook handler parses 50MB CSVs synchronously inside an async route.",
            "criteria": ["Identify loop starvation", "Offload CSV parsing to executor"],
        },
    )


def _make_interactive_artifacts() -> dict[str, InteractiveArtifact]:
    return {
        "sim1": InteractiveArtifact(
            component_id="sim1",
            kind="simulator",
            html="<div id='sim1'>Ready Queue Simulator</div>",
            scenario_dsl=None,
            telemetry_schema={"fields": ["step"]},
            verification_passed=False,
            issues=["clipped"],
        ),
        "sc1": InteractiveArtifact(
            component_id="sc1",
            kind="scenario",
            html=None,
            scenario_dsl={
                "steps": [
                    {
                        "id": "step1",
                        "prompt": "Latency spiked. What do you check?",
                        "options": [
                            {
                                "id": "opt1",
                                "label": "Profile CPU handlers",
                                "next_state": {},
                                "feedback": "Found blocking parser.",
                            }
                        ],
                    }
                ]
            },
            telemetry_schema={"fields": ["choice"]},
            verification_passed=True,
            issues=[],
        ),
    }


def _make_candidate_chapter() -> dict[str, Any]:
    return {
        "schema_version": "chapter-package-v2",
        "title": "Event Loop Mechanics",
        "sections": [
            {
                "section_id": "s1",
                "title": "Why Single Threads Stall",
                "lead_question": "Why does waiting freeze a thread?",
                "mental_model": "Await yields control during I/O wait.",
                "blocks": [{"type": "RichText", "content": "Intro prose."}],
            },
            {
                "section_id": "s2",
                "title": "Inside the Ready Queue",
                "lead_question": "Who runs next?",
                "mental_model": "FIFO queue.",
                "blocks": [
                    {
                        "type": "InteractiveSimulator",
                        "component_id": "sim1",
                        "title": "Ready Queue Stepper",
                        "html": "<div id='sim1'>Ready Queue Simulator</div>",
                        "verification_passed": False,
                    },
                    {"type": "RichText", "content": "Queue explanation."},
                ],
            },
            {
                "section_id": "s3",
                "title": "Spotting Loop Starvation",
                "lead_question": "Why do CPU loops freeze I/O?",
                "mental_model": "Offload CPU work.",
                "blocks": [
                    {
                        "type": "InteractiveScenario",
                        "component_id": "sc1",
                        "title": "Latency Spike Triage",
                        "scenario_dsl": {"steps": []},
                        "verification_passed": True,
                    }
                ],
            },
        ],
        "takeaway_checklist": ["Never run blocking CPU loops on the event loop thread."],
        "assessment": {
            "questions": [
                {
                    "id": "q1",
                    "prompt": "Why does sync json.loads stall concurrent requests?",
                    "choices": [
                        {"id": "a", "label": "It blocks the single event loop thread"},
                        {"id": "b", "label": "It exhausts OS threads"},
                    ],
                    "answer": "SECRET_ANSWER_KEY_A",
                    "correct_option_ids": ["SECRET_CORRECT_ID_A"],
                    "rubric": "SECRET_GRADING_RUBRIC",
                    "diagnostic_hints": ["SECRET_DIAGNOSTIC_HINT"],
                    "explanation": "SECRET_EXPLANATION_FOR_GRADER",
                }
            ]
        },
    }


@pytest.mark.asyncio
async def test_review_gate_halts_at_cap_when_pedagogical_blocker_coexists_with_widget_blocker(
    tmp_path: Path,
) -> None:
    """Review Focus #3: pedagogical blocker or failed transfer at cap (round 2) halts instead of degrading."""
    png = tmp_path / "full.png"
    png.write_bytes(b"png")

    reader_reply = AIMessage(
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
                        "message": "Skipped step before ready queue; failed hidden transfer task",
                    }
                ],
                "transfer_passed": False,
            }
        )
    )
    visual_reply = AIMessage(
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
                        "message": "Simulator canvas clipped on mobile",
                    }
                ]
            }
        )
    )
    node = make_review_node(
        FakeChatModel(replies=[reader_reply]),
        FakeChatModel(replies=[visual_reply]),
        render_worker=_StubRenderWorker(png),
        artifact_root=tmp_path,
    )

    events: list[tuple[str, dict[str, Any]]] = []
    state = {
        "book_id": "b1",
        "chapter_key": "01",
        "frozen_env": "<env/>",
        "revision_round": 2,
        "blueprint": _make_blueprint(),
        "chapter_script": _make_chapter_script(),
        "candidate_chapter": _make_candidate_chapter(),
        "interactive_artifacts": _make_interactive_artifacts(),
    }
    out = await node(
        state,
        {"configurable": {"thread_id": "b1:01", "on_progress": lambda k, **kw: events.append((k, kw))}},
    )

    assert out["publication_decision"] == "halt"
    assert out["pending_repair"] is None
    assert out["revision_round"] == 2
    assert route_after_review({**state, **out}) == "halt"

    # Must NOT degrade widget into static notice when halting.
    s2_blocks = out["candidate_chapter"]["sections"][1]["blocks"]
    assert any(b.get("type") == "InteractiveSimulator" for b in s2_blocks)
    assert "warnings" not in out["candidate_chapter"]

    assert any(k == "publication_halted" and kw.get("stage") == "review" for k, kw in events)
    store = ArtifactStore(tmp_path, "b1", "01")
    saved_report = store.load_json("review_report.json", ReviewReport)
    assert saved_report is not None
    assert saved_report.passed is False
    assert saved_report.transfer_passed is None


@pytest.mark.asyncio
async def test_review_gate_under_cap_routes_targeted_widget_repair_and_selectively_invalidates(
    tmp_path: Path,
) -> None:
    """Under cap (round 0) with interactive blocker routes to interactive and preserves section drafts."""
    png = tmp_path / "full.png"
    png.write_bytes(b"png")

    script = _make_chapter_script()
    artifacts = _make_interactive_artifacts()
    candidate = _make_candidate_chapter()

    store = ArtifactStore(tmp_path, "b1", "01")
    store.save_json("chapter_script.json", script)
    for sid in ("s1", "s2", "s3"):
        store.save_json(
            f"sections/{sid}.json",
            SectionDraft(
                section_id=sid,
                title=f"Section {sid}",
                markdown=f"Body {sid}",
                summary_for_next="next",
                interaction_anchors=[],
            ),
        )
    for cid, art in artifacts.items():
        store.save_json(f"interactive/{cid}.json", art)
    store.save_json("candidate_chapter.json", _CandidateDoc.model_validate(candidate))

    reader_pass = AIMessage(content='{"findings": [], "transfer_passed": true}')
    visual_widget_fail = AIMessage(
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
                        "message": "Simulator broken",
                    }
                ]
            }
        )
    )
    node = make_review_node(
        FakeChatModel(replies=[reader_pass]),
        FakeChatModel(replies=[visual_widget_fail]),
        render_worker=_StubRenderWorker(png),
        artifact_root=tmp_path,
    )

    events: list[tuple[str, dict[str, Any]]] = []
    state = {
        "book_id": "b1",
        "chapter_key": "01",
        "frozen_env": "<env/>",
        "revision_round": 0,
        "blueprint": _make_blueprint(),
        "chapter_script": script,
        "candidate_chapter": candidate,
        "interactive_artifacts": artifacts,
    }
    out = await node(
        state,
        {"configurable": {"thread_id": "b1:01", "on_progress": lambda k, **kw: events.append((k, kw))}},
    )

    assert out["publication_decision"] == "revise"
    assert out["revision_round"] == 1
    assert out["pending_repair"]["target_stage"] == "interactive"
    assert out["pending_repair"]["target_id"] == "sim1"
    assert out["pending_repair"]["component_ids"] == ["sim1"]
    assert "Simulator broken" in out["pending_repair"]["feedback"]
    assert route_after_review({**state, **out}) == "interactive"

    # Selective invalidation: sim1 + candidate_chapter.json removed, sections & sc1 preserved.
    assert store.load_json("interactive/sim1.json", InteractiveArtifact) is None
    assert store.load_json("candidate_chapter.json", _CandidateDoc) is None
    assert store.load_json("interactive/sc1.json", InteractiveArtifact) is not None
    assert store.load_json("sections/s1.json", SectionDraft) is not None
    assert store.load_json("sections/s2.json", SectionDraft) is not None
    assert store.load_json("sections/s3.json", SectionDraft) is not None

    assert any(
        k == "review_round"
        and kw.get("stage") == "review"
        and kw.get("detail") == "round 1 -> interactive"
        and kw.get("success") is False
        for k, kw in events
    )


@pytest.mark.asyncio
async def test_review_gate_degrades_only_widget_failure_at_cap_and_publishes(
    tmp_path: Path,
) -> None:
    """At cap (round 2) with ONLY interactive blockers and transfer_passed=True, degrades failing widget and publishes."""
    png = tmp_path / "full.png"
    png.write_bytes(b"png")

    reader_pass = AIMessage(content='{"findings": [], "transfer_passed": true}')
    visual_widget_fail = AIMessage(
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
                        "message": "Simulator broken",
                    }
                ]
            }
        )
    )
    node = make_review_node(
        FakeChatModel(replies=[reader_pass]),
        FakeChatModel(replies=[visual_widget_fail]),
        render_worker=_StubRenderWorker(png),
        artifact_root=tmp_path,
    )

    events: list[tuple[str, dict[str, Any]]] = []
    state = {
        "book_id": "b1",
        "chapter_key": "01",
        "frozen_env": "<env/>",
        "revision_round": 2,
        "blueprint": _make_blueprint(),
        "chapter_script": _make_chapter_script(),
        "candidate_chapter": _make_candidate_chapter(),
        "interactive_artifacts": _make_interactive_artifacts(),
    }
    out = await node(
        state,
        {"configurable": {"thread_id": "b1:01", "on_progress": lambda k, **kw: events.append((k, kw))}},
    )

    assert out["publication_decision"] == "degrade_and_publish"
    assert out["pending_repair"] is None
    assert route_after_review({**state, **out}) == "publish"

    degraded = out["candidate_chapter"]
    assert degraded["warnings"]
    assert any("sim1" in w for w in degraded["warnings"])

    s2_blocks = degraded["sections"][1]["blocks"]
    assert not any(b.get("component_id") == "sim1" and b.get("type") == "InteractiveSimulator" for b in s2_blocks)
    assert any(b.get("type") in {"PitfallBox", "RichText"} and "sim1" in json.dumps(b) for b in s2_blocks)

    # Healthy sc1 remains intact.
    s3_blocks = degraded["sections"][2]["blocks"]
    assert any(b.get("type") == "InteractiveScenario" and b.get("component_id") == "sc1" for b in s3_blocks)

    store = ArtifactStore(tmp_path, "b1", "01")
    saved_candidate = store.load_json("candidate_chapter.json", _CandidateDoc)
    saved_report = store.load_json("review_report.json", ReviewReport)
    assert saved_candidate is not None
    assert saved_candidate.model_dump(mode="json") == degraded
    assert saved_report is not None
    assert any(k == "publication_degraded" and kw.get("stage") == "review" for k, kw in events)


@pytest.mark.asyncio
async def test_review_gate_clean_pass_isolates_blind_reader_and_runs_only_two_critics(
    tmp_path: Path,
) -> None:
    """Clean pass publishes, strips answers/rubrics from SimulatedReader, and never runs a fact-checker critic."""
    legacy_profile = tmp_path / "books" / "b1" / "learner_profile.md"
    legacy_profile.parent.mkdir(parents=True)
    legacy_profile.write_text("Intermediate Python developer, new to asyncio internals", encoding="utf-8")
    png = tmp_path / "full.png"
    png.write_bytes(b"png")

    reader_model = FakeChatModel(
        replies=[
            AIMessage(
                content=json.dumps(
                    {
                        "findings": [
                            {
                                "critic": "reader",
                                "severity": "suggestion",
                                "target_stage": "author",
                                "target_id": "s1",
                                "message": "Consider a shorter lead-in sentence.",
                            }
                        ],
                        "transfer_passed": True,
                    }
                )
            )
        ]
    )
    visual_model = FakeChatModel(replies=[AIMessage(content='{"findings": []}')])
    render_worker = _StubRenderWorker(png)

    node = make_review_node(
        reader_model,
        visual_model,
        render_worker=render_worker,
        artifact_root=tmp_path,
    )

    frozen_env = "<env turn_started_at='2026-12-18T11:00:00Z'/>"
    state = {
        "book_id": "b1",
        "chapter_key": "01",
        "frozen_env": frozen_env,
        "revision_round": 0,
        "blueprint": _make_blueprint(),
        "research_brief": ResearchBrief(
            chapter_key="01",
            findings=[
                ResearchFinding(
                    track="primary_docs",
                    claim="SECRET_RESEARCH_LOG_CLAIM",
                    quote="quote",
                    url="https://example.com",
                    applicability="all",
                )
            ],
            analogies=["SECRET_RESEARCH_ANALOGY"],
            case_studies=[],
            misconceptions=[],
            evidence_gaps=[],
        ),
        "chapter_script": _make_chapter_script(),
        "section_drafts": {
            "s1": SectionDraft(
                section_id="s1",
                title="S1",
                markdown="SECRET_AUTHORING_DRAFT_TEXT",
                summary_for_next="SECRET_SUMMARY_FOR_NEXT",
                interaction_anchors=[],
            )
        },
        "candidate_chapter": _make_candidate_chapter(),
        "interactive_artifacts": _make_interactive_artifacts(),
    }

    out = await node(state, {"configurable": {"thread_id": "b1:01"}})

    assert out["publication_decision"] == "publish"
    assert out["pending_repair"] is None
    assert out["review_report"].passed is True
    assert out["review_report"].transfer_passed is None
    assert len(out["review_report"].findings) == 1
    assert route_after_review({**state, **out}) == "publish"

    # Strictly 2 isolated critics (no fact-checker critic).
    assert len(reader_model.calls) == 1
    assert len(visual_model.calls) == 1
    assert len(render_worker.calls) == 1

    reader_thread = reader_model.calls[0]["config"]["configurable"]["thread_id"]
    visual_thread = visual_model.calls[0]["config"]["configurable"]["thread_id"]
    assert reader_thread != visual_thread
    assert "review:reader:0" in reader_thread
    assert "review:visual:0" in visual_thread

    reader_prompt = "\n".join(str(m.content) for m in reader_model.calls[0]["messages"])
    assert frozen_env in reader_prompt
    assert "Intermediate Python developer" not in reader_prompt
    assert "A webhook handler parses 50MB CSVs" not in reader_prompt
    # Answer keys, rubrics, diagnostic hints, research logs, and authoring history must NOT leak.
    assert "SECRET_ANSWER_KEY_A" not in reader_prompt
    assert "SECRET_CORRECT_ID_A" not in reader_prompt
    assert "SECRET_GRADING_RUBRIC" not in reader_prompt
    assert "SECRET_DIAGNOSTIC_HINT" not in reader_prompt
    assert "SECRET_EXPLANATION_FOR_GRADER" not in reader_prompt
    assert "SECRET_RESEARCH_LOG_CLAIM" not in reader_prompt
    assert "SECRET_AUTHORING_DRAFT_TEXT" not in reader_prompt
    assert "SECRET_SUMMARY_FOR_NEXT" not in reader_prompt

    visual_prompt = "\n".join(str(m.content) for m in visual_model.calls[0]["messages"])
    assert frozen_env in visual_prompt
    assert json.dumps(str(png)) in visual_prompt
    assert "SECRET_RESEARCH_LOG_CLAIM" not in visual_prompt
    assert "SECRET_AUTHORING_DRAFT_TEXT" not in visual_prompt

    store = ArtifactStore(tmp_path, "b1", "01")
    saved = store.load_json("review_report.json", ReviewReport)
    assert saved is not None
    assert saved.passed is True


@pytest.mark.asyncio
async def test_review_gate_converts_render_errors_to_visual_blocker_and_retries_invalid_json(
    tmp_path: Path,
) -> None:
    """Deterministic page/console error conversion, 1 same-thread JSON retry, and optional inspect_tool."""
    png = tmp_path / "full.png"
    png.write_bytes(b"png")

    reader_model = FakeChatModel(
        replies=[
            AIMessage(content="not valid json"),
            AIMessage(content='{"findings": [], "transfer_passed": true}'),
        ]
    )
    visual_model = FakeChatModel(
        replies=[
            AIMessage(content='{"findings": "wrong type"}'),
            AIMessage(content='{"findings": []}'),
        ]
    )

    async def _fake_inspect_state(_session: str) -> Any:
        raise AssertionError("not expected to be called")

    inspect_tool = InspectImageTool(inspect_state=_fake_inspect_state, model="deepseek-flash")
    render_worker = _StubRenderWorker(
        png,
        console_errors=["Uncaught ReferenceError in sim1"],
        page_errors=["ChapterRenderer rejected package"],
    )

    node = make_review_node(
        reader_model,
        visual_model,
        render_worker=render_worker,
        artifact_root=tmp_path,
        inspect_tool=inspect_tool,
    )

    frozen_env = "<env turn_started_at='2026-12-18T11:00:00Z'/>"
    state = {
        "book_id": "b1",
        "chapter_key": "01",
        "frozen_env": frozen_env,
        "revision_round": 0,
        "blueprint": _make_blueprint(),
        "chapter_script": _make_chapter_script(),
        "candidate_chapter": _make_candidate_chapter(),
        "interactive_artifacts": _make_interactive_artifacts(),
    }
    out = await node(state, {"configurable": {"thread_id": "b1:01"}})

    # Both critics retried once on same thread with frozen_env="".
    assert len(reader_model.calls) == 2
    assert len(visual_model.calls) == 2
    reader_retry_humans = [m for m in reader_model.calls[1]["messages"] if m.type == "human"]
    assert len(reader_retry_humans) == 2
    assert frozen_env not in str(reader_retry_humans[-1].content)
    assert any(getattr(t, "name", None) == "inspect_image" for t in visual_model.calls[0]["tools"])

    # Deterministic visual blocker converted from console_errors/page_errors.
    assert out["publication_decision"] == "revise"
    assert route_after_review({**state, **out}) == "interactive"
    visual_blockers = [
        f for f in out["review_report"].findings if f.critic == "visual" and f.severity == "blocker"
    ]
    assert len(visual_blockers) == 1
    assert visual_blockers[0].target_id == "sim1"


@pytest.mark.asyncio
async def test_review_gate_upstream_priority_routing_and_ignores_legacy_transfer_result(
    tmp_path: Path,
) -> None:
    """Upstream priority (research > architect > author > interactive) and synthetic transfer blocker."""
    png = tmp_path / "full.png"
    png.write_bytes(b"png")

    script = _make_chapter_script()
    store = ArtifactStore(tmp_path, "b1", "01")
    for sid in ("s1", "s2", "s3"):
        store.save_json(
            f"sections/{sid}.json",
            SectionDraft(
                section_id=sid,
                title=f"Section {sid}",
                markdown=f"Body {sid}",
                summary_for_next="next",
                interaction_anchors=[],
            ),
        )
    store.save_json("candidate_chapter.json", _CandidateDoc.model_validate(_make_candidate_chapter()))

    # Case 1: author + interactive blockers -> routes to author and invalidates ONLY s2.
    reader_author_fail = AIMessage(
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
                        "message": "Jargon unexplained in s2",
                    }
                ],
                "transfer_passed": True,
            }
        )
    )
    visual_fail = AIMessage(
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
                        "message": "Overflow",
                    }
                ]
            }
        )
    )
    node = make_review_node(
        FakeChatModel(replies=[reader_author_fail]),
        FakeChatModel(replies=[visual_fail]),
        render_worker=_StubRenderWorker(png),
        artifact_root=tmp_path,
    )
    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "revision_round": 0,
            "blueprint": _make_blueprint(),
            "chapter_script": script,
            "candidate_chapter": _make_candidate_chapter(),
            "interactive_artifacts": _make_interactive_artifacts(),
        },
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert out["publication_decision"] == "revise"
    assert out["pending_repair"]["target_stage"] == "author"
    assert out["pending_repair"]["section_ids"] == ["s2"]
    assert route_after_review({"publication_decision": out["publication_decision"], "pending_repair": out["pending_repair"]}) == ["author", "interactive"]
    assert store.load_json("sections/s2.json", SectionDraft) is None
    assert store.load_json("sections/s1.json", SectionDraft) is not None
    assert store.load_json("sections/s3.json", SectionDraft) is not None

    # Legacy test results and stylistic objections cannot block this tutorial.
    reader_transfer_fail = AIMessage(content=json.dumps({
        "transfer_passed": False,
        "findings": [{
            "severity": "blocker", "target_stage": "author", "target_id": "assessment",
            "message": "The choices are easy to guess.",
        }],
    }))
    visual_ok = AIMessage(content=json.dumps({"findings": [{
        "severity": "blocker", "target_stage": "author", "target_id": "s2",
        "message": "The paragraph has no illustration.",
    }]}))
    node2 = make_review_node(
        FakeChatModel(replies=[reader_transfer_fail]),
        FakeChatModel(replies=[visual_ok]),
        render_worker=_StubRenderWorker(png),
        artifact_root=tmp_path,
    )
    out2 = await node2(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "revision_round": 0,
            "blueprint": _make_blueprint(),
            "chapter_script": script,
            "candidate_chapter": _make_candidate_chapter(),
            "interactive_artifacts": _make_interactive_artifacts(),
        },
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert out2["publication_decision"] == "publish"
    assert out2["pending_repair"] is None
    assert len(out2["review_report"].findings) == 2
    assert all(finding.severity == "suggestion" for finding in out2["review_report"].findings)


@pytest.mark.asyncio
async def test_review_gate_raises_when_critic_retry_remains_invalid(tmp_path: Path) -> None:
    """Validation retry is bounded to 1 same-thread attempt and raises if still malformed."""
    png = tmp_path / "full.png"
    png.write_bytes(b"png")

    reader_model = FakeChatModel(
        replies=[
            AIMessage(content="not json"),
            AIMessage(content='{"findings": 42}'),
        ]
    )
    visual_model = FakeChatModel(replies=[AIMessage(content='{"findings": []}')])

    node = make_review_node(
        reader_model,
        visual_model,
        render_worker=_StubRenderWorker(png),
        artifact_root=tmp_path,
    )

    with pytest.raises((ValidationError, ValueError)):
        await node(
            {
                "book_id": "b1",
                "chapter_key": "01",
                "frozen_env": "<env/>",
                "revision_round": 0,
                "blueprint": _make_blueprint(),
                "chapter_script": _make_chapter_script(),
                "candidate_chapter": _make_candidate_chapter(),
                "interactive_artifacts": _make_interactive_artifacts(),
            },
            {"configurable": {"thread_id": "b1:01"}},
        )
    assert len(reader_model.calls) == 2


@pytest.mark.asyncio
async def test_visual_critic_compiles_v2_candidate_to_valid_v1_package_and_inspects_local_png(
    tmp_path: Path,
) -> None:
    """Blocker 1 & 2 regression: Stage 5 compiles candidate_chapter to v1 before render_chapter and uses inspect_render_image."""
    assert "inspect_render_image" in _VISUAL_SYSTEM_PROMPT
    assert "inspect_image" not in _VISUAL_SYSTEM_PROMPT

    store = ArtifactStore(tmp_path, "b1", "01")
    render_dir = store.base_dir / "renders" / "chapter" / "round_0"
    render_dir.mkdir(parents=True, exist_ok=True)
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
    light_png = render_dir / "chapter_light.png"
    dark_png = render_dir / "chapter_dark.png"
    light_png.write_bytes(png_bytes)
    dark_png.write_bytes(png_bytes)

    class _ExactRenderWorker:
        def __init__(self) -> None:
            self.calls: list[tuple[dict[str, Any], Path]] = []

        async def render_chapter(self, chapter_package: dict[str, Any], out_dir: Path) -> RenderResult:
            self.calls.append((chapter_package, out_dir))
            return RenderResult(
                light_png=light_png,
                dark_png=dark_png,
                console_errors=[],
                page_errors=[],
                interaction_events=[],
            )

    render_worker = _ExactRenderWorker()
    reader_model = FakeChatModel(replies=[AIMessage(content='{"findings": [], "transfer_passed": true}')])
    visual_model = FakeChatModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "inspect_render_image",
                        "args": {"path": str(light_png)},
                        "id": "call_vis_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content='{"findings": []}'),
        ]
    )

    node = make_review_node(
        reader_model,
        visual_model,
        render_worker=render_worker,
        artifact_root=tmp_path,
    )
    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "revision_round": 0,
            "blueprint": _make_blueprint(),
            "chapter_script": _make_chapter_script(),
            "candidate_chapter": _make_candidate_chapter(),
            "interactive_artifacts": _make_interactive_artifacts(),
        },
        {"configurable": {"thread_id": "b1:01"}},
    )

    assert out["publication_decision"] == "publish"
    assert len(render_worker.calls) == 1
    rendered_pkg, _ = render_worker.calls[0]
    assert rendered_pkg["schema_version"] == "chapter-package-v1"
    assert rendered_pkg["chapter_id"] == "preview-01"
    assert rendered_pkg["version"] == 1
    assert validate_chapter(rendered_pkg) == []

    # VisualLayoutCritic received inspect_render_image and saw multimodal image_url block.
    assert any(getattr(t, "name", None) == "inspect_render_image" for t in visual_model.calls[0]["tools"])
    second_call_msgs = visual_model.calls[1]["messages"]
    tool_msg = next(m for m in second_call_msgs if m.type == "tool" and m.name == "inspect_render_image")
    assert isinstance(tool_msg.content, list)
    assert any(
        isinstance(part, dict)
        and part.get("type") == "image_url"
        and str(part.get("image_url", {}).get("url", "")).startswith("data:image/png;base64,")
        for part in tool_msg.content
    )

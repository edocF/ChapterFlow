"""Unit tests for Stage 3A serial section-by-section LeadAuthor node."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.models import (
    ChapterScript,
    InteractiveSpec,
    ResearchBrief,
    ResearchFinding,
    SectionDraft,
    SectionSpec,
)
from chapterflow.authoring.stages.author import make_author_node
from tests.fakes.chat_model import FakeChatModel


def _make_research_brief(chapter_key: str = "01") -> ResearchBrief:
    return ResearchBrief(
        chapter_key=chapter_key,
        findings=[
            ResearchFinding(
                track="primary_docs",
                claim="Event loop executes one callback at a time",
                quote="runs one callback",
                url="https://docs.python.org/3/library/asyncio-eventloop.html",
                applicability="Single thread",
            )
        ],
        analogies=["Single waiter serving tables"],
        case_studies=["Single-threaded web fetcher"],
        misconceptions=["await spawns a background thread"],
        evidence_gaps=["Compare uvloop vs default policy"],
    )


def _make_chapter_script(chapter_key: str = "01") -> ChapterScript:
    return ChapterScript(
        chapter_key=chapter_key,
        title="Event Loop Mechanics",
        running_example="Single-threaded web fetcher",
        glossary={"coro": "Coroutine object awaiting scheduling", "ready_queue": "FIFO runnable queue"},
        sections=[
            SectionSpec(
                section_id="s1",
                title="Why Single Threads Stall",
                entry_state="Knows synchronous requests",
                conflict="Sequential HTTP waits waste CPU",
                target_leap="See cooperative yielding at I/O boundaries",
                hook="How does one thread track many sockets?",
                key_takeaway_anchors=["I/O blocking vs CPU work"],
            ),
            SectionSpec(
                section_id="s2",
                title="Inside the Ready Queue",
                entry_state="Knows blocking stalls threads",
                conflict="How tasks resume in predictable order",
                target_leap="Trace FIFO ready queue scheduling",
                hook="What happens if a task never awaits?",
                key_takeaway_anchors=["FIFO turn-taking", "await yields control"],
            ),
            SectionSpec(
                section_id="s3",
                title="Spotting Loop Starvation",
                entry_state="Understands ready queue turns",
                conflict="One synchronous parser freezes everything",
                target_leap="Offload CPU-heavy steps to executors",
                hook="Test your diagnosis on a live outage",
                key_takeaway_anchors=["Never block the loop thread"],
            ),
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
                controls=["step", "block_io"],
                expected_insight="Only one coroutine runs between awaits",
                telemetry_fields=["steps_taken", "blocked_count"],
            ),
            InteractiveSpec(
                component_id="sc1",
                section_id="s3",
                kind="scenario",
                placement="after_explain",
                title="Latency Spike Triage",
                prompt_goal="Diagnose an event loop freeze",
                initial_state={"latency_ms": 950},
                controls=["inspect_stack", "offload_executor"],
                expected_insight="Move CPU parsing off the loop thread",
                telemetry_fields=["decisions", "resolved"],
            ),
        ],
        hidden_transfer_task={
            "scenario": "SECRET_TRANSFER_SCENARIO_200MB_CSV_BOT",
            "criteria": ["Identify synchronous CPU bottleneck", "Offload parsing to executor"],
        },
    )


def _make_section_draft(
    section_id: str,
    title: str | None = None,
    *,
    anchors: list[str] | None = None,
) -> SectionDraft:
    resolved_title = title or f"Title {section_id}"
    anchor_list = anchors if anchors is not None else []
    placeholder_block = "\n\n".join(f"{{{{interaction:{cid}}}}}" for cid in anchor_list)
    body = f"## {resolved_title}\n\nFocused prose for {section_id}."
    if placeholder_block:
        body = f"{body}\n\n{placeholder_block}\n\nFollow-up insight for {section_id}."
    return SectionDraft(
        section_id=section_id,
        title=resolved_title,
        markdown=body,
        summary_for_next=f"Summary after {section_id}: key leap completed.",
        interaction_anchors=anchor_list,
    )


def _make_assessment_payload() -> dict[str, Any]:
    return {
        "questions": [
            {
                "id": "q1",
                "prompt": "In the Single-threaded web fetcher, why does a sync json.loads(50MB) stall all sockets?",
                "choices": ["A", "B", "C"],
                "answer": "A",
                "diagnostic_explanations": {
                    "B": "await does not preempt CPU work on another thread.",
                    "C": "ready_queue only advances when the running task yields.",
                },
            },
            {
                "id": "q2",
                "prompt": "Which order do two ready coroutines resume in after both sockets become readable?",
                "choices": ["A", "B"],
                "answer": "A",
                "diagnostic_explanations": {
                    "B": "Callbacks enter the FIFO ready queue in readiness order.",
                },
            },
        ]
    }


@pytest.mark.asyncio
async def test_author_node_serial_sections_without_assessment(tmp_path: Path) -> None:
    """Authors sections serially s1->s2->s3 with prior summaries & interaction contracts,."""
    script = _make_chapter_script()
    brief = _make_research_brief()

    d1 = _make_section_draft("s1", "Why Single Threads Stall")
    d2 = _make_section_draft("s2", "Inside the Ready Queue", anchors=["sim1"])
    d3 = _make_section_draft("s3", "Spotting Loop Starvation", anchors=["sc1"])
    assessment = _make_assessment_payload()

    model = FakeChatModel(
        replies=[
            AIMessage(content=f"```json\n{d1.model_dump_json()}\n```"),
            AIMessage(content=d2.model_dump_json()),
            AIMessage(content=d3.model_dump_json()),
            AIMessage(content=f"```json\n{json.dumps(assessment)}\n```"),
        ]
    )
    node = make_author_node(model, artifact_root=tmp_path)

    events: list[tuple[str, dict[str, Any]]] = []
    frozen_env = "<env turn_started_at='2026-12-18T10:00:00Z'/>"
    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": frozen_env,
            "research_brief": brief,
            "chapter_script": script,
        },
        {
            "configurable": {
                "thread_id": "b1:01",
                "on_progress": lambda kind, **kw: events.append((kind, kw)),
            }
        },
    )

    assert len(model.calls) == 3
    for call in model.calls:
        assert call["tools"] == []
        sys_prompt = str(call["messages"][0].content)
        assert "HTML" in sys_prompt or "html" in sys_prompt
        assert "{{interaction:" in sys_prompt

    # Section 1 receives running_example, glossary, brief, and no hidden_transfer_task leak.
    p1 = str(model.calls[0]["messages"][1].content)
    assert p1.startswith(frozen_env)
    for call in model.calls[1:]:
        assert call["messages"][0].content == model.calls[0]["messages"][0].content
        assert str(call["messages"][1].content).startswith(frozen_env)
    assert "Single-threaded web fetcher" in p1
    assert "ready_queue" in p1
    assert "Single waiter serving tables" in p1
    assert "SECRET_TRANSFER_SCENARIO_200MB_CSV_BOT" not in p1

    # Section 2 receives Section 1's summary_for_next and {{interaction:sim1}} contract.
    p2 = str(model.calls[1]["messages"][1].content)
    assert d1.summary_for_next in p2
    assert "sim1" in p2
    assert "{{interaction:sim1}}" in p2
    assert "before_explain" in p2
    assert "SECRET_TRANSFER_SCENARIO_200MB_CSV_BOT" not in p2

    # Section 3 receives both s1 and s2 summaries and sc1 contract.
    p3 = str(model.calls[2]["messages"][1].content)
    assert d1.summary_for_next in p3
    assert d2.summary_for_next in p3
    assert "sc1" in p3
    assert "{{interaction:sc1}}" in p3

    # Outputs and persisted artifacts.
    assert set(out["section_drafts"].keys()) == {"s1", "s2", "s3"}
    assert out["section_drafts"]["s1"] == d1
    assert out["section_drafts"]["s2"] == d2
    assert out["section_drafts"]["s3"] == d3
    assert out["assessment"] == {}
    assert out["pending_repair"] is None

    store = ArtifactStore(tmp_path, "b1", "01")
    assert store.load_json("sections/s1.json", SectionDraft) == d1
    assert store.load_json("sections/s2.json", SectionDraft) == d2
    assert store.load_json("sections/s3.json", SectionDraft) == d3
    assess_path = store.base_dir / "assessment_draft.json"
    assert not assess_path.exists()

    started_actors = [
        kw.get("actor")
        for kind, kw in events
        if kind == "stage_started" and kw.get("stage") == "author"
    ]
    assert started_actors == [
        "LeadAuthor:s1",
        "LeadAuthor:s2",
        "LeadAuthor:s3",
    ]
    finished_success = [
        (kw.get("actor"), kw.get("success"))
        for kind, kw in events
        if kind == "stage_finished" and kw.get("stage") == "author"
    ]
    assert finished_success == [
        ("LeadAuthor:s1", True),
        ("LeadAuthor:s2", True),
        ("LeadAuthor:s3", True),
    ]


@pytest.mark.asyncio
async def test_author_node_resumes_skipping_persisted_sections(tmp_path: Path) -> None:
    """Pre-saved sections/s1.json is reused with 0 LLM calls; s2 still receives s1 summary_for_next."""
    script = _make_chapter_script()
    store = ArtifactStore(tmp_path, "b1", "01")
    persisted_s1 = _make_section_draft("s1", "Why Single Threads Stall")
    store.save_json("sections/s1.json", persisted_s1)

    d2 = _make_section_draft("s2", "Inside the Ready Queue", anchors=["sim1"])
    d3 = _make_section_draft("s3", "Spotting Loop Starvation", anchors=["sc1"])
    assessment = _make_assessment_payload()

    model = FakeChatModel(
        replies=[
            AIMessage(content=d2.model_dump_json()),
            AIMessage(content=d3.model_dump_json()),
            AIMessage(content=json.dumps(assessment)),
        ]
    )
    node = make_author_node(model, artifact_root=tmp_path)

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
    # First call must be for s2, and must include persisted s1 summary_for_next.
    first_prompt = str(model.calls[0]["messages"][1].content)
    assert "Inside the Ready Queue" in first_prompt
    assert persisted_s1.summary_for_next in first_prompt

    assert out["section_drafts"]["s1"] == persisted_s1
    assert out["section_drafts"]["s2"] == d2
    assert out["section_drafts"]["s3"] == d3
    assert out["assessment"] == {}
    assert out["pending_repair"] is None


@pytest.mark.asyncio
async def test_author_node_targeted_repair_rewrites_only_target_section(tmp_path: Path) -> None:
    """Targeted repair with section_ids=['s2'] calls model once and preserves s1, s3, and assessment."""
    script = _make_chapter_script()
    store = ArtifactStore(tmp_path, "b1", "01")
    d1 = _make_section_draft("s1", "Why Single Threads Stall")
    d2_old = _make_section_draft("s2", "Inside the Ready Queue", anchors=["sim1"])
    d3 = _make_section_draft("s3", "Spotting Loop Starvation", anchors=["sc1"])
    assessment = _make_assessment_payload()

    store.save_json("sections/s1.json", d1)
    store.save_json("sections/s2.json", d2_old)
    store.save_json("sections/s3.json", d3)
    assess_path = store.base_dir / "assessment_draft.json"
    assess_path.write_text(json.dumps(assessment), encoding="utf-8")

    d2_new = SectionDraft(
        section_id="s2",
        title="Inside the Ready Queue",
        markdown="## Inside the Ready Queue\n\nQueue order is strictly FIFO.\n\n{{interaction:sim1}}",
        summary_for_next="FIFO queue order established.",
        interaction_anchors=["sim1"],
    )
    model = FakeChatModel(replies=[AIMessage(content=d2_new.model_dump_json())])
    node = make_author_node(model, artifact_root=tmp_path)

    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "chapter_script": script,
            "revision_round": 1,
            "pending_repair": {
                "target_stage": "author",
                "section_ids": ["s2"],
                "feedback": "Explain queue order",
            },
        },
        {"configurable": {"thread_id": "b1:01"}},
    )

    assert len(model.calls) == 1
    repair_prompt = str(model.calls[0]["messages"][1].content)
    assert "Explain queue order" in repair_prompt
    assert json.dumps(d2_old.markdown) in repair_prompt
    assert d1.summary_for_next in repair_prompt

    assert out["section_drafts"]["s1"] == d1
    assert out["section_drafts"]["s2"] == d2_new
    assert out["section_drafts"]["s3"] == d3
    assert out["assessment"] == {}
    assert out["pending_repair"] is None

    assert store.load_json("sections/s1.json", SectionDraft) == d1
    assert store.load_json("sections/s2.json", SectionDraft) == d2_new
    assert store.load_json("sections/s3.json", SectionDraft) == d3
    assert json.loads(assess_path.read_text(encoding="utf-8")) == assessment


@pytest.mark.asyncio
async def test_author_node_retries_once_on_bad_section_json_and_normalizes_id_title(
    tmp_path: Path,
) -> None:
    """Bad JSON triggers 1 bounded retry on same thread (frozen_env=''); omits section_id/title still normalize."""
    script = _make_chapter_script()
    store = ArtifactStore(tmp_path, "b1", "01")
    # Pre-persist s2, s3, assessment so we isolate s1 retry cleanly.
    d2 = _make_section_draft("s2", "Inside the Ready Queue", anchors=["sim1"])
    d3 = _make_section_draft("s3", "Spotting Loop Starvation", anchors=["sc1"])
    assessment = _make_assessment_payload()
    store.save_json("sections/s2.json", d2)
    store.save_json("sections/s3.json", d3)
    (store.base_dir / "assessment_draft.json").write_text(json.dumps(assessment), encoding="utf-8")

    # Reply 1: invalid JSON; Reply 2: valid payload omitting section_id and title.
    omitted_id_payload = {
        "markdown": "## Why Single Threads Stall\n\nRecovered prose.",
        "summary_for_next": "Recovered summary.",
        "interaction_anchors": [],
    }
    model = FakeChatModel(
        replies=[
            AIMessage(content="not valid json {"),
            AIMessage(content=json.dumps(omitted_id_payload)),
        ]
    )
    node = make_author_node(model, artifact_root=tmp_path)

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
    retry_messages = model.calls[1]["messages"]
    assert len(retry_messages) >= 4
    assert str(retry_messages[1].content).startswith(frozen_env)
    retry_human = str(retry_messages[-1].content)
    assert not retry_human.startswith(frozen_env)

    s1_draft = out["section_drafts"]["s1"]
    assert s1_draft.section_id == "s1"
    assert s1_draft.title == "Why Single Threads Stall"
    assert store.load_json("sections/s1.json", SectionDraft) == s1_draft


@pytest.mark.asyncio
async def test_author_node_raises_after_bounded_section_retry_without_saving_bad_section(
    tmp_path: Path,
) -> None:
    """Second invalid SectionDraft raises without persisting the failed section, preserving earlier ones."""
    script = _make_chapter_script()
    d1 = _make_section_draft("s1", "Why Single Threads Stall")

    model = FakeChatModel(
        replies=[
            AIMessage(content=d1.model_dump_json()),
            AIMessage(content='{"markdown": "missing summary and anchors"}'),
            AIMessage(content='{"markdown": "still missing summary and anchors"}'),
        ]
    )
    node = make_author_node(model, artifact_root=tmp_path)

    with pytest.raises((ValidationError, ValueError)):
        await node(
            {
                "book_id": "b1",
                "chapter_key": "01",
                "frozen_env": "<env/>",
                "chapter_script": script,
            },
            {"configurable": {"thread_id": "b1:01"}},
        )

    assert len(model.calls) == 3
    store = ArtifactStore(tmp_path, "b1", "01")
    # s1 was persisted immediately after finishing, whereas failed s2 was not saved.
    assert store.load_json("sections/s1.json", SectionDraft) == d1
    assert store.load_json("sections/s2.json", SectionDraft) is None

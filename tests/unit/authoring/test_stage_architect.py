"""Unit tests for Stage 2 Pedagogical Architect (ChapterScript) node."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.models import (
    BlueprintChapter,
    BookBlueprint,
    ChapterScript,
    InteractiveSpec,
    ResearchBrief,
    ResearchFinding,
    SectionSpec,
)
from chapterflow.authoring.stages.architect import make_architect_node
from tests.fakes.chat_model import FakeChatModel


def _make_blueprint(book_id: str = "b1", chapter_key: str = "01") -> BookBlueprint:
    return BookBlueprint(
        book_id=book_id,
        title="Async Python",
        goal="Master asyncio fundamentals",
        chapters=[
            BlueprintChapter(
                chapter_key=chapter_key,
                title="Event Loop",
                intent="Understand single-threaded cooperative scheduling",
                status="pending",
                focus="ready queue vs blocking I/O",
                prerequisites=["generators"],
            )
        ],
    )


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
        evidence_gaps=[],
    )


def _make_valid_script(
    *,
    chapter_key: str = "01",
    section_count: int = 3,
    include_interactions: bool = True,
) -> ChapterScript:
    sections = [
        SectionSpec(
            section_id=f"s{i}",
            title=f"Section {i}",
            entry_state=f"entry {i}",
            conflict=f"conflict {i}",
            target_leap=f"leap {i}",
            hook=f"hook {i}",
            key_takeaway_anchors=[f"anchor {i}"],
        )
        for i in range(1, section_count + 1)
    ]
    interactions: list[InteractiveSpec] = []
    if include_interactions:
        interactions = [
            InteractiveSpec(
                component_id="sim_loop",
                section_id="s2",
                kind="simulator",
                placement="before_explain",
                title="Loop Stepper",
                prompt_goal="Step through ready queue execution",
                initial_state={"queue": ["t1", "t2"]},
                controls=["step", "block_io"],
                expected_insight="Only one coroutine runs between awaits",
                telemetry_fields=["steps_taken", "blocked_count"],
            ),
            InteractiveSpec(
                component_id="sc_stall",
                section_id="s3",
                kind="scenario",
                placement="after_explain",
                title="Prod Freeze Triage",
                prompt_goal="Choose how to diagnose and fix an event loop stall",
                initial_state={"latency_ms": 900},
                controls=["inspect_stack", "offload_executor"],
                expected_insight="CPU-bound work must leave the event loop thread",
                telemetry_fields=["decisions", "resolved"],
            ),
        ]
    return ChapterScript(
        chapter_key=chapter_key,
        title="Event Loop",
        running_example="Single-threaded web fetcher",
        glossary={"coro": "Coroutine object awaiting scheduling"},
        sections=sections,
        interactions=interactions,
        hidden_transfer_task={
            "scenario": "Fix an async bot freezing while parsing a 200MB CSV",
            "criteria": ["Identify synchronous CPU bottleneck", "Offload parsing to executor"],
        },
    )


@pytest.mark.asyncio
async def test_architect_node_outputs_validated_script_and_auto_selects_interactions(
    tmp_path: Path,
) -> None:
    """Happy path produces 3..5 sections, simulator + scenario specs, hidden_transfer_task, and artifact."""
    script = _make_valid_script()
    model = FakeChatModel(replies=[AIMessage(content=f"```json\n{script.model_dump_json()}\n```")])
    node = make_architect_node(model, artifact_root=tmp_path)

    events: list[tuple[str, dict[str, Any]]] = []
    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env turn_started_at='2026-12-18T10:00:00Z'/>",
            "blueprint": _make_blueprint(),
            "research_brief": _make_research_brief(),
        },
        {
            "configurable": {
                "thread_id": "b1:01",
                "on_progress": lambda kind, **kw: events.append((kind, kw)),
            }
        },
    )

    assert len(model.calls) == 1
    assert model.calls[0]["tools"] == []
    sys_prompt = str(model.calls[0]["messages"][0].content)
    assert "Do NOT write chapter prose" in sys_prompt
    user_prompt = str(model.calls[0]["messages"][1].content)
    assert "Single waiter serving tables" in user_prompt
    assert "ready queue vs blocking I/O" in user_prompt

    produced = out["chapter_script"]
    assert isinstance(produced, ChapterScript)
    assert 3 <= len(produced.sections) <= 5
    assert {item.kind for item in produced.interactions} == {"simulator", "scenario"}
    assert "scenario" in produced.hidden_transfer_task
    assert "criteria" in produced.hidden_transfer_task
    assert out["current_stage"] == "produce"
    assert out["pending_repair"] is None

    assert any(
        kind == "stage_started"
        and kw.get("stage") == "architect"
        and kw.get("actor") == "PedagogicalArchitect"
        for kind, kw in events
    )
    assert any(
        kind == "stage_finished"
        and kw.get("stage") == "architect"
        and kw.get("actor") == "PedagogicalArchitect"
        and kw.get("success") is True
        for kind, kw in events
    )

    persisted = ArtifactStore(tmp_path, "b1", "01").load_json(
        "chapter_script.json", ChapterScript
    )
    assert persisted == produced


@pytest.mark.asyncio
async def test_architect_node_retries_once_on_schema_validation_error(
    tmp_path: Path,
) -> None:
    """Invalid ChapterScript (only 1 section) triggers one same-thread retry with ValidationError."""
    bad_payload = {
        "chapter_key": "01",
        "title": "Event Loop",
        "running_example": "Single-threaded web fetcher",
        "glossary": {"coro": "Coroutine object"},
        "sections": [
            {
                "section_id": "s1",
                "title": "Only one section",
                "entry_state": "knows sync",
                "conflict": "blocking stalls",
                "target_leap": "need async",
                "hook": "next",
                "key_takeaway_anchors": ["one"],
            }
        ],
        "interactions": [],
        "hidden_transfer_task": {"scenario": "CSV parse freeze", "criteria": ["Offload"]},
    }
    valid_script = _make_valid_script()

    model = FakeChatModel(
        replies=[
            AIMessage(content=json.dumps(bad_payload)),
            AIMessage(content=valid_script.model_dump_json()),
        ]
    )
    node = make_architect_node(model, artifact_root=tmp_path)

    frozen_env = "<env turn_started_at='2026-12-18T10:00:00Z'/>"
    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": frozen_env,
            "research_brief": _make_research_brief(),
        },
        {"configurable": {"thread_id": "b1:01"}},
    )

    assert len(model.calls) == 2
    # Same InMemorySaver thread keeps first turn in history and passes frozen_env="" on retry.
    retry_messages = model.calls[1]["messages"]
    assert len(retry_messages) >= 4
    assert str(retry_messages[1].content).startswith(frozen_env)
    retry_human = str(retry_messages[-1].content)
    assert not retry_human.startswith(frozen_env)
    assert "sections" in retry_human
    assert "at least 3 items" in retry_human

    assert len(out["chapter_script"].sections) == 3
    assert out["current_stage"] == "produce"
    assert out["pending_repair"] is None
    assert (
        ArtifactStore(tmp_path, "b1", "01").load_json("chapter_script.json", ChapterScript)
        == valid_script
    )


@pytest.mark.asyncio
async def test_architect_node_raises_when_retry_still_invalid(tmp_path: Path) -> None:
    """Bounded to one retry: second invalid reply raises ValidationError without persisting."""
    dangling_payload = {
        "chapter_key": "01",
        "title": "Event Loop",
        "running_example": "Web fetcher",
        "glossary": {},
        "sections": [
            {
                "section_id": f"s{i}",
                "title": f"S{i}",
                "entry_state": "e",
                "conflict": "c",
                "target_leap": "l",
                "hook": "h",
            }
            for i in (1, 2, 3)
        ],
        "interactions": [
            {
                "component_id": "sim1",
                "section_id": "s99",
                "kind": "simulator",
                "placement": "before_explain",
                "title": "Sim",
                "prompt_goal": "g",
                "initial_state": {},
                "controls": ["step"],
                "expected_insight": "i",
                "telemetry_fields": ["step"],
            }
        ],
        "hidden_transfer_task": {"scenario": "x", "criteria": ["y"]},
    }
    model = FakeChatModel(
        replies=[
            AIMessage(content=json.dumps(dangling_payload)),
            AIMessage(content=json.dumps(dangling_payload)),
        ]
    )
    node = make_architect_node(model, artifact_root=tmp_path)

    with pytest.raises(ValidationError):
        await node(
            {
                "book_id": "b1",
                "chapter_key": "01",
                "frozen_env": "<env/>",
                "research_brief": _make_research_brief(),
            },
            {"configurable": {"thread_id": "b1:01"}},
        )

    assert len(model.calls) == 2
    assert "s99" in str(model.calls[1]["messages"][-1].content)
    assert (
        ArtifactStore(tmp_path, "b1", "01").load_json("chapter_script.json", ChapterScript)
        is None
    )


@pytest.mark.asyncio
async def test_architect_node_reuses_cached_script_and_handles_targeted_repair(
    tmp_path: Path,
) -> None:
    """Cached chapter_script.json is reused with 0 LLM calls unless pending_repair targets architect."""
    existing = _make_valid_script(section_count=3)
    store = ArtifactStore(tmp_path, "b1", "01")
    store.save_json("chapter_script.json", existing)

    # 1. No pending_repair -> reuse cached script with 0 LLM calls.
    no_call_model = FakeChatModel(replies=[RuntimeError("must not call LLM")])
    cached_node = make_architect_node(no_call_model, artifact_root=tmp_path)
    reused = await cached_node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "research_brief": _make_research_brief(),
        },
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert len(no_call_model.calls) == 0
    assert reused["chapter_script"] == existing
    assert reused["current_stage"] == "produce"
    assert reused["pending_repair"] is None

    # 2. Unrelated pending_repair targeting author -> still reuse cached script with 0 LLM calls.
    reused_other = await cached_node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "research_brief": _make_research_brief(),
            "pending_repair": {
                "target_stage": "author",
                "section_ids": ["s2"],
                "feedback": "Clarify s2 transition",
            },
        },
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert len(no_call_model.calls) == 0
    assert reused_other["chapter_script"] == existing

    # 3. Targeted pending_repair for architect -> includes existing_script & feedback, patches script.
    patched = _make_valid_script(section_count=4)
    repair_model = FakeChatModel(replies=[AIMessage(content=patched.model_dump_json())])
    repair_node = make_architect_node(repair_model, artifact_root=tmp_path)
    feedback = "Split s2 cognitive leap so ready queue ordering is introduced before callbacks"
    repaired = await repair_node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "blueprint": _make_blueprint(),
            "research_brief": _make_research_brief(),
            "revision_round": 1,
            "pending_repair": {
                "target_stage": "architect",
                "target_id": "s2",
                "feedback": feedback,
            },
        },
        {"configurable": {"thread_id": "b1:01"}},
    )

    assert len(repair_model.calls) == 1
    repair_prompt = str(repair_model.calls[0]["messages"][-1].content)
    assert feedback in repair_prompt
    assert "sim_loop" in repair_prompt
    assert "Single-threaded web fetcher" in repair_prompt
    assert len(repaired["chapter_script"].sections) == 4
    assert repaired["current_stage"] == "produce"
    assert repaired["pending_repair"] is None
    assert store.load_json("chapter_script.json", ChapterScript) == patched

"""Unit tests for Stage 1 4-track parallel research & ResearchBrief synthesizer."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool

from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.models import (
    BlueprintChapter,
    BookBlueprint,
    ResearchBrief,
    ResearchFinding,
)
from chapterflow.authoring.stages.research import RESEARCH_TRACKS, make_research_node
from chapterflow.config.schema import SandboxConfig, ToolFoldingConfig
from chapterflow.livingbook.workspace import create_book
from chapterflow.sandbox.manager import SandboxManager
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


@pytest.mark.asyncio
async def test_research_node_synthesizes_four_tracks_and_records_partial_gap(
    tmp_path: Path,
) -> None:
    """Review Focus #1: 3 tracks succeed + misconceptions raises TimeoutError -> ResearchBrief preserves gap."""
    assert RESEARCH_TRACKS == ("primary_docs", "pedagogy", "real_cases", "misconceptions")

    brief_without_gap_mention = ResearchBrief(
        chapter_key="01",
        findings=[
            ResearchFinding(
                track="primary_docs",
                claim="Event loop runs one callback at a time",
                quote="runs one",
                url="https://docs.python.org/3/library/asyncio-eventloop.html",
                applicability="Single thread",
            )
        ],
        analogies=["Single-lane kitchen pass"],
        case_studies=["Async HTTP crawler"],
        misconceptions=[],
        # Deliberately omit misconceptions gap from synthesizer output to verify
        # make_research_node guarantees partial_gaps preservation in evidence_gaps.
        evidence_gaps=[],
    ).model_dump_json()

    seen_tracks: list[str] = []

    def reply_fn(call: dict[str, Any]) -> AIMessage:
        messages = call["messages"]
        sys_text = str(messages[0].content)
        if "Track: misconceptions" in sys_text:
            seen_tracks.append("misconceptions")
            raise TimeoutError("search backend timeout")
        for track in RESEARCH_TRACKS:
            if f"Track: {track}" in sys_text:
                seen_tracks.append(track)
                return AIMessage(
                    content=json.dumps(
                        {
                            "notes": [f"verified note for {track}"],
                            "sources": ["https://docs.python.org/3/"],
                        }
                    )
                )
        if sys_text.startswith("Synthesize"):
            synth_prompt = str(messages[-1].content)
            assert "misconceptions" in synth_prompt
            return AIMessage(content=f"```json\n{brief_without_gap_mention}\n```")
        raise AssertionError(f"Unexpected system prompt: {sys_text[:80]}")

    model = FakeChatModel(replies=[reply_fn] * 6)
    node = make_research_node(
        model,
        search_tool=None,
        fetch_tool=None,
        artifact_root=tmp_path,
    )
    state: dict[str, Any] = {
        "book_id": "b1",
        "chapter_key": "01",
        "frozen_env": "<env turn_started_at='2026-12-18T10:00:00Z'/>",
        "blueprint": _make_blueprint(),
    }
    events: list[tuple[str, dict[str, Any]]] = []
    out = await node(
        state,
        {
            "configurable": {
                "thread_id": "b1:01",
                "on_progress": lambda kind, **kw: events.append((kind, kw)),
            }
        },
    )

    assert set(seen_tracks) == set(RESEARCH_TRACKS)
    assert out["current_stage"] == "architect"
    assert out["pending_repair"] is None
    brief = out["research_brief"]
    assert isinstance(brief, ResearchBrief)
    assert len(brief.findings) == 1
    assert any("misconceptions" in gap for gap in brief.evidence_gaps)
    assert any(
        kind == "stage_started" and kw.get("stage") == "research"
        for kind, kw in events
    )
    assert ArtifactStore(tmp_path, "b1", "01").load_json("research_brief.json", ResearchBrief) == brief


@pytest.mark.asyncio
async def test_research_node_reuses_cached_brief_and_handles_empty_track_timeout(
    tmp_path: Path,
) -> None:
    """Happy path with 4 tracks + cached research_brief.json reuse without LLM calls."""
    full_brief = ResearchBrief(
        chapter_key="01",
        findings=[
            ResearchFinding(
                track="primary_docs",
                claim="asyncio.run creates a new event loop",
                quote="creates a new event loop",
                url="https://docs.python.org/3/library/asyncio-runner.html",
                applicability="Python 3.7+",
            ),
            ResearchFinding(
                track="real_cases",
                claim="Blocking time.sleep stalls all tasks",
                quote="stalls all tasks",
                url="https://example.com/sleep-stall",
                applicability="Single-threaded loop",
            ),
        ],
        analogies=["Restaurant single waiter"],
        case_studies=["Scraper stalled by requests.get"],
        misconceptions=["await spawns a background thread"],
        evidence_gaps=[],
    ).model_dump_json()

    def reply_fn(call: dict[str, Any]) -> AIMessage:
        sys_text = str(call["messages"][0].content)
        if sys_text.startswith("Synthesize"):
            return AIMessage(content=full_brief)
        return AIMessage(content=json.dumps({"notes": ["ok"], "sources": ["https://example.com"]}))

    model = FakeChatModel(replies=[reply_fn] * 6)
    node = make_research_node(model, search_tool=None, fetch_tool=None, artifact_root=tmp_path)
    state: dict[str, Any] = {
        "book_id": "b1",
        "chapter_key": "01",
        "frozen_env": "<env/>",
        "blueprint": _make_blueprint(),
    }

    first = await node(state, {"configurable": {"thread_id": "b1:01"}})
    assert len(model.calls) == 5
    assert first["current_stage"] == "architect"
    assert len(first["research_brief"].findings) == 2

    # Second run without pending_repair targeting "research" must reuse cached file with 0 LLM calls.
    cached_model = FakeChatModel(replies=[RuntimeError("should not be invoked")])
    cached_node = make_research_node(
        cached_model, search_tool=None, fetch_tool=None, artifact_root=tmp_path
    )
    second = await cached_node(
        {**state, "pending_repair": {"section_ids": ["s2"], "feedback": "unrelated author repair"}},
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert len(cached_model.calls) == 0
    assert second["research_brief"] == first["research_brief"]
    assert second["current_stage"] == "architect"
    assert second["pending_repair"] is None


@pytest.mark.asyncio
async def test_research_node_targeted_repair_merges_supplemental_findings(
    tmp_path: Path,
) -> None:
    """Targeted pending_repair for 'research' runs supplemental search and merges with existing brief."""
    store = ArtifactStore(tmp_path, "b1", "01")
    existing = ResearchBrief(
        chapter_key="01",
        findings=[
            ResearchFinding(
                track="primary_docs",
                claim="Existing claim",
                quote="existing quote",
                url="https://docs.python.org/3/",
                applicability="Python 3.12",
            )
        ],
        analogies=["Kitchen pass"],
        case_studies=["HTTP crawler"],
        misconceptions=["await creates threads"],
        evidence_gaps=["Track misconceptions incomplete (TimeoutError)"],
    )
    store.save_json("research_brief.json", existing)

    supplemental_brief = ResearchBrief(
        chapter_key="01",
        findings=[
            ResearchFinding(
                track="misconceptions",
                claim="create_task schedules immediately on next loop tick, not in parallel",
                quote="Schedule the execution of a coroutine object",
                url="https://docs.python.org/3/library/asyncio-task.html",
                applicability="Cooperative multitasking",
            )
        ],
        analogies=["Ticket queue at counter"],
        case_studies=[],
        misconceptions=["create_task runs on another CPU core"],
        evidence_gaps=[],
    ).model_dump_json()

    prompts_seen: list[str] = []

    def reply_fn(call: dict[str, Any]) -> AIMessage:
        sys_text = str(call["messages"][0].content)
        prompts_seen.append(str(call["messages"][-1].content))
        if sys_text.startswith("Synthesize"):
            return AIMessage(content=supplemental_brief)
        return AIMessage(
            content=json.dumps(
                {
                    "notes": ["create_task schedules on ready queue"],
                    "sources": ["https://docs.python.org/3/library/asyncio-task.html"],
                }
            )
        )

    model = FakeChatModel(replies=[reply_fn] * 4)
    node = make_research_node(model, search_tool=None, fetch_tool=None, artifact_root=tmp_path)
    out = await node(
        {
            "book_id": "b1",
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "blueprint": _make_blueprint(),
            "pending_repair": {
                "target_stage": "research",
                "feedback": "Need authoritative proof on create_task scheduling",
                "queries": ["python asyncio create_task scheduling order"],
            },
        },
        {"configurable": {"thread_id": "b1:01"}},
    )

    assert len(model.calls) == 2
    assert any("python asyncio create_task scheduling order" in p for p in prompts_seen)
    merged = out["research_brief"]
    assert len(merged.findings) == 2
    assert {f.track for f in merged.findings} == {"primary_docs", "misconceptions"}
    assert "Kitchen pass" in merged.analogies
    assert "Ticket queue at counter" in merged.analogies
    assert "create_task runs on another CPU core" in merged.misconceptions
    assert out["pending_repair"] is None
    assert store.load_json("research_brief.json", ResearchBrief) == merged


@pytest.mark.asyncio
async def test_research_node_synthesizer_retries_invalid_json_and_wires_web_middleware(
    tmp_path: Path,
) -> None:
    """Verifies web tools + WebResultMiddleware/ToolFoldingMiddleware + synthesizer JSON retry + timeout handling."""
    book_id = "1" * 32
    create_book(tmp_path, book_id=book_id, title="Async", goal="Learn async")
    sandbox = SandboxManager(SandboxConfig(), tmp_path, storage_root=tmp_path)

    @tool
    def web_search(query: str) -> str:
        """Search web."""
        rows = [
            {
                "title": f"Result {i}",
                "source_url": f"https://example.com/{i}",
                "snippet": "S" * 300,
            }
            for i in range(15)
        ]
        return json.dumps(
            {"kind": "web", "query": query, "provider": "deepseek", "results": rows}
        )

    @tool
    def web_fetch(url: str) -> str:
        """Fetch page."""
        return json.dumps({"url": url, "content": "asyncio event loop documentation"})

    valid_brief = ResearchBrief(
        chapter_key="01",
        findings=[],
        analogies=["Waiter"],
        case_studies=[],
        misconceptions=[],
        evidence_gaps=[],
    ).model_dump_json()

    synth_attempts = {"n": 0}
    tool_calls_made: list[str] = []
    primary_docs_tools: list[str] = []

    async def reply_fn(call: dict[str, Any]) -> AIMessage:
        messages = call["messages"]
        sys_text = str(messages[0].content)
        if "Track: pedagogy" in sys_text:
            await asyncio.sleep(0.6)
            return AIMessage(content="too slow")
        if "Track: real_cases" in sys_text:
            # Return empty output -> should be recorded as partial gap without failing node.
            return AIMessage(content="   ")
        if "Track: primary_docs" in sys_text:
            primary_docs_tools[:] = [t.name for t in call.get("tools", [])]
            assert not any("[Folded result:" in str(m.content) for m in messages)
            if not any(isinstance(m, ToolMessage) for m in messages):
                tool_calls_made.append("web_search")
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "web_search",
                            "args": {"query": "asyncio loop"},
                            "id": "ws_1",
                            "type": "tool_call",
                        }
                    ],
                )
            return AIMessage(content=json.dumps({"notes": ["verified"], "sources": []}))
        if "Track: misconceptions" in sys_text:
            return AIMessage(content=json.dumps({"notes": ["myth"], "sources": []}))
        if sys_text.startswith("Synthesize"):
            synth_attempts["n"] += 1
            if synth_attempts["n"] == 1:
                return AIMessage(content="{not valid json")
            return AIMessage(content=valid_brief)
        raise AssertionError(f"Unexpected prompt: {sys_text}")

    model = FakeChatModel(replies=[reply_fn] * 10)
    node = make_research_node(
        model,
        search_tool=web_search,
        fetch_tool=web_fetch,
        artifact_root=tmp_path,
        sandbox=sandbox,
        tool_folding=ToolFoldingConfig(enabled=True, trigger_tokens=500, target_tokens=100),
        track_timeout_seconds=0.3,
    )
    out = await node(
        {
            "book_id": book_id,
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "blueprint": _make_blueprint(book_id=book_id),
        },
        {"configurable": {"thread_id": f"{book_id}:01"}},
    )

    assert tool_calls_made == ["web_search"]
    assert "read_file" in primary_docs_tools
    assert synth_attempts["n"] == 2
    gaps = out["research_brief"].evidence_gaps
    assert any("pedagogy" in g for g in gaps)
    assert any("real_cases" in g for g in gaps)


@pytest.mark.asyncio
async def test_research_node_wires_sandbox_middleware_for_read_file_on_saved_web_preview(
    tmp_path: Path,
) -> None:
    """Fix 4 regression: track & supplemental researchers have SandboxMiddleware so read_file works on saved web previews."""
    book_id = "2" * 32

    class _StubSandboxManager:
        def __init__(self) -> None:
            self.prepared_keys: list[str] = []
            self.is_prepared_calls = 0
            self.files: dict[str, str] = {}
            self.read_bindings: list[Any] = []

        def is_prepared(self, binding: Any) -> bool:
            self.is_prepared_calls += 1
            return isinstance(binding, dict) and binding.get("id") == "sb-research"

        async def prepare(self, session_key: str, binding: Any) -> dict[str, Any]:
            self.prepared_keys.append(session_key)
            return {"id": "sb-research", "session_key": session_key}

        async def filesystem(
            self,
            config: Any,
            action: str,
            *,
            path: str,
            content: str = "",
            **_kwargs: Any,
        ) -> dict[str, Any]:
            binding = (config or {}).get("configurable", {}).get("sandbox")
            if not self.is_prepared(binding):
                raise RuntimeError("Sandbox is not prepared for this tool call")
            if action == "write":
                self.files[path] = content
                return {"path": path}
            if action == "read":
                self.read_bindings.append(binding)
                return {"path": path, "content": self.files[path]}
            raise AssertionError(f"Unexpected action: {action}")

    stub_sandbox = _StubSandboxManager()

    @tool
    def web_fetch(url: str) -> str:
        """Fetch page."""
        body = "FULL_EVENT_LOOP_SPEC_DETAIL " * 300
        return f"Source: {url}\nAction: fetch (chars 0-8000)\n\n{body}"

    valid_brief = ResearchBrief(
        chapter_key="01",
        findings=[
            ResearchFinding(
                track="primary_docs",
                claim="Verified from saved web preview",
                quote="FULL_EVENT_LOOP_SPEC_DETAIL",
                url="https://docs.python.org/3/library/asyncio.html",
                applicability="Python 3.12",
            )
        ],
        analogies=[],
        case_studies=[],
        misconceptions=[],
        evidence_gaps=[],
    ).model_dump_json()

    observed_read_output: list[str] = []

    def reply_fn(call: dict[str, Any]) -> AIMessage:
        messages = call["messages"]
        sys_text = str(messages[0].content)
        if "Track: primary_docs" in sys_text:
            tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
            if not tool_msgs:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "web_fetch",
                            "args": {"url": "https://docs.python.org/3/library/asyncio.html"},
                            "id": "wf_1",
                            "type": "tool_call",
                        }
                    ],
                )
            if len(tool_msgs) == 1:
                preview_text = str(tool_msgs[0].content)
                assert "read_file:" in preview_text
                saved_path = preview_text.split("read_file: ", 1)[1].splitlines()[0].strip()
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "read_file",
                            "args": {"path": saved_path},
                            "id": "rf_1",
                            "type": "tool_call",
                        }
                    ],
                )
            observed_read_output.append(str(tool_msgs[-1].content))
            return AIMessage(content=json.dumps({"notes": ["read full file"], "sources": []}))
        if sys_text.startswith("Synthesize"):
            return AIMessage(content=valid_brief)
        return AIMessage(content=json.dumps({"notes": ["ok"], "sources": []}))

    model = FakeChatModel(replies=[reply_fn] * 12)
    node = make_research_node(
        model,
        search_tool=None,
        fetch_tool=web_fetch,
        artifact_root=tmp_path,
        sandbox=stub_sandbox,  # type: ignore[arg-type]
    )
    out = await node(
        {
            "book_id": book_id,
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "blueprint": _make_blueprint(book_id=book_id),
        },
        {"configurable": {"thread_id": f"{book_id}:01"}},
    )

    assert len(out["research_brief"].findings) == 1
    assert stub_sandbox.is_prepared_calls >= 2
    assert any(k.endswith(":research:primary_docs") for k in stub_sandbox.prepared_keys)
    assert stub_sandbox.read_bindings
    assert stub_sandbox.read_bindings[0]["id"] == "sb-research"
    assert observed_read_output
    assert "FULL_EVENT_LOOP_SPEC_DETAIL" in observed_read_output[0]

    # Also verify targeted repair (SupplementalResearcher) wires SandboxMiddleware for read_file.
    supp_read_output: list[str] = []

    def supp_reply_fn(call: dict[str, Any]) -> AIMessage:
        messages = call["messages"]
        sys_text = str(messages[0].content)
        if "Track: supplemental" in sys_text:
            tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
            if not tool_msgs:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "web_fetch",
                            "args": {"url": "https://docs.python.org/3/library/asyncio-task.html"},
                            "id": "wf_supp",
                            "type": "tool_call",
                        }
                    ],
                )
            if len(tool_msgs) == 1:
                preview_text = str(tool_msgs[0].content)
                saved_path = preview_text.split("read_file: ", 1)[1].splitlines()[0].strip()
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "read_file",
                            "args": {"path": saved_path},
                            "id": "rf_supp",
                            "type": "tool_call",
                        }
                    ],
                )
            supp_read_output.append(str(tool_msgs[-1].content))
            return AIMessage(content=json.dumps({"notes": ["supp full file"], "sources": []}))
        if sys_text.startswith("Synthesize"):
            return AIMessage(content=valid_brief)
        raise AssertionError(f"Unexpected prompt: {sys_text}")

    supp_model = FakeChatModel(replies=[supp_reply_fn] * 6)
    supp_node = make_research_node(
        supp_model,
        search_tool=None,
        fetch_tool=web_fetch,
        artifact_root=tmp_path,
        sandbox=stub_sandbox,  # type: ignore[arg-type]
    )
    await supp_node(
        {
            "book_id": book_id,
            "chapter_key": "01",
            "frozen_env": "<env/>",
            "blueprint": _make_blueprint(book_id=book_id),
            "pending_repair": {"target_stage": "research", "feedback": "Verify task details", "queries": ["task"]},
        },
        {"configurable": {"thread_id": f"{book_id}:01"}},
    )
    assert any(k.endswith(":research:supplemental:0") for k in stub_sandbox.prepared_keys)
    assert supp_read_output
    assert "FULL_EVENT_LOOP_SPEC_DETAIL" in supp_read_output[0]

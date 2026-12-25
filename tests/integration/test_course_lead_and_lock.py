"""Integration tests for Stage 0 CourseLeadAgent, blueprint gates, single-book lock, and dual-mode compilation."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from chapterflow.api.app import create_app
from chapterflow.api.schemas.books import BookTurnRequest, UpdateGoalRequest
from chapterflow.authoring import (
    AuthoringWorkflow,
    CourseLeadAgent,
    detect_structural_blueprint_change,
)
from chapterflow.authoring.models import BlueprintChapter, BookBlueprint
from chapterflow.authoring.workflow import AuthoringOutcome, compile_candidate_package
from chapterflow.config import Config
from chapterflow.livingbook.chapter_contract import validate_chapter
from chapterflow.livingbook.database import LibraryError, LibraryStore
from chapterflow.livingbook.service import BookService
from chapterflow.livingbook.workspace import create_book
from chapterflow.runtime.runner import AgentRuntime
from chapterflow.session.checkpoint import open_checkpointer
from tests.fakes.chat_model import FakeChatModel


def _cfg(root: Path) -> Config:
    return Config(
        storage={"root": str(root)},
        agents={"defaults": {"workspace": str(root / "harness")}},
        providers={"openrouter": {"api_key": ""}, "deepseek": {"api_key": ""}},
        _env_file=None,
    )


def _blueprint(book_id: str) -> BookBlueprint:
    return BookBlueprint(
        book_id=book_id,
        title="Async Python",
        goal="Master asyncio internals",
        chapters=[
            BlueprintChapter(
                chapter_key="01",
                title="Event Loop",
                intent="Understand event loop scheduling",
                status="published",
            ),
            BlueprintChapter(
                chapter_key="02",
                title="Coroutines",
                intent="Understand tasks and awaitables",
                status="pending",
                focus="Focus on task scheduling",
                prerequisites=["01"],
            ),
            BlueprintChapter(
                chapter_key="03",
                title="Backpressure",
                intent="Understand bounded queues",
                status="pending",
            ),
        ],
    )


def test_detect_structural_blueprint_change_unit():
    bid = "a" * 32
    old = _blueprint(bid)

    assert detect_structural_blueprint_change(None, old) is True

    # Tweaking focus, prerequisites, intent, or title is non-structural
    tweaked = old.model_copy(
        update={
            "title": "Async Python Deep Dive",
            "chapters": [
                old.chapters[0],
                old.chapters[1].model_copy(
                    update={"focus": "Extra examples", "prerequisites": ["01"], "intent": "Updated intent"}
                ),
                old.chapters[2],
            ],
        }
    )
    assert detect_structural_blueprint_change(old, tweaked) is False

    # Reordering unwritten chapters is structural
    reordered = old.model_copy(update={"chapters": [old.chapters[0], old.chapters[2], old.chapters[1]]})
    assert detect_structural_blueprint_change(old, reordered) is True

    # Adding an unwritten chapter is structural
    added = old.model_copy(
        update={
            "chapters": [
                *old.chapters,
                BlueprintChapter(chapter_key="04", title="Cancellation", intent="Cancel scopes"),
            ]
        }
    )
    assert detect_structural_blueprint_change(old, added) is True

    # Removing an unwritten chapter is structural
    removed = old.model_copy(update={"chapters": [old.chapters[0], old.chapters[1]]})
    assert detect_structural_blueprint_change(old, removed) is True


@pytest.mark.asyncio
async def test_blueprint_structural_edit_triggers_ask_user_while_focus_tweak_updates_silently(tmp_path: Path):
    from chapterflow.agent.tools.ask_user import UserInputRequired

    bid = "b" * 32
    initial = _blueprint(bid)
    session = f"livingbook:{bid}"

    tweaked_payload = initial.model_copy(
        update={
            "chapters": [
                initial.chapters[0],
                initial.chapters[1].model_copy(
                    update={"focus": "Spend more time on task cancellation", "prerequisites": ["01"]}
                ),
                initial.chapters[2],
            ]
        }
    ).model_dump()

    reordered_payload = initial.model_copy(
        update={
            "chapters": [
                initial.chapters[0],
                initial.chapters[2],
                initial.chapters[1],
            ]
        }
    ).model_dump()

    ask_args = {
        "questions": [
            {
                "id": "confirm_blueprint",
                "header": "确认骨架",
                "question": "确认将第 03 章调整到第 02 章之前吗？",
                "options": [
                    {"label": "确认调整（推荐）", "description": "先讲背压再讲协程细节"},
                    {"label": "保持原顺序", "description": "不修改章节顺序"},
                ],
            }
        ]
    }

    provider = FakeChatModel(
        [
            # Turn 1: non-structural focus/prerequisites tweak -> applies silently
            AIMessage(
                content="",
                tool_calls=[{"name": "update_blueprint", "id": "call_tweak", "args": tweaked_payload}],
            ),
            AIMessage(content="已微调第 02 章的侧重点与前置要求。"),
            # Turn 2: structural reorder -> refused without ask_user, then asks user, then saves after resume
            AIMessage(
                content="",
                tool_calls=[{"name": "update_blueprint", "id": "call_reorder_1", "args": reordered_payload}],
            ),
            AIMessage(
                content="",
                tool_calls=[{"name": "ask_user", "id": "call_ask_1", "args": ask_args}],
            ),
            AIMessage(
                content="",
                tool_calls=[{"name": "update_blueprint", "id": "call_reorder_2", "args": reordered_payload}],
            ),
            AIMessage(content="已按你的确认调整章节顺序。"),
        ]
    )

    async with open_checkpointer(tmp_path / "cp.sqlite") as saver:
        lead = CourseLeadAgent(
            artifact_root=tmp_path,
            chat_model=provider,
            checkpointer=saver,
            user_input=True,
            user_input_prefix="livingbook:",
        )
        lead.save_blueprint(initial)

        # Turn 1: silent update, no ask_user interrupt
        reply1 = await lead.process_direct("第 02 章多讲点取消机制", session_key=session)
        assert "微调" in reply1
        after_tweak = lead.load_blueprint(bid)
        assert after_tweak is not None
        assert after_tweak.chapters[1].focus == "Spend more time on task cancellation"
        assert [c.chapter_key for c in after_tweak.chapters] == ["01", "02", "03"]

        # Turn 2: structural reorder must pause via AskUserMiddleware before saving
        with pytest.raises(UserInputRequired) as exc_info:
            await lead.process_direct("把第 03 章提前到第 02 章前面", session_key=session)
        request_id = exc_info.value.question["request_id"]

        # Blueprint must NOT have been mutated while awaiting confirmation
        while_waiting = lead.load_blueprint(bid)
        assert while_waiting is not None
        assert [c.chapter_key for c in while_waiting.chapters] == ["01", "02", "03"]

        assert lead.user_input is not None
        await lead.user_input.save(session, request_id, {"confirm_blueprint": {"answers": ["确认调整（推荐）"]}})
        reply2 = await lead.resume_direct(session_key=session)
        assert "调整章节顺序" in reply2

        after_confirm = lead.load_blueprint(bid)
        assert after_confirm is not None
        assert [c.chapter_key for c in after_confirm.chapters] == ["01", "03", "02"]


class _BlockingWorkflow:
    """Stub AuthoringWorkflow that pauses until released so single-book locks can be observed."""

    def __init__(self, *, outcome_status: str = "published") -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.calls: list[dict[str, Any]] = []
        self.outcome_status = outcome_status

    async def run_chapter(
        self,
        book_id: str,
        chapter_key: str,
        blueprint: BookBlueprint,
        *,
        on_progress: Any = None,
        feedback_summary: str | None = None,
    ) -> AuthoringOutcome:
        self.calls.append(
            {
                "book_id": book_id,
                "chapter_key": chapter_key,
                "blueprint": blueprint,
                "feedback_summary": feedback_summary,
            }
        )
        self.entered.set()
        await self.release.wait()
        return AuthoringOutcome(
            status=self.outcome_status,  # type: ignore[arg-type]
            book_id=book_id,
            chapter_key=chapter_key,
            warnings=["Needs manual review"] if self.outcome_status == "halted" else [],
            revision_round=2 if self.outcome_status == "halted" else 0,
        )


@pytest.mark.asyncio
async def test_book_service_locks_concurrent_chat_and_goal_edits_during_workflow_run(tmp_path: Path):
    cfg = _cfg(tmp_path)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    manifest = create_book(tmp_path, title="Async Python", goal="Learn asyncio", book_id="c" * 32)
    bid = manifest["book_id"]
    await store.ensure_book(manifest)

    # Save an initial chapter before testing the authoring lock.
    initial_pkg = compile_candidate_package(
        {
            "chapter_key": "01",
            "title": "Event Loop",
            "sections": [
                {"section_id": "s1", "title": "Intro", "blocks": [{"type": "RichText", "content": "Hello loop"}]}
            ],
            "assessment": {
                "questions": [
                    {
                        "id": "q1",
                        "prompt": "What drives callbacks?",
                        "options": [{"id": "a", "label": "Loop"}, {"id": "b", "label": "Thread"}],
                        "correct_option_ids": ["a"],
                    }
                ]
            },
        }
    )
    await store.save_book(
        bid,
        {"book_id": bid, "title": "Async Python", "chapters": [{"source_key": "01", "content": initial_pkg}]},
        expected_revision=0,
    )

    workflow = _BlockingWorkflow()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        lead = CourseLeadAgent(
            artifact_root=tmp_path,
            chat_model=FakeChatModel([AIMessage(content="ok")]),
            checkpointer=saver,
            store=store,
            workflow=workflow,  # type: ignore[arg-type]
            user_input=True,
            user_input_prefix="livingbook:",
        )
        bp = _blueprint(bid)
        lead.save_blueprint(bp)

        runtime = AgentRuntime(lead)
        service = BookService(
            tmp_path,
            store,
            runtime,
            asyncio.Lock(),
            authoring_workflow=workflow,  # type: ignore[arg-type]
            course_lead=lead,
        )

        assert workflow.calls == []

        # Explicit trigger starts AuthoringWorkflow and locks the book
        turn = service.start_authoring(bid)
        await workflow.entered.wait()

        exec_state = await service.execution(bid, can_execute=True)
        assert exec_state["authoring_locked"] is True

        with pytest.raises(LibraryError, match="session_busy"):
            await service.start(bid, BookTurnRequest(message="聊聊"), lambda input_metadata=None: None)

        with pytest.raises(LibraryError, match="session_busy"):
            await service.start(
                bid,
                BookTurnRequest(message="再来一章", required_output="book"),
                lambda input_metadata=None: None,
            )

        view = await service.view(bid)
        with pytest.raises(LibraryError, match="session_busy"):
            await service.update_goal(
                bid,
                UpdateGoalRequest(content="新目标", expected_revision=view["goal_revision"], cancel_active=False),
            )
        with pytest.raises(LibraryError, match="session_busy"):
            await service.update_goal(
                bid,
                UpdateGoalRequest(content="强行改目标", expected_revision=view["goal_revision"], cancel_active=True),
            )

        workflow.release.set()
        outcome = await turn
        assert outcome.status == "published"
        assert workflow.calls[0]["chapter_key"] == "02"

        exec_after = await service.execution(bid, can_execute=True)
        assert exec_after["authoring_locked"] is False

        # Goal update succeeds once lock releases
        updated_goal = await service.update_goal(
            bid,
            UpdateGoalRequest(content="更新后的目标", expected_revision=view["goal_revision"]),
        )
        assert updated_goal["content"] == "更新后的目标"
        await runtime.close()


@pytest.mark.asyncio
async def test_halted_workflow_exposes_halted_review_in_execution(tmp_path: Path):
    cfg = _cfg(tmp_path)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    manifest = create_book(tmp_path, title="Async Python", goal="Learn asyncio", book_id="d" * 32)
    bid = manifest["book_id"]
    await store.ensure_book(manifest)

    workflow = _BlockingWorkflow(outcome_status="halted")
    workflow.release.set()
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        lead = CourseLeadAgent(
            artifact_root=tmp_path,
            chat_model=FakeChatModel([AIMessage(content="ok")]),
            checkpointer=saver,
            store=store,
            workflow=workflow,  # type: ignore[arg-type]
        )
        lead.save_blueprint(_blueprint(bid))
        runtime = AgentRuntime(lead)
        service = BookService(
            tmp_path,
            store,
            runtime,
            asyncio.Lock(),
            authoring_workflow=workflow,  # type: ignore[arg-type]
            course_lead=lead,
        )
        outcome = await service.start_authoring(bid)
        assert outcome.status == "halted"
        exec_state = await service.execution(bid, can_execute=True)
        assert exec_state["authoring_locked"] is False
        assert exec_state["halted_review"]["chapter_key"] == "02"
        assert exec_state["halted_review"]["status"] == "halted"
        bp = lead.load_blueprint(bid)
        assert bp is not None and bp.chapters[1].status == "halted"
        await runtime.close()


@pytest.mark.asyncio
async def test_compile_candidate_package_with_scenario_sandbox_and_simulator_passes_contract_and_store(
    tmp_path: Path,
):
    candidate = {
        "chapter_key": "01",
        "title": "Backpressure & Queues",
        "warnings": ["Telemetry fields filtered in host bridge"],
        "sections": [
            {
                "section_id": "s1",
                "title": "Queue Saturation",
                "lead_question": "What breaks when producers outpace consumers?",
                "mental_model": "Bounded queues convert memory blowup into explicit backpressure.",
                "blocks": [
                    {"type": "RichText", "content": "Unbounded buffers hide overload until OOM."},
                    {
                        "type": "InteractiveScenario",
                        "component_id": "scn_triage",
                        "title": "Triage Queue Spike",
                        "verification_passed": True,
                        "telemetry_schema": {"fields": ["step_id", "option_id", "completed"]},
                        "scenario_dsl": {
                            "steps": [
                                {
                                    "id": "step_1",
                                    "prompt": "Consumer latency doubles. First move?",
                                    "options": [
                                        {
                                            "id": "cap",
                                            "label": "Cap queue size",
                                            "feedback": "Applies backpressure upstream.",
                                            "next_state": "bounded",
                                        },
                                        {
                                            "id": "grow",
                                            "label": "Increase buffer to 10M",
                                            "feedback": "Delays OOM and worsens tail latency.",
                                            "next_state": "bloated",
                                        },
                                    ],
                                }
                            ],
                            "summary": "Bounding capacity exposes overload early.",
                        },
                    },
                    {
                        "type": "InteractiveSimulator",
                        "component_id": "sim_queue",
                        "title": "Queue Depth Simulator",
                        "verification_passed": True,
                        "html": "<button id='tick'>Step</button><script>window.parent.postMessage({type:'chapterflow:telemetry',interaction_id:'sim_queue',payload:{depth:3}},'*')</script>",
                        "telemetry_schema": {"fields": ["depth", "dropped"]},
                    },
                ],
            }
        ],
        "assessment": {
            "questions": [
                {
                    "id": "q1",
                    "prompt": "Why bound a queue?",
                    "options": [
                        {"id": "a", "label": "Surface backpressure early"},
                        {"id": "b", "label": "Eliminate CPU cost"},
                    ],
                    "correct_option_ids": ["a"],
                    "explanation": "Bounded queues propagate pressure instead of exhausting RAM.",
                }
            ]
        },
    }

    pkg = compile_candidate_package(candidate)
    package_with_ids = {**pkg, "chapter_id": "ch_01", "version": 1}
    assert validate_chapter(package_with_ids) == []

    elements = pkg["render_spec"]["elements"]
    scenario_el = next(el for el in elements.values() if el["type"] == "ScenarioSandbox")
    assert scenario_el["props"]["interaction_id"] == "scn_triage"
    assert scenario_el["props"]["steps"][0]["id"] == "step_1"
    assert scenario_el["props"]["telemetry_fields"] == ["step_id", "option_id", "completed"]

    sim_el = next(el for el in elements.values() if el["type"] == "InteractiveDemo")
    assert sim_el["props"]["interaction_id"] == "sim_queue"
    assert sim_el["props"]["telemetry_fields"] == ["depth", "dropped"]
    assert pkg["warnings"] == ["Telemetry fields filtered in host bridge"]

    store = LibraryStore(tmp_path / "lib.sqlite")
    await store.setup()
    bid = "e" * 32
    await store.ensure_book({"book_id": bid, "title": "Queues"})
    cat = await store.save_book(
        bid,
        {"book_id": bid, "title": "Queues", "chapters": [{"source_key": "01", "content": pkg}]},
        expected_revision=0,
    )
    ch = cat["chapters"][0]
    ack = await store.append_learning_events(
        bid,
        {
            "input_id": str(uuid.uuid4()),
            "events": [
                {
                    "event_id": str(uuid.uuid4()),
                    "occurred_at": "2026-12-18T00:00:00Z",
                    "type": "answer_submitted",
                    "chapter_id": ch["chapter_id"],
                    "chapter_version": ch["version"],
                    "interaction_id": "scn_triage",
                    "attempt": 1,
                    "payload": {"kind": "scenario", "step_id": "step_1", "option_id": "cap", "completed": True},
                },
                {
                    "event_id": str(uuid.uuid4()),
                    "occurred_at": "2026-12-18T00:00:01Z",
                    "type": "answer_submitted",
                    "chapter_id": ch["chapter_id"],
                    "chapter_version": ch["version"],
                    "interaction_id": "sim_queue",
                    "attempt": 1,
                    "payload": {"depth": 3},
                },
            ],
        },
    )
    assert ack["inserted_count"] == 2


@pytest.mark.asyncio
async def test_create_app_wires_course_lead_and_authoring_workflow(tmp_path: Path):
    cfg = _cfg(tmp_path)
    app = create_app(config=cfg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            assert isinstance(app.state.books.course_lead, CourseLeadAgent)
            assert isinstance(app.state.books.authoring_workflow, AuthoringWorkflow)
            created = await client.post("/books", json={"title": "Test", "goal": "Goal"})
            assert created.status_code == 201
            bid = created.json()["book_id"]
            exec_res = await client.get(f"/books/{bid}/execution")
            assert exec_res.status_code == 200
            assert exec_res.json()["authoring_locked"] is False


@pytest.mark.asyncio
async def test_terminal_node_clears_next_after_required_book_and_cancel_allowing_followup_chat(
    tmp_path: Path,
):
    cfg = _cfg(tmp_path)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    manifest = create_book(tmp_path, title="Async Python", goal="Learn asyncio", book_id="f" * 32)
    bid = manifest["book_id"]
    session = f"livingbook:{bid}"
    await store.ensure_book(manifest)

    ask_args = {
        "questions": [
            {
                "id": "depth",
                "header": "深度",
                "question": "希望侧重什么方向？",
                "options": [
                    {"label": "实战（推荐）", "description": "聚焦真实案例"},
                    {"label": "原理", "description": "聚焦内部机制"},
                ],
            }
        ]
    }
    provider = FakeChatModel(
        [
            AIMessage(content="", tool_calls=[{"name": "ask_user", "id": "ask_cancel", "args": ask_args}]),
            AIMessage(content="好的，我们继续聊聊第 03 章的准备。"),
            AIMessage(content="收到，已记录你的反馈。"),
        ]
    )
    workflow = _BlockingWorkflow()
    workflow.release.set()

    async with open_checkpointer(cfg.checkpoint_path) as saver:
        lead = CourseLeadAgent(
            artifact_root=tmp_path,
            chat_model=provider,
            checkpointer=saver,
            store=store,
            workflow=workflow,  # type: ignore[arg-type]
            user_input=True,
            user_input_prefix="livingbook:",
        )
        lead.save_blueprint(_blueprint(bid))
        runtime = AgentRuntime(lead)
        service = BookService(
            tmp_path,
            store,
            runtime,
            asyncio.Lock(),
            authoring_workflow=workflow,  # type: ignore[arg-type]
            course_lead=lead,
        )

        # 1. Start a chat turn that pauses via ask_user, then cancel the question
        turn_ask = service.start(
            bid,
            BookTurnRequest(message="先规划一下"),
            lambda input_metadata=None: runtime.start("先规划一下", session, input_metadata=input_metadata),
        )
        await (await turn_ask).wait()
        exec_waiting = await service.execution(bid, can_execute=True)
        assert exec_waiting["pending"] is True
        rid = exec_waiting["pending_question"]["request_id"]

        await service.cancel_question(bid, rid)
        snap_after_cancel = await lead.inspect_state(session)
        assert snap_after_cancel.next == ()
        assert (await service.execution(bid, can_execute=True))["pending"] is False

        # 2. Follow-up required_output="book" turn must leave snapshot.next == () and pending == False
        turn_book = await service.start(
            bid,
            BookTurnRequest(message="生成第 02 章", required_output="book"),
            lambda input_metadata=None: runtime.start(
                "生成第 02 章",
                session,
                required_output="book",
                input_metadata=input_metadata,
            ),
        )
        await turn_book.wait()
        assert turn_book.status == "completed"
        snap_after_book = await lead.inspect_state(session)
        assert snap_after_book.next == ()
        assert (await service.execution(bid, can_execute=True))["pending"] is False

        # 3. Subsequent chat turn via BookService.start + context_attachment succeeds without pending_execution
        turn_chat = await service.start(
            bid,
            BookTurnRequest(message="接下来我们聊什么？"),
            lambda input_metadata=None: runtime.start(
                "接下来我们聊什么？",
                session,
                input_metadata=input_metadata,
            ),
        )
        await turn_chat.wait()
        assert turn_chat.status == "completed"
        assert "继续聊聊" in (turn_chat.result or "")

        # Legacy learning attachments are not projected into new model input.
        reply = await lead.process_direct(
            "看看上次反馈",
            session_key=session,
            input_metadata={"context_attachment": "<learning_feedback>missed q1</learning_feedback>"},
        )
        assert "收到" in reply
        last_call_messages = provider.calls[-1]["messages"]
        assert not any(
            "<learning_feedback>missed q1</learning_feedback>" in str(m.content)
            for m in last_call_messages
        )
        # Checkpoint HumanMessage content remains clean (non-persistent attachment)
        persisted_msgs = (await lead.inspect_state(session)).values["messages"]
        assert persisted_msgs[-2].content == "看看上次反馈"
        await runtime.close()


@pytest.mark.asyncio
async def test_start_next_chapter_resumes_cancelled_workflow_checkpoint_and_publishes(
    tmp_path: Path,
):
    from tests.integration.test_authoring_workflow import (
        _actor_from_call,
        _make_assessment,
        _make_chapter_script,
        _make_interactive_artifact,
        _make_research_brief,
        _make_section_draft,
        _StubRenderWorker,
    )

    cfg = _cfg(tmp_path)
    store = LibraryStore(cfg.library_path)
    await store.setup()
    bid = "9" * 32
    manifest = create_book(tmp_path, title="Async Python", goal="Learn asyncio", book_id=bid)
    await store.ensure_book(manifest)

    bp = BookBlueprint(
        book_id=bid,
        title="Async Python",
        goal="Master asyncio internals",
        chapters=[
            BlueprintChapter(
                chapter_key="01",
                title="Event Loop Mechanics",
                intent="Explain cooperative yielding",
                status="pending",
            )
        ],
    )

    s2_started = asyncio.Event()
    cancel_once = {"armed": True}
    call_counts: dict[str, int] = {}

    async def dispatch(call: dict[str, Any]) -> AIMessage:
        actor = _actor_from_call(call)
        call_counts[actor] = call_counts.get(actor, 0) + 1
        if actor.startswith("Researcher:"):
            return AIMessage(content='{"notes":"verified"}')
        if actor == "ResearchSynthesizer":
            return AIMessage(content=_make_research_brief("01").model_dump_json())
        if actor == "PedagogicalArchitect":
            return AIMessage(content=_make_chapter_script("01").model_dump_json())
        if actor == "LeadAuthor:s1":
            return AIMessage(content=_make_section_draft("s1").model_dump_json())
        if actor == "LeadAuthor:s2":
            if cancel_once["armed"]:
                cancel_once["armed"] = False
                s2_started.set()
                await asyncio.sleep(10)
            return AIMessage(content=_make_section_draft("s2").model_dump_json())
        if actor == "LeadAuthor:s3":
            return AIMessage(content=_make_section_draft("s3").model_dump_json())
        if actor == "LeadAuthor:assessment":
            import json

            return AIMessage(content=json.dumps(_make_assessment()))
        if actor == "InteractiveSpecialist:sim1":
            return AIMessage(content=_make_interactive_artifact("sim1").model_dump_json())
        if actor == "InteractiveSpecialist:sc1":
            return AIMessage(content=_make_interactive_artifact("sc1").model_dump_json())
        if actor == "ContentEditor":
            return AIMessage(content='{"findings":[],"transfer_passed":true}')
        if actor == "VisualLayoutCritic":
            return AIMessage(content='{"findings":[]}')
        raise AssertionError(f"Unexpected actor: {actor}")

    png_path = tmp_path / "dummy.png"
    png_path.write_bytes(b"png")
    render_worker = _StubRenderWorker(png_path)
    model = FakeChatModel(replies=[dispatch])

    async with open_checkpointer(cfg.checkpoint_path) as saver:
        wf1 = AuthoringWorkflow(
            artifact_root=tmp_path,
            chat_model=model,
            checkpointer=saver,
            store=store,
            render_worker=render_worker,
        )
        lead1 = CourseLeadAgent(
            artifact_root=tmp_path,
            chat_model=FakeChatModel([AIMessage(content="ok")]),
            checkpointer=saver,
            store=store,
            workflow=wf1,
        )
        lead1.save_blueprint(bp)

        task = asyncio.create_task(lead1.start_next_chapter(bid))
        await asyncio.wait_for(s2_started.wait(), timeout=5.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await wf1.has_unfinished_checkpoint(bid, "01") is True

    # Resume through CourseLeadAgent.start_next_chapter over the same AsyncSqliteSaver
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        wf2 = AuthoringWorkflow(
            artifact_root=tmp_path,
            chat_model=model,
            checkpointer=saver,
            store=store,
            render_worker=render_worker,
        )
        lead2 = CourseLeadAgent(
            artifact_root=tmp_path,
            chat_model=FakeChatModel([AIMessage(content="ok")]),
            checkpointer=saver,
            store=store,
            workflow=wf2,
        )
        outcome = await lead2.start_next_chapter(bid)
        assert outcome.status == "published"
        assert await wf2.has_unfinished_checkpoint(bid, "01") is False
        assert call_counts["PedagogicalArchitect"] == 1
        assert call_counts["LeadAuthor:s1"] == 1
        reloaded_bp = lead2.load_blueprint(bid)
        assert reloaded_bp is not None and reloaded_bp.chapters[0].status == "published"


def test_blueprint_chapter_rejects_uppercase_and_reserved_device_keys() -> None:
    with pytest.raises(ValidationError):
        BlueprintChapter(chapter_key="Ch01", title="Event Loop", intent="Explain loop")
    with pytest.raises(ValidationError):
        BlueprintChapter(chapter_key="con", title="Reserved", intent="Should fail")
    valid = BlueprintChapter(chapter_key="ch_01-intro", title="Intro", intent="Valid key")
    assert valid.chapter_key == "ch_01-intro"


@pytest.mark.asyncio
async def test_course_lead_process_direct_injects_book_id_and_goal_into_turn_environment(
    tmp_path: Path,
) -> None:
    cfg = _cfg(tmp_path)
    bid = "a" * 32
    create_book(
        tmp_path,
        title="Distributed Systems",
        goal="Master Raft consensus and replication logs.",
        book_id=bid,
    )
    model = FakeChatModel([AIMessage(content="好的，我们从 Raft 开始规划。")])
    async with open_checkpointer(cfg.checkpoint_path) as saver:
        lead = CourseLeadAgent(
            artifact_root=tmp_path,
            chat_model=model,
            checkpointer=saver,
            user_input=True,
            user_input_prefix="livingbook:",
        )
        session = f"livingbook:{bid}"
        reply = await lead.process_direct("帮我规划第 1 章", session_key=session)
        assert "Raft" in reply

        snap = await lead.inspect_state(session)
        human_msg = snap.values["messages"][0]
        turn_env = human_msg.additional_kwargs["turn_environment"]
        assert f"<book_id>{bid}</book_id>" in turn_env
        assert "<book_title>Distributed Systems</book_title>" in turn_env
        assert "<book_goal>Master Raft consensus and replication logs.</book_goal>" in turn_env

        seen_contents = "\n".join(str(m.content) for m in model.calls[0]["messages"])
        assert f"<book_id>{bid}</book_id>" in seen_contents
        assert "<book_goal>Master Raft consensus and replication logs.</book_goal>" in seen_contents

"""Stage 0 CourseLeadAgent: blueprint co-creation, structural confirmation and chapter generation."""

from __future__ import annotations

import contextvars
import copy
import os
import re
import tempfile
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from xml.sax.saxutils import escape

import yaml
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRequest,
    ModelResponse,
    ToolErrorMiddleware,
)
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import ensure_config
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from chapterflow.agent.middleware import (
    AskUserMiddleware,
    InvalidToolCallMiddleware,
    ProgressMiddleware,
)
from chapterflow.agent.state import MODEL_ENTRY_NODE, ChapterFlowAgentState, RunContext
from chapterflow.agent.tools.ask_user import AskUserTool, UserInputError, UserInputRequired
from chapterflow.agent.tools.inspect_image import current_turn
from chapterflow.agent.tools.todos import latest_plan
from chapterflow.agent.user_input import UserInput, receipt_meta
from chapterflow.authoring.artifacts import (
    _is_linked,
    _validate_segment,
)
from chapterflow.authoring.models import BlueprintChapter, BookBlueprint
from chapterflow.authoring.stage_agent import _UnconfiguredStageModel
from chapterflow.authoring.workflow import AuthoringOutcome, AuthoringWorkflow
from chapterflow.errors import UserFacingError, UserFacingValueError
from chapterflow.livingbook.database import LibraryStore
from chapterflow.livingbook.workspace import BookWorkspace
from chapterflow.runtime.events import ProgressCallback
from chapterflow.session.lock import SessionGuard
from chapterflow.tracing import build_run_config

NO_RESPONSE = "I've completed processing but have no response to give."
_ROADMAP_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}\Z")
_BLUEPRINT_CONFIRMED_VAR: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "chapterflow_blueprint_structural_confirmed",
    default=False,
)

_COURSE_LEAD_SYSTEM_PROMPT = (
    "You are the Stage 0 Course Lead for ChapterFlow.\n"
    "Plan a coherent technical tutorial from the user's topic, intended audience and scope. "
    "Give each chapter a concrete result and reuse prior terminology, code and examples.\n"
    "Rules:\n"
    "1. NEVER write chapter prose or frontend interactive code directly.\n"
    "2. Use read_blueprint to inspect the current BookBlueprint before proposing edits.\n"
    "3. Non-structural refinements (tweaking an unwritten chapter's focus, prerequisites, "
    "intent, or title) may be applied silently with update_blueprint.\n"
    "4. Whenever adding, removing, or reordering unwritten chapters (status != 'published'), "
    "you MUST call ask_user to obtain explicit user confirmation before saving via update_blueprint.\n"
    "5. Never trigger or promise automatic chapter authoring without an explicit user trigger."
)


def _tool_error_message(error: Exception, request: ToolCallRequest) -> str:
    return f"Error executing {request.tool_call['name']}: {error}"


def detect_structural_blueprint_change(
    old: BookBlueprint | None,
    new: BookBlueprint,
) -> bool:
    """Return True when unwritten chapters are added, removed, or reordered."""
    old_unwritten = (
        [ch.chapter_key for ch in old.chapters if ch.status != "published"]
        if old is not None
        else []
    )
    new_unwritten = [ch.chapter_key for ch in new.chapters if ch.status != "published"]
    return old_unwritten != new_unwritten


def _blueprint_path(artifact_root: Path, book_id: str) -> Path:
    safe_book_id = _validate_segment(book_id, label="book_id")
    root = artifact_root.resolve()
    books_dir = (root / "books").resolve()
    book_dir = (books_dir / safe_book_id).resolve()
    if not book_dir.is_relative_to(books_dir) or book_dir == books_dir:
        raise ValueError("Blueprint path escapes books root")
    if books_dir.exists() and _is_linked(books_dir):
        raise ValueError("Linked books directory not allowed")
    if book_dir.exists() and _is_linked(book_dir):
        raise ValueError("Linked book directory not allowed")
    target = (book_dir / "blueprint.json").resolve()
    if target.exists() and _is_linked(target):
        raise ValueError("Linked blueprint file not allowed")
    return target


def load_book_blueprint(artifact_root: Path, book_id: str) -> BookBlueprint | None:
    """Load BookBlueprint from `.chapterflow/books/<book_id>/blueprint.json` if present."""
    target = _blueprint_path(artifact_root, book_id)
    if not target.is_file():
        return None
    return BookBlueprint.model_validate_json(target.read_text(encoding="utf-8"))


def save_book_blueprint(artifact_root: Path, blueprint: BookBlueprint) -> Path:
    """Atomically save BookBlueprint and sync `roadmap.md` when a valid workspace exists."""
    target = _blueprint_path(artifact_root, blueprint.book_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = blueprint.model_dump_json(indent=2)
    fd, temp_name = tempfile.mkstemp(prefix=".save-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    finally:
        Path(temp_name).unlink(missing_ok=True)

    _sync_roadmap_if_workspace(artifact_root, blueprint)
    return target


def _sync_roadmap_if_workspace(artifact_root: Path, blueprint: BookBlueprint) -> None:
    if not re.fullmatch(r"[a-f0-9]{32}", blueprint.book_id):
        return
    try:
        ws = BookWorkspace(artifact_root, blueprint.book_id)
        ws._manifest()
    except (OSError, ValueError, UnicodeError, TypeError, AttributeError):
        return

    existing_notes: dict[str, list[str]] = {}
    roadmap_rev: str | None = None
    try:
        doc = ws.read("roadmap.md")
        roadmap_rev = doc["revision"]
        for node in ws.parse_roadmap(doc["content"]):
            existing_notes[str(node["id"])] = list(node.get("notes", []))
    except (OSError, ValueError, UnicodeError):
        roadmap_rev = None

    nodes: list[dict[str, Any]] = []
    for ch in blueprint.chapters:
        node_id = ch.chapter_key if _ROADMAP_ID_RE.fullmatch(ch.chapter_key) else f"ch_{ch.chapter_key}"
        if not _ROADMAP_ID_RE.fullmatch(node_id):
            return
        nodes.append(
            {
                "id": node_id,
                "title": ch.title,
                "intent": ch.intent,
                "notes": existing_notes.get(node_id, []),
            }
        )

    front_matter = yaml.safe_dump({"nodes": nodes}, allow_unicode=True, sort_keys=False).strip()
    lines = [
        "---",
        front_matter,
        "---",
        "",
        f"# {blueprint.title}",
        "",
        blueprint.goal,
        "",
    ]
    try:
        ws.write("roadmap.md", "\n".join(lines), expected_revision=roadmap_rev)
    except (OSError, ValueError, UnicodeError):
        return


class _ReadBlueprintInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: str = Field(min_length=1, description="Book identifier.")


class ReadBlueprintTool(BaseTool):
    """Read the persisted BookBlueprint JSON for a book."""

    name: str = "read_blueprint"
    description: str = "Read the current BookBlueprint JSON for the given book_id."
    args_schema: ArgsSchema | None = _ReadBlueprintInput
    artifact_root: Path

    def _run(self, book_id: str) -> str:
        bp = load_book_blueprint(self.artifact_root, book_id)
        if bp is None:
            return f"No blueprint exists yet for book_id={book_id}."
        return bp.model_dump_json(indent=2)

    async def _arun(self, book_id: str) -> str:
        return self._run(book_id)


class _UpdateBlueprintInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    chapters: list[BlueprintChapter]


class UpdateBlueprintTool(BaseTool):
    """Update BookBlueprint with a deterministic structural confirmation gate."""

    name: str = "update_blueprint"
    description: str = (
        "Persist updates to BookBlueprint. Non-structural edits (focus, prerequisites, intent, "
        "or title) apply immediately. Adding, removing, or reordering unwritten "
        "chapters requires prior ask_user confirmation in the current turn."
    )
    args_schema: ArgsSchema | None = _UpdateBlueprintInput
    artifact_root: Path

    def _run(
        self,
        book_id: str,
        title: str,
        goal: str,
        chapters: list[BlueprintChapter] | list[dict[str, Any]],
        *,
        config: RunnableConfig | None = None,
    ) -> str:
        try:
            coerced_chapters = [
                ch if isinstance(ch, BlueprintChapter) else BlueprintChapter.model_validate(ch)
                for ch in chapters
            ]
            new_bp = BookBlueprint(
                book_id=book_id,
                title=title,
                goal=goal,
                chapters=coerced_chapters,
            )
        except ValidationError as exc:
            return f"Error: invalid BookBlueprint payload: {exc}"

        keys = [ch.chapter_key for ch in new_bp.chapters]
        if len(set(keys)) != len(keys):
            return "Error: duplicate chapter_key values are not allowed in BookBlueprint."

        old_bp = load_book_blueprint(self.artifact_root, book_id)
        if old_bp is not None:
            new_by_key = {ch.chapter_key: ch for ch in new_bp.chapters}
            for old_ch in old_bp.chapters:
                if old_ch.status == "published":
                    updated_ch = new_by_key.get(old_ch.chapter_key)
                    if updated_ch is None or updated_ch.status != "published":
                        return (
                            f"Error: published chapter {old_ch.chapter_key!r} cannot be removed "
                            "or downgraded from 'published'."
                        )

        is_structural = detect_structural_blueprint_change(old_bp, new_bp)
        active_config = config if config is not None else ensure_config()
        configurable = active_config.get("configurable", {}) if isinstance(active_config, dict) else {}
        confirmed = _BLUEPRINT_CONFIRMED_VAR.get() or (
            bool(configurable.get("blueprint_structural_confirmed"))
            if isinstance(configurable, dict)
            else False
        )
        if is_structural and not confirmed:
            return (
                "Error: Structural blueprint changes (adding, removing, or reordering unwritten "
                "chapters) require explicit user confirmation. Call ask_user to confirm with "
                "the user before calling update_blueprint."
            )

        save_book_blueprint(self.artifact_root, new_bp)
        kind = "structural" if is_structural else "non-structural"
        return f"BookBlueprint saved ({kind} update; {len(new_bp.chapters)} chapters)."

    async def _arun(
        self,
        book_id: str,
        title: str,
        goal: str,
        chapters: list[BlueprintChapter] | list[dict[str, Any]],
        *,
        config: RunnableConfig | None = None,
    ) -> str:
        return self._run(
            book_id=book_id,
            title=title,
            goal=goal,
            chapters=chapters,
            config=config,
        )


def _has_unconsumed_ask_user_confirmation(messages: list[BaseMessage]) -> bool:
    for msg in reversed(current_turn(messages)):
        if not isinstance(msg, ToolMessage):
            continue
        if msg.additional_kwargs.get("blueprint_structural_update"):
            return False
        if msg.name == "ask_user" and receipt_meta(msg).get("status") == "answered":
            return True
    return False


class _CourseLeadMiddleware(AgentMiddleware[ChapterFlowAgentState, RunContext]):
    """Inject frozen turn_environment without rewriting checkpoint and gate structural edits."""

    async def awrap_model_call(
        self,
        request: ModelRequest[RunContext],
        handler: Callable[[ModelRequest[RunContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage:
        history = list(request.messages)
        for index in range(len(history) - 1, -1, -1):
            message = history[index]
            if not isinstance(message, HumanMessage) or message.additional_kwargs.get("chapterflow_internal"):
                continue
            req_meta = message.additional_kwargs.get("chapterflow_request", {})
            attachment = req_meta.get("continuation_context") if isinstance(req_meta, dict) else None
            if isinstance(attachment, str) and attachment and isinstance(message.content, str):
                history[index] = message.model_copy(
                    update={"content": f"{message.content}\n\n{attachment}"}
                )
            env = message.additional_kwargs.get("turn_environment")
            if isinstance(env, str) and env:
                history.insert(index, HumanMessage(content=env))
            break
        return await handler(request.override(messages=cast(Any, history)))

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Any]],
    ) -> ToolMessage | Any:
        if request.tool_call["name"] != "update_blueprint":
            return await handler(request)

        messages = list(request.state.get("messages", []))
        confirmed = _has_unconsumed_ask_user_confirmation(messages)
        cfg = getattr(request.runtime, "config", None) if request.runtime else None
        if isinstance(cfg, dict):
            configurable = cfg.setdefault("configurable", {})
            configurable["blueprint_structural_confirmed"] = confirmed

        token = _BLUEPRINT_CONFIRMED_VAR.set(confirmed)
        try:
            result = await handler(request)
        finally:
            _BLUEPRINT_CONFIRMED_VAR.reset(token)
        if (
            confirmed
            and isinstance(result, ToolMessage)
            and isinstance(result.content, str)
            and "structural update" in result.content
            and not result.content.startswith("Error")
        ):
            return result.model_copy(
                update={
                    "additional_kwargs": {
                        **result.additional_kwargs,
                        "blueprint_structural_update": True,
                    }
                }
            )
        return result


class CourseLeadAgent:
    """Stage 0 course lead orchestrating blueprint co-creation and explicit chapter authoring."""

    def __init__(
        self,
        *,
        artifact_root: Path,
        chat_model: BaseChatModel | None,
        checkpointer: BaseCheckpointSaver | None,
        store: LibraryStore | None = None,
        workflow: AuthoringWorkflow | None = None,
        model_name: str | None = None,
        max_iterations: int = 20,
        user_input: bool = True,
        user_input_prefix: str | None = "livingbook:",
    ) -> None:
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")

        self.artifact_root = Path(artifact_root)
        self.chat_model = chat_model
        self.checkpointer = checkpointer
        self.store = store
        self.workflow = workflow
        self.model = model_name or getattr(chat_model, "model_name", None)
        self.max_iterations = max_iterations
        self.session_guard = SessionGuard()
        self.user_input = (
            UserInput(self, session_prefix=user_input_prefix)
            if (user_input and checkpointer is not None)
            else None
        )
        self.active_books: set[str] = set()
        self.last_outcomes: dict[str, AuthoringOutcome] = {}

        tools: list[BaseTool] = [
            ReadBlueprintTool(artifact_root=self.artifact_root),
            UpdateBlueprintTool(artifact_root=self.artifact_root),
        ]
        if self.user_input is not None:
            tools.append(AskUserTool())

        self._ask_user_mw = AskUserMiddleware(self.user_input)
        middleware: list[AgentMiddleware[Any, Any]] = [
            self._ask_user_mw,
            InvalidToolCallMiddleware(),
            ProgressMiddleware(),
            ModelCallLimitMiddleware(run_limit=self.max_iterations, exit_behavior="end"),
            _CourseLeadMiddleware(),
            ToolErrorMiddleware(on_error=_tool_error_message),
        ]
        self.graph = create_agent(
            model=chat_model if chat_model is not None else _UnconfiguredStageModel(),
            tools=tools,
            system_prompt=_COURSE_LEAD_SYSTEM_PROMPT,
            middleware=cast(Any, middleware),
            state_schema=ChapterFlowAgentState,
            context_schema=RunContext,
            checkpointer=self.checkpointer,
        )
        self._model_entry_node = MODEL_ENTRY_NODE
        terminal_sources = [
            edge.source
            for edge in self.graph.get_graph().edges
            if edge.target == "__end__" and not edge.source.endswith(".before_model")
        ]
        self._terminal_node = (
            terminal_sources[-1] if terminal_sources else "AskUserMiddleware.after_model"
        )

    def _run_config(self, session_key: str) -> RunnableConfig:
        if not session_key or len(session_key) > 255:
            raise ValueError("session_key must contain 1 to 255 characters")
        config = build_run_config(session_key, user_id="user", tags=["stage:course_lead"])
        config["configurable"] = {"thread_id": session_key}
        config["run_name"] = "course_lead"
        config["recursion_limit"] = max(25, self.max_iterations * 10 + 10)
        return config

    @staticmethod
    def _build_environment_context(
        *,
        required_output: str | None = None,
        book_id: str | None = None,
        book_title: str | None = None,
        book_goal: str | None = None,
    ) -> str:
        now = datetime.now().astimezone()
        extra_parts: list[str] = []
        if required_output:
            extra_parts.append(f"  <required_output>{escape(required_output)}</required_output>\n")
        if book_id:
            extra_parts.append(f"  <book_id>{escape(book_id)}</book_id>\n")
        if book_title:
            extra_parts.append(f"  <book_title>{escape(book_title)}</book_title>\n")
        if book_goal:
            extra_parts.append(f"  <book_goal>{escape(book_goal)}</book_goal>\n")
        return (
            "<environment_context>\n"
            f"  <turn_started_at>{now.strftime('%Y-%m-%d %H:%M (%A)')}</turn_started_at>\n"
            f"  <timezone>{now.strftime('%z')}</timezone>\n"
            f"{''.join(extra_parts)}"
            "</environment_context>"
        )

    def load_blueprint(self, book_id: str) -> BookBlueprint | None:
        return load_book_blueprint(self.artifact_root, book_id)

    def save_blueprint(self, blueprint: BookBlueprint) -> Path:
        return save_book_blueprint(self.artifact_root, blueprint)

    def _ensure_blueprint_for_book(self, book_id: str) -> BookBlueprint:
        existing = self.load_blueprint(book_id)
        if existing is not None:
            return existing

        title = f"Book {book_id[:8]}"
        goal = "Master the core concepts step by step."
        chapters: list[BlueprintChapter] = []
        try:
            ws = BookWorkspace(self.artifact_root, book_id)
            manifest = ws._manifest()
            title = str(manifest.get("title") or title)
            goal_doc = ws.read("goal.md")
            if goal_doc["content"].strip():
                goal = goal_doc["content"].strip()
            roadmap_doc = ws.read("roadmap.md")
            for idx, node in enumerate(ws.parse_roadmap(roadmap_doc["content"]), start=1):
                chapters.append(
                    BlueprintChapter(
                        chapter_key=str(node.get("id") or f"{idx:02d}"),
                        title=str(node.get("title") or f"Chapter {idx}"),
                        intent=str(node.get("intent") or goal),
                        status="pending",
                    )
                )
        except (OSError, ValueError, UnicodeError, TypeError, AttributeError):
            pass

        if not chapters:
            chapters = [
                BlueprintChapter(
                    chapter_key="01",
                    title=title,
                    intent=goal,
                    status="pending",
                )
            ]

        bp = BookBlueprint(
            book_id=book_id,
            title=title,
            goal=goal,
            chapters=chapters,
        )
        self.save_blueprint(bp)
        return bp

    async def start_next_chapter(
        self,
        book_id: str,
        *,
        chapter_key: str | None = None,
        on_progress: ProgressCallback | None = None,
        feedback_summary: str | None = None,
    ) -> AuthoringOutcome:
        """Explicitly trigger AuthoringWorkflow for the next (or specified) unwritten chapter."""
        if self.workflow is None:
            raise UserFacingError("AuthoringWorkflow is not configured")
        if book_id in self.active_books:
            raise UserFacingError("Authoring is already active for this book")

        blueprint = self._ensure_blueprint_for_book(book_id)
        target_idx: int | None = None
        for idx, ch in enumerate(blueprint.chapters):
            if chapter_key is not None:
                if ch.chapter_key == chapter_key:
                    target_idx = idx
                    break
            elif ch.status in {"pending", "in_progress", "halted"}:
                target_idx = idx
                break

        if target_idx is None:
            raise UserFacingValueError("No unwritten chapter available in blueprint")

        target_chapter = blueprint.chapters[target_idx]
        chapters_in_progress = list(blueprint.chapters)
        chapters_in_progress[target_idx] = target_chapter.model_copy(update={"status": "in_progress"})
        in_progress_bp = blueprint.model_copy(update={"chapters": chapters_in_progress})
        self.save_blueprint(in_progress_bp)



        self.active_books.add(book_id)
        try:
            should_resume = False
            if hasattr(self.workflow, "has_unfinished_checkpoint"):
                should_resume = await self.workflow.has_unfinished_checkpoint(
                    book_id, target_chapter.chapter_key
                )
            elif (
                getattr(self.workflow, "checkpointer", None) is not None
                and hasattr(self.workflow, "graph")
            ):
                wf_cfg: RunnableConfig = {
                    "configurable": {"thread_id": f"authoring:{book_id}:{target_chapter.chapter_key}"}
                }
                existing = await self.workflow.graph.aget_state(wf_cfg)
                should_resume = bool(existing and existing.next)

            if should_resume:
                outcome = await self.workflow.resume_chapter(
                    book_id,
                    target_chapter.chapter_key,
                    on_progress=on_progress,
                )
            else:
                outcome = await self.workflow.run_chapter(
                    book_id,
                    target_chapter.chapter_key,
                    in_progress_bp,
                    on_progress=on_progress,
                    feedback_summary=feedback_summary,
                )
        finally:
            self.active_books.discard(book_id)

        self.last_outcomes[book_id] = outcome
        final_status = "published" if outcome.status in {"published", "degraded"} else "halted"
        final_chapters = list(in_progress_bp.chapters)
        final_chapters[target_idx] = in_progress_bp.chapters[target_idx].model_copy(
            update={"status": final_status}
        )
        self.save_blueprint(in_progress_bp.model_copy(update={"chapters": final_chapters}))
        return outcome

    async def inspect_state(self, session_key: str):
        if self.checkpointer is None:
            raise ValueError("State inspection requires a checkpointer")
        return await self.graph.aget_state(self._run_config(session_key))

    async def process_direct(
        self,
        content: str,
        session_key: str = "direct",
        *,
        on_progress: ProgressCallback | None = None,
        required_output: str | None = None,
        input_metadata: dict[str, Any] | None = None,
    ) -> str:
        if required_output == "book":
            if not session_key.startswith("livingbook:"):
                raise UserFacingValueError("Book authoring requires a livingbook session")
            book_id = session_key.removeprefix("livingbook:")
            editorial_request = content.strip()
            if editorial_request in {"生成下一章", "开始生成第一章"}:
                editorial_request = ""
            continuation = (input_metadata or {}).get("continuation_context")
            if isinstance(continuation, str):
                editorial_request = "\n\n".join(filter(None, (editorial_request, continuation)))
            outcome = await self.start_next_chapter(
                book_id,
                on_progress=on_progress,
                feedback_summary=editorial_request or None,
            )
            summary_text = (
                f"Chapter {outcome.chapter_key} {outcome.status}."
                if outcome.status != "halted"
                else f"Chapter {outcome.chapter_key} halted for review."
            )
            if self.checkpointer is not None:
                await self.graph.aupdate_state(
                    self._run_config(session_key),
                    {
                        "messages": [
                            HumanMessage(content=content),
                            AIMessage(content=summary_text),
                        ]
                    },
                    as_node=self._terminal_node,
                )
            return summary_text

        async with self.session_guard.hold(session_key):
            run_context = RunContext(
                on_progress=on_progress,
                session_key=session_key,
                user_input_enabled=self.user_input is not None and self.user_input.enabled_for(session_key),
            )
            config = self._run_config(session_key)
            if self.checkpointer is not None:
                info = await self.user_input.inspect(session_key) if self.user_input else None
                snapshot = info.snapshot if info else await self.graph.aget_state(config)
                if snapshot.next or (info and info.pending):
                    raise UserFacingError(
                        "This thread has unfinished work; resume before sending new input."
                    )

            book_id: str | None = None
            book_title: str | None = None
            book_goal: str | None = None
            if session_key.startswith("livingbook:"):
                book_id = session_key.removeprefix("livingbook:")
                try:
                    ws = BookWorkspace(self.artifact_root, book_id)
                    manifest = ws._manifest()
                    raw_title = manifest.get("title")
                    if isinstance(raw_title, str) and raw_title.strip():
                        book_title = raw_title.strip()
                    goal_doc = ws.read("goal.md")
                    if goal_doc["content"].strip():
                        book_goal = goal_doc["content"].strip()
                except (
                    FileNotFoundError,
                    OSError,
                    ValueError,
                    UnicodeError,
                    TypeError,
                    AttributeError,
                ):
                    pass

            metadata: dict[str, Any] = (
                {"chapterflow_request": copy.deepcopy(input_metadata)}
                if input_metadata is not None
                else {}
            )
            metadata["turn_environment"] = self._build_environment_context(
                required_output=required_output,
                book_id=book_id,
                book_title=book_title,
                book_goal=book_goal,
            )
            inputs: dict[str, Any] = {
                "messages": [HumanMessage(content=content, additional_kwargs=metadata)]
            }
            if self.chat_model is None:
                raise RuntimeError("No chat model is configured for this CourseLeadAgent")
            final = await self.graph.ainvoke(
                cast(Any, inputs),
                config=config,
                context=run_context,
                durability="sync" if self.checkpointer is not None else None,
            )
            return self._final_content(final)

    async def resume_direct(
        self,
        session_key: str = "direct",
        *,
        on_progress: ProgressCallback | None = None,
    ) -> str:
        async with self.session_guard.hold(session_key):
            run_context = RunContext(
                on_progress=on_progress,
                session_key=session_key,
                user_input_enabled=self.user_input is not None and self.user_input.enabled_for(session_key),
            )
            config = self._run_config(session_key)
            if self.checkpointer is None:
                raise ValueError("Resuming requires a checkpointer")
            if self.user_input is not None:
                info = await self.user_input.inspect(session_key)
                if info.question is not None:
                    raise UserInputError("answer_required")
                snapshot = (await self.user_input.stabilize(session_key, info)).snapshot
            else:
                snapshot = await self.graph.aget_state(config)
            if not snapshot.values.get("messages"):
                raise UserFacingValueError("No saved conversation exists for this thread")
            if not snapshot.next:
                return self._final_content(snapshot.values)
            if run_context.on_progress is not None:
                todos = snapshot.values.get("todos") or latest_plan(snapshot.values["messages"])
                if todos is not None:
                    run_context.on_progress("todo/write", todos=todos)
            if self.chat_model is None:
                raise RuntimeError("No chat model is configured for this CourseLeadAgent")
            final = await self.graph.ainvoke(
                None,
                config=config,
                context=run_context,
                durability="sync",
            )
            return self._final_content(final)

    @staticmethod
    def _final_content(final: dict[str, Any]) -> str:
        for item in final.get("__interrupt__", []):
            if isinstance(item.value, dict) and item.value.get("kind") == "ask_user":
                raise UserInputRequired(dict(item.value, request_id=item.id))
        last = final["messages"][-1]
        if isinstance(last, AIMessage) and not (last.tool_calls or last.invalid_tool_calls):
            return last.content if isinstance(last.content, str) else last.text
        return NO_RESPONSE

    async def close(self) -> None:
        return None

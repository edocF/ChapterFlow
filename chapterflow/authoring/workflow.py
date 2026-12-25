"""Outer LangGraph workflow orchestrating multi-agent chapter authoring, resume, and publishing."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from chapterflow.agent.tools.inspect_image import InspectImageTool
from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.compiler import (
    assemble_candidate_chapter as assemble_candidate_chapter,
)
from chapterflow.authoring.compiler import (
    compile_candidate_package as compile_candidate_package,
)
from chapterflow.authoring.models import (
    AuthoringState,
    BookBlueprint,
    ChapterScript,
    ReviewReport,
)
from chapterflow.authoring.render_worker import PlaywrightRenderWorker
from chapterflow.authoring.stages import (
    make_architect_node,
    make_author_node,
    make_interactive_node,
    make_research_node,
    make_review_node,
    route_after_review,
)
from chapterflow.config.schema import ToolFoldingConfig
from chapterflow.livingbook.database import LibraryStore
from chapterflow.runtime.events import ProgressCallback
from chapterflow.sandbox.manager import SandboxManager


class _FrozenEnvDoc(BaseModel):
    turn_started_at: str
    book_id: str
    chapter_key: str
    frozen_env: str


@dataclass
class AuthoringOutcome:
    """Result returned after a chapter authoring workflow completes or halts."""

    status: Literal["published", "degraded", "halted"]
    book_id: str
    chapter_key: str
    candidate_chapter: dict[str, Any] | None = None
    review_report: ReviewReport | None = None
    saved_catalog: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    revision_round: int = 0


def _coerce_blueprint(raw: Any) -> BookBlueprint | None:
    if raw is None:
        return None
    if isinstance(raw, BookBlueprint):
        return raw
    if isinstance(raw, dict):
        return BookBlueprint.model_validate(raw)
    return None


def _coerce_chapter_script(raw: Any) -> ChapterScript | None:
    if raw is None:
        return None
    if isinstance(raw, ChapterScript):
        return raw
    if isinstance(raw, dict):
        return ChapterScript.model_validate(raw)
    return None


def _coerce_review_report(raw: Any) -> ReviewReport | None:
    if raw is None:
        return None
    if isinstance(raw, ReviewReport):
        return raw
    if isinstance(raw, dict):
        return ReviewReport.model_validate(raw)
    return None


def _thread_id(book_id: str, chapter_key: str) -> str:
    return f"authoring:{book_id}:{chapter_key}"


def _build_outcome(
    state: dict[str, Any],
    *,
    book_id: str,
    chapter_key: str,
) -> AuthoringOutcome:
    published_result = state.get("published_result")
    result_dict = published_result if isinstance(published_result, dict) else {}

    raw_status = result_dict.get("status")
    if raw_status in {"published", "degraded", "halted"}:
        status = cast(Literal["published", "degraded", "halted"], raw_status)
    else:
        decision = state.get("publication_decision")
        if decision == "degrade_and_publish":
            status = "degraded"
        elif decision == "publish":
            status = "published"
        else:
            status = "halted"

    raw_candidate = state.get("candidate_chapter")
    candidate_chapter = raw_candidate if isinstance(raw_candidate, dict) else None
    raw_warnings = result_dict.get("warnings")
    if isinstance(raw_warnings, list):
        warnings = [str(w) for w in raw_warnings]
    elif candidate_chapter is not None and isinstance(candidate_chapter.get("warnings"), list):
        warnings = [str(w) for w in candidate_chapter["warnings"]]
    else:
        warnings = []

    saved_catalog = result_dict.get("saved_catalog")
    return AuthoringOutcome(
        status=status,
        book_id=book_id,
        chapter_key=chapter_key,
        candidate_chapter=candidate_chapter,
        review_report=_coerce_review_report(state.get("review_report")),
        saved_catalog=saved_catalog if isinstance(saved_catalog, dict) else None,
        warnings=warnings,
        revision_round=int(state.get("revision_round", 0)),
    )


class AuthoringWorkflow:
    """Compiled LangGraph outer workflow for single-chapter closed-loop authoring."""

    def __init__(
        self,
        *,
        artifact_root: Path,
        chat_model: BaseChatModel | None,
        checkpointer: BaseCheckpointSaver | None,
        store: LibraryStore | None = None,
        render_worker: Any = None,
        reader_model: BaseChatModel | None = None,
        visual_model: BaseChatModel | None = None,
        search_tool: BaseTool | None = None,
        fetch_tool: BaseTool | None = None,
        image_search_tool: BaseTool | None = None,
        inspect_tool: InspectImageTool | None = None,
        sandbox: SandboxManager | None = None,
        tool_folding: ToolFoldingConfig | None = None,
    ) -> None:
        self.artifact_root = Path(artifact_root)
        self.chat_model = chat_model
        self.checkpointer = checkpointer
        self.store = store
        self.render_worker = (
            render_worker if render_worker is not None else PlaywrightRenderWorker()
        )
        self.reader_model = reader_model if reader_model is not None else chat_model
        self.visual_model = visual_model if visual_model is not None else chat_model

        research_node = make_research_node(
            self.chat_model,
            search_tool,
            fetch_tool,
            self.artifact_root,
            sandbox=sandbox,
            tool_folding=tool_folding,
        )
        architect_node = make_architect_node(self.chat_model, self.artifact_root)
        author_node = make_author_node(self.chat_model, self.artifact_root)
        interactive_node = make_interactive_node(
            self.chat_model,
            self.render_worker,
            self.artifact_root,
            image_search_tool=image_search_tool,
            inspect_tool=inspect_tool,
        )
        review_node = make_review_node(
            self.reader_model,
            self.visual_model,
            self.render_worker,
            self.artifact_root,
            inspect_tool=inspect_tool,
        )

        async def publish_node(
            state: AuthoringState,
            config: RunnableConfig,
        ) -> dict[str, Any]:
            book_id = str(state.get("book_id") or "")
            chapter_key = str(state.get("chapter_key") or "")
            raw_candidate = state.get("candidate_chapter")
            if not isinstance(raw_candidate, dict):
                raise ValueError("Publish node requires 'candidate_chapter'")

            blueprint = _coerce_blueprint(state.get("blueprint"))
            chapter_script = _coerce_chapter_script(state.get("chapter_script"))
            decision = state.get("publication_decision")
            status: Literal["published", "degraded"] = (
                "degraded" if decision == "degrade_and_publish" else "published"
            )
            raw_warnings = raw_candidate.get("warnings")
            warnings = [str(w) for w in raw_warnings] if isinstance(raw_warnings, list) else []

            configurable = (config or {}).get("configurable", {})
            on_progress: ProgressCallback | None = (
                configurable.get("on_progress") if isinstance(configurable, dict) else None
            )

            saved_catalog: dict[str, Any] | None = None
            if self.store is not None:
                compiled_pkg = compile_candidate_package(
                    {key: value for key, value in raw_candidate.items() if key != "assessment"},
                    chapter_script=chapter_script,
                    blueprint=blueprint,
                )
                existing_catalog = await self.store.get_book_catalog(book_id)
                expected_revision = (
                    existing_catalog["book_revision"] if existing_catalog is not None else 0
                )

                chapters_snapshot: list[dict[str, Any]] = []
                replaced = False
                if existing_catalog is not None:
                    for entry in existing_catalog.get("chapters", []):
                        entry_key = str(entry["source_key"])
                        if entry_key == chapter_key:
                            chapters_snapshot.append(
                                {"source_key": chapter_key, "content": compiled_pkg}
                            )
                            replaced = True
                        else:
                            existing_pkg = await self.store.get_chapter(
                                book_id,
                                str(entry["chapter_id"]),
                                version=entry.get("version"),
                            )
                            if existing_pkg is not None:
                                stripped_pkg = {
                                    k: v
                                    for k, v in existing_pkg.items()
                                    if k not in {"chapter_id", "version"}
                                }
                                chapters_snapshot.append(
                                    {"source_key": entry_key, "content": stripped_pkg}
                                )
                if not replaced:
                    chapters_snapshot.append(
                        {"source_key": chapter_key, "content": compiled_pkg}
                    )

                book_title = (
                    blueprint.title
                    if blueprint is not None and blueprint.title.strip()
                    else (
                        str(existing_catalog["title"])
                        if existing_catalog is not None
                        else compiled_pkg["title"]
                    )
                )
                snapshot = {
                    "book_id": book_id,
                    "title": book_title,
                    "chapters": chapters_snapshot,
                }
                if on_progress is not None:
                    on_progress("book_saving", stage="publish", actor="Publisher")
                saved_catalog = await self.store.save_book(
                    book_id,
                    snapshot,
                    expected_revision=expected_revision,
                )
                if on_progress is not None:
                    on_progress("book_saved", stage="publish", actor="Publisher", success=True)

            return {
                "current_stage": "publish",
                "published_result": {
                    "status": status,
                    "saved_catalog": saved_catalog,
                    "warnings": warnings,
                },
            }

        async def halt_node(
            state: AuthoringState,
            config: RunnableConfig,
        ) -> dict[str, Any]:
            raw_candidate = state.get("candidate_chapter")
            warnings = (
                [str(w) for w in raw_candidate["warnings"]]
                if isinstance(raw_candidate, dict) and isinstance(raw_candidate.get("warnings"), list)
                else []
            )
            return {
                "current_stage": "halt",
                "published_result": {
                    "status": "halted",
                    "saved_catalog": None,
                    "warnings": warnings,
                },
            }

        graph = StateGraph(AuthoringState)
        graph.add_node("research", cast(Any, research_node))
        graph.add_node("architect", cast(Any, architect_node))
        graph.add_node("author", cast(Any, author_node))
        graph.add_node("interactive", cast(Any, interactive_node))
        graph.add_node("review", cast(Any, review_node))
        graph.add_node("publish", publish_node)
        graph.add_node("halt", halt_node)

        graph.add_edge(START, "research")
        graph.add_edge("research", "architect")
        graph.add_edge("architect", "author")
        graph.add_edge("architect", "interactive")
        graph.add_edge("author", "review")
        graph.add_edge("interactive", "review")
        graph.add_conditional_edges(
            "review",
            route_after_review,
            {
                "research": "research",
                "architect": "architect",
                "author": "author",
                "interactive": "interactive",
                "publish": "publish",
                "halt": "halt",
            },
        )
        graph.add_edge("publish", END)
        graph.add_edge("halt", END)

        self.graph = graph.compile(checkpointer=checkpointer)

    def _build_frozen_env(self, book_id: str, chapter_key: str) -> str:
        """Freeze turn timestamp and chapter identity once per authoring run."""
        turn_started_at = datetime.now(UTC).isoformat()
        frozen_env = (
            f'<env turn_started_at="{turn_started_at}" '
            f'book_id="{book_id}" chapter_key="{chapter_key}" />'
        )
        doc = _FrozenEnvDoc(
            turn_started_at=turn_started_at,
            book_id=book_id,
            chapter_key=chapter_key,
            frozen_env=frozen_env,
        )
        ArtifactStore(self.artifact_root, book_id, chapter_key).save_json("frozen_env.json", doc)
        return frozen_env

    async def run_chapter(
        self,
        book_id: str,
        chapter_key: str,
        blueprint: BookBlueprint,
        *,
        on_progress: ProgressCallback | None = None,
        feedback_summary: str | None = None,
    ) -> AuthoringOutcome:
        """Run the full closed-loop authoring workflow for a chapter."""
        if not book_id or not chapter_key:
            raise ValueError("book_id and chapter_key must be non-empty")

        tid = _thread_id(book_id, chapter_key)
        cfg: RunnableConfig = {
            "configurable": {
                "thread_id": tid,
                **({"on_progress": on_progress} if on_progress is not None else {}),
            }
        }
        if self.checkpointer is not None:
            existing = await self.graph.aget_state(cfg)
            if existing and existing.next:
                raise RuntimeError(
                    f"Existing unfinished checkpoint for {tid}; call resume_chapter() instead."
                )

        frozen_env = self._build_frozen_env(book_id, chapter_key)
        initial_state: AuthoringState = {
            "book_id": book_id,
            "chapter_key": chapter_key,
            "frozen_env": frozen_env,
            "editorial_request": feedback_summary,
            "blueprint": blueprint,
            "revision_round": 0,
            "pending_repair": None,
            "current_stage": "research",
        }
        final_state = await self.graph.ainvoke(initial_state, config=cfg)
        return _build_outcome(dict(final_state), book_id=book_id, chapter_key=chapter_key)

    async def has_unfinished_checkpoint(self, book_id: str, chapter_key: str) -> bool:
        """Return True when an interrupted/cancelled checkpoint exists for this chapter."""
        if not book_id or not chapter_key or self.checkpointer is None:
            return False
        cfg: RunnableConfig = {"configurable": {"thread_id": _thread_id(book_id, chapter_key)}}
        existing = await self.graph.aget_state(cfg)
        return bool(existing and existing.next)

    async def resume_chapter(
        self,
        book_id: str,
        chapter_key: str,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> AuthoringOutcome:
        """Resume an interrupted or cancelled chapter authoring run from its checkpoint."""
        if not book_id or not chapter_key:
            raise ValueError("book_id and chapter_key must be non-empty")
        if self.checkpointer is None:
            raise RuntimeError("resume_chapter requires a configured checkpointer")

        tid = _thread_id(book_id, chapter_key)
        cfg: RunnableConfig = {
            "configurable": {
                "thread_id": tid,
                **({"on_progress": on_progress} if on_progress is not None else {}),
            }
        }
        snap = await self.graph.aget_state(cfg)
        if not snap or not snap.values:
            raise RuntimeError(f"No checkpoint found for {tid}")
        if not snap.next and snap.values.get("published_result"):
            return _build_outcome(dict(snap.values), book_id=book_id, chapter_key=chapter_key)

        final_state = await self.graph.ainvoke(None, config=cfg)
        return _build_outcome(dict(final_state), book_id=book_id, chapter_key=chapter_key)

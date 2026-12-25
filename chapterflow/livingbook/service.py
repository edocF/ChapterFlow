"""书本入口协调：文件、正式书库、现有 checkpoint 与 Runtime。"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import TYPE_CHECKING, Any

from chapterflow.agent.tools.ask_user import UserInputError
from chapterflow.agent.tools.todos import latest_plan
from chapterflow.agent.user_input import InputState, UserInput
from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.models import ReviewReport
from chapterflow.errors import UserFacingError
from chapterflow.livingbook.continuation import (
    render_continuation_context,
    validate_book_continuation,
)
from chapterflow.livingbook.database import LibraryError
from chapterflow.livingbook.sources import assemble_local_book
from chapterflow.livingbook.workspace import BookWorkspace, create_book, scan_books
from chapterflow.session.lock import SessionGuard

if TYPE_CHECKING:
    from chapterflow.authoring.course_lead import CourseLeadAgent
    from chapterflow.authoring.workflow import AuthoringOutcome, AuthoringWorkflow


class BookService:
    def __init__(
        self,
        root,
        library,
        runtime,
        control_lock,
        *,
        authoring_workflow: AuthoringWorkflow | None = None,
        course_lead: CourseLeadAgent | None = None,
    ):
        self.root, self.library, self.runtime, self.control_lock = root, library, runtime, control_lock
        self.agent = runtime.agent
        self.guard = getattr(self.agent, "session_guard", None) or SessionGuard()
        self.authoring_workflow = authoring_workflow
        self.course_lead = course_lead
        self._active_authoring: dict[str, asyncio.Task[Any]] = {}
        self._active_authoring_turns: dict[str, Any] = {}
        self._halted_reviews: dict[str, dict[str, Any]] = {}

    async def resolve(self, book_id):
        if not re.fullmatch(r"[a-f0-9]{32}", book_id):
            raise LibraryError("book_not_found")
        catalog = await self.library.get_book_catalog(book_id)
        if catalog is None:
            try:
                manifest = self.workspace(book_id)._manifest()
            except LibraryError:
                raise LibraryError("book_not_found") from None
            catalog = await self.library.ensure_book(manifest)
        return catalog

    def workspace(self, book_id):
        try:
            book = BookWorkspace(self.root, book_id)
            book._manifest()
            return book
        except (OSError, ValueError, UnicodeError, TypeError, AttributeError):
            raise LibraryError("workspace_unavailable") from None

    async def create(self, title, goal):
        try:
            manifest = create_book(self.root, title=title, goal=goal, book_id=uuid.uuid4().hex)
        except (OSError, ValueError, UnicodeError):
            raise LibraryError("workspace_unavailable") from None
        # Files and SQLite cannot share a transaction. A valid manifest is recoverable
        # by resolve/list if registration is interrupted; never delete user work here.
        await self.library.ensure_book(manifest)
        return await self.view(manifest["book_id"])

    async def list(self):
        try:
            scanned = scan_books(self.root)
        except (OSError, ValueError):
            scanned = {"books": [], "warnings": [{"code": "workspace_unavailable"}]}
        catalogs = await self.library.list_book_catalogs(scanned["books"])
        available = {item["book_id"] for item in scanned["books"]}
        warnings = list(scanned["warnings"])
        warned = {item.get("book_id") for item in warnings}
        for item in catalogs:
            item["session_key"] = f"livingbook:{item['book_id']}"
            if item["book_id"] not in available and item["book_id"] not in warned:
                warnings.append({"book_id": item["book_id"], "code": "workspace_unavailable"})
        return {"books": catalogs, "warnings": warnings}

    async def view(self, book_id):
        catalog = await self.resolve(book_id)
        result = {**catalog, "session_key": f"livingbook:{book_id}", "goal": None, "goal_revision": None,
                  "roadmap": None, "roadmap_revision": None, "nodes": [], "warnings": []}
        try:
            book = self.workspace(book_id)
        except LibraryError:
            result["warnings"].append({"code": "workspace_unavailable"})
            return result
        for name in ("goal", "roadmap"):
            try:
                document = book.read(f"{name}.md")
                result[name], result[f"{name}_revision"] = document["content"], document["revision"]
                if name == "roadmap":
                    result["nodes"] = book.parse_roadmap(document["content"])
            except (OSError, ValueError, UnicodeError):
                result["warnings"].append({"code": "file_invalid", "path": f"{name}.md"})
        return result

    async def read_file(self, book_id, path):
        await self.resolve(book_id)
        try:
            return self.workspace(book_id).read(path)
        except FileNotFoundError:
            raise LibraryError("file_not_found") from None
        except (OSError, ValueError, UnicodeError):
            raise LibraryError("file_invalid") from None

    async def chapter(self, book_id, chapter_id, version):
        await self.resolve(book_id)
        chapter = await self.library.get_chapter(book_id, chapter_id, version=version)
        if chapter is None:
            raise LibraryError("chapter_not_found")
        return chapter

    async def _execution_state(self, book_id):
        session = f"livingbook:{book_id}"
        user_input = getattr(self.agent, "user_input", None)
        if user_input is not None:
            return await user_input.inspect(session)
        if not hasattr(self.agent, "inspect_state"):
            raise LibraryError("checkpoint_unavailable")
        snapshot = await self.agent.inspect_state(session)
        return InputState(snapshot, None, None, None, bool(snapshot.next))

    async def messages(self, book_id, *, limit, before_message_id):
        await self.resolve(book_id)
        info = await self._execution_state(book_id)
        snapshot = info.snapshot
        questions = UserInput.history(info)
        visible = []
        for message in snapshot.values.get("messages", []):
            if message.id in questions:
                visible.append(questions[message.id])
                continue
            if message.type not in {"human", "ai"} or getattr(message, "tool_calls", None) or getattr(message, "invalid_tool_calls", None):
                continue
            if message.additional_kwargs.get("chapterflow_internal") in {"book_validation", "completion_candidate", "todo-reminder"}:
                continue
            content = message.content if isinstance(message.content, str) else message.text
            if content:
                visible.append({"message_id": message.id, "role": "user" if message.type == "human" else "assistant", "content": content})
        end = len(visible)
        if before_message_id is not None:
            matches = [i for i, item in enumerate(visible) if item["message_id"] == before_message_id]
            if not matches:
                raise LibraryError("invalid_cursor")
            end = matches[0]
        start = max(0, end - limit)
        page = visible[start:end]
        return {"messages": page, "next_before": page[0]["message_id"] if start and page else None}

    def _is_authoring_locked(self, book_id: str) -> bool:
        task = self._active_authoring.get(book_id)
        if task is not None:
            if task.done():
                self._active_authoring.pop(book_id, None)
            else:
                return True
        turn = self._active_authoring_turns.get(book_id)
        if turn is not None:
            if turn.done:
                self._active_authoring_turns.pop(book_id, None)
            else:
                return True
        if self.course_lead is not None and book_id in self.course_lead.active_books:
            return True
        return False

    def _halted_review_summary(self, book_id: str) -> dict[str, Any] | None:
        if self.course_lead is not None:
            last = getattr(self.course_lead, "last_outcomes", {}).get(book_id)
            if last is not None:
                if last.status != "halted":
                    self._halted_reviews.pop(book_id, None)
                    return None
                return {
                    "chapter_key": last.chapter_key,
                    "status": "halted",
                    "warnings": list(last.warnings),
                    "revision_round": last.revision_round,
                    "findings": (
                        [f.model_dump(mode="json") for f in last.review_report.findings]
                        if last.review_report is not None
                        else []
                    ),
                    "transfer_passed": (
                        last.review_report.transfer_passed
                        if last.review_report is not None
                        else False
                    ),
                }
        if book_id in self._halted_reviews:
            return self._halted_reviews[book_id]
        if self.course_lead is None:
            return None
        try:
            bp = self.course_lead.load_blueprint(book_id)
        except Exception:
            return None
        if bp is None:
            return None
        for ch in bp.chapters:
            if ch.status == "halted":
                store = ArtifactStore(self.root, book_id, ch.chapter_key)
                report = None
                try:
                    report = store.load_json("review_report.json", ReviewReport)
                except Exception:
                    report = None
                warnings: list[str] = []
                try:
                    cand_path = store._resolve_path("candidate_chapter.json")
                    if cand_path.is_file():
                        import json

                        cand = json.loads(cand_path.read_text(encoding="utf-8"))
                        if isinstance(cand, dict) and isinstance(cand.get("warnings"), list):
                            warnings = [str(w) for w in cand["warnings"]]
                except Exception:
                    warnings = []
                return {
                    "chapter_key": ch.chapter_key,
                    "status": "halted",
                    "warnings": warnings,
                    "findings": [f.model_dump(mode="json") for f in report.findings] if report else [],
                    "transfer_passed": report.transfer_passed if report else False,
                }
        return None

    async def execution(self, book_id, *, can_execute):
        await self.resolve(book_id)
        info = await self._execution_state(book_id)
        pending = info.pending
        question = info.question
        turn = self.runtime.active_turn
        running = turn is not None and not turn.done
        authoring_locked = self._is_authoring_locked(book_id)
        own = turn if turn is not None and turn.session_key == f"livingbook:{book_id}" else None
        if own is not None and own.status == "waiting" and question is None:
            own = None
        from chapterflow.api.schemas.turns import TurnView

        return {
            "turn": TurnView.from_turn(own).model_dump() if own is not None else None,
            "todos": own.todos if own is not None else (
                info.snapshot.values.get("todos")
                or latest_plan(info.snapshot.values.get("messages", []))
            ),
            "pending": pending,
            "pending_question": question,
            "can_resume": pending and question is None and can_execute and not running and not authoring_locked,
            "authoring_locked": authoring_locked,
            "halted_review": self._halted_review_summary(book_id),
        }

    async def answer(self, book_id, request_id, answers):
        return await self._question_action(book_id, request_id, answers=answers)

    async def cancel_question(self, book_id, request_id):
        return await self._question_action(book_id, request_id)

    async def _question_action(self, book_id, request_id, *, answers=None):
        async with self.control_lock:
            await self.resolve(book_id)
            user_input = getattr(self.agent, "user_input", None)
            if user_input is None:
                raise LibraryError("checkpoint_unavailable")
            session = f"livingbook:{book_id}"
            try:
                async with self.guard.hold(session):
                    if answers is None:
                        return await user_input.cancel(session, request_id)
                    return await user_input.save(session, request_id, answers)
            except UserInputError as error:
                raise LibraryError(error.code) from None
            except UserFacingError:
                raise LibraryError("session_busy") from None

    async def start(self, book_id, body, start_turn):
        async with self.control_lock:
            catalog = await self.resolve(book_id)
            book = self.workspace(book_id)
            if self._is_authoring_locked(book_id):
                raise LibraryError("session_busy")
            try:
                async with self.guard.hold(f"livingbook:{book_id}"):
                    user_input = getattr(self.agent, "user_input", None)
                    info = await self._execution_state(book_id)
                    pending = info.pending
                    expected_question = getattr(body, "resume_question_id", None)
                    if expected_question is not None and (
                        user_input is None or user_input.current_request(info) != expected_question
                    ):
                        raise LibraryError("question_closed")
                    if info.question and body.resume:
                        raise LibraryError("answer_required")
                    if pending and not body.resume:
                        raise LibraryError("pending_execution")
                    if body.resume and not pending:
                        raise LibraryError("nothing_to_resume")
                    metadata = None
                    if getattr(body, "chapter_action", None) == "append_one":
                        chapters = catalog["chapters"]
                        revision = catalog["book_revision"]
                        if revision != body.expected_book_revision:
                            raise LibraryError("version_conflict")
                        if not chapters:
                            raise LibraryError("working_copy_changed")
                        if self.authoring_workflow is None:
                            working = await assemble_local_book(book)
                            if working["issues"] or await validate_book_continuation(
                                self.library, book_id, working, chapters, appending=False
                            ):
                                raise LibraryError("working_copy_changed")
                        metadata = {
                            "book_continuation": {
                                "base_chapters": [{k: c[k] for k in ("source_key", "chapter_id", "version")} for c in chapters],
                                "book_revision": revision,
                                "append_count": 1,
                            },
                            "continuation_context": render_continuation_context(
                                book, chapters, await self.chapter(book_id, chapters[-1]["chapter_id"], chapters[-1]["version"])
                            ),
                        }
                    # No await between Runtime.start and releasing SessionGuard: the
                    # scheduled agent obtains that same guard after this block exits.
                    started = start_turn(metadata) if metadata is not None else start_turn()
                    if self.authoring_workflow is not None and getattr(body, "required_output", None) == "book":
                        active_turn = getattr(self.runtime, "active_turn", None)
                        if active_turn is not None and active_turn.session_key == f"livingbook:{book_id}":
                            self._active_authoring_turns[book_id] = active_turn
                    return started
            except LibraryError:
                raise
            except UserFacingError:
                raise LibraryError("session_busy") from None

    def start_authoring(
        self,
        book_id: str,
        *,
        chapter_key: str | None = None,
        feedback_summary: str | None = None,
        on_progress: Any = None,
    ) -> asyncio.Task[AuthoringOutcome]:
        """Explicitly start a single-flight AuthoringWorkflow run for `book_id`."""
        if self.course_lead is None or self.authoring_workflow is None:
            raise LibraryError("checkpoint_unavailable")
        if self._is_authoring_locked(book_id):
            raise LibraryError("session_busy")
        turn = getattr(self.runtime, "active_turn", None)
        if turn is not None and not turn.done and turn.session_key == f"livingbook:{book_id}":
            raise LibraryError("session_busy")

        course_lead = self.course_lead

        async def _run() -> AuthoringOutcome:
            try:
                outcome = await course_lead.start_next_chapter(
                    book_id,
                    chapter_key=chapter_key,
                    on_progress=on_progress,
                    feedback_summary=feedback_summary,
                )
                if outcome.status == "halted":
                    self._halted_reviews[book_id] = {
                        "chapter_key": outcome.chapter_key,
                        "status": "halted",
                        "warnings": list(outcome.warnings),
                        "revision_round": outcome.revision_round,
                        "findings": (
                            [f.model_dump(mode="json") for f in outcome.review_report.findings]
                            if outcome.review_report is not None
                            else []
                        ),
                        "transfer_passed": (
                            outcome.review_report.transfer_passed
                            if outcome.review_report is not None
                            else False
                        ),
                    }
                else:
                    self._halted_reviews.pop(book_id, None)
                return outcome
            finally:
                self._active_authoring.pop(book_id, None)

        task = asyncio.create_task(_run(), name=f"authoring:{book_id}")
        self._active_authoring[book_id] = task
        return task

    async def cancel_authoring(self, book_id: str) -> bool:
        """Cancel an active AuthoringWorkflow run for `book_id`, if any."""
        cancelled = False
        task = self._active_authoring.get(book_id)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            cancelled = True
        turn = self._active_authoring_turns.get(book_id)
        if turn is not None and not turn.done:
            if await self.runtime.cancel(turn.id):
                await turn.wait()
                cancelled = True
        return cancelled

    @staticmethod
    def _check_goal_revision(book, body):
        try:
            current = book.read("goal.md")
            if current["revision"] != body.expected_revision:
                raise LibraryError("revision_conflict")
        except (OSError, ValueError, UnicodeError):
            raise LibraryError("file_invalid") from None

    async def update_goal(self, book_id, body):
        async with self.control_lock:
            await self.resolve(book_id)
            if self._is_authoring_locked(book_id):
                raise LibraryError("session_busy")
            book = self.workspace(book_id)
            turn = self.runtime.active_turn
            if turn is not None and not turn.done and turn.session_key == f"livingbook:{book_id}":
                if not body.cancel_active:
                    raise LibraryError("session_busy")
                self._check_goal_revision(book, body)
                await self.runtime.cancel(turn.id)
                await turn.wait()
            try:
                async with self.guard.hold(f"livingbook:{book_id}"):
                    # Reject stale editors before ending any current question.
                    self._check_goal_revision(book, body)
                    user_input = getattr(self.agent, "user_input", None)
                    info = await self._execution_state(book_id)
                    request_id = user_input.current_request(info) if user_input is not None else None
                    if body.cancel_active and request_id and user_input is not None:
                        await user_input.cancel(f"livingbook:{book_id}", request_id)
                        info = await user_input.inspect(f"livingbook:{book_id}")
                    if info.pending:
                        raise LibraryError("pending_execution")
                    try:
                        return book.update_goal(body.content, expected_revision=body.expected_revision)
                    except (OSError, ValueError, UnicodeError):
                        raise LibraryError("file_invalid") from None
            except LibraryError:
                raise
            except UserFacingError:
                raise LibraryError("session_busy") from None

"""生成结束的业务验收；没有新的模型工具或执行调度器。"""

import json
import sqlite3

from langchain_core.messages import HumanMessage

from chapterflow.errors import UserFacingError, UserFacingValueError
from chapterflow.livingbook.continuation import validate_book_continuation
from chapterflow.livingbook.database import LibraryError
from chapterflow.livingbook.sources import assemble_book


class BookCompletion:
    output_kind = "book"

    def __init__(self, manager, store):
        self.manager = manager
        self.store = store

    async def begin(self, config, *, input_metadata=None) -> int:
        session = config.get("configurable", {}).get("thread_id", "")
        book = self.manager.book(session)
        if book is None:
            raise UserFacingValueError("Book output requires a valid Livingbook session")
        try:
            current = await self.store.get_book_catalog(book.book_id)
        except (sqlite3.Error, OSError) as error:
            raise UserFacingError(f"Book storage unavailable ({type(error).__name__})") from None
        revision = current["book_revision"] if current else 0
        continuation = (input_metadata or {}).get("book_continuation")
        if continuation and revision != continuation["book_revision"]:
            raise LibraryError("version_conflict")
        return revision

    async def finish(self, state, config, *, on_progress=None) -> dict:
        session = config.get("configurable", {}).get("thread_id", "")
        binding = state.get("sandbox")
        if not self.manager.is_prepared(binding):
            if on_progress:
                on_progress("sandbox_preparing")
            binding = await self.manager.prepare(session, binding)
        config = {**config, "configurable": {**config.get("configurable", {}), "sandbox": binding}}
        if on_progress:
            on_progress("book_validating")
        snapshot = await assemble_book(self.manager, config)
        if not snapshot["issues"] and state["completion_base_revision"] == 0 and len(snapshot["chapters"]) != 1:
            snapshot["issues"].append({"file": "work/book.json", "path": "chapters", "code": "initial_chapter_scope",
                "message": "First delivery must contain ONE complete chapter. Keep later topics in roadmap.md. Develop the first chapter with explanations, worked examples and practice; do not split it into many brief chapters."})
        continuation = None
        for message in reversed(state["messages"]):
            if isinstance(message, HumanMessage) and not message.additional_kwargs.get("chapterflow_internal"):
                continuation = message.additional_kwargs.get("chapterflow_request", {}).get("book_continuation")
                if continuation and not snapshot["issues"]:
                    snapshot["issues"] = await validate_book_continuation(
                        self.store, snapshot["book_id"], snapshot, continuation["base_chapters"]
                    )
                break
        if snapshot["issues"]:
            if on_progress:
                on_progress("book_validating", success=False, text=f"发现 {len(snapshot['issues'])} 项书稿问题，正在返回修正。")
            return self._repair(binding, snapshot["issues"])
        append_options = {"append_source_key": snapshot["chapters"][-1]["source_key"]} if continuation else {}
        try:
            if on_progress:
                on_progress("book_saving")
            result = await self.store.save_book(snapshot["book_id"], snapshot, expected_revision=state["completion_base_revision"], **append_options)
        except LibraryError as error:
            if error.code != "chapter_key_in_use":
                raise
            return self._repair(binding, [{"file": "work/book.json", "path": "chapters", "code": error.code,
                "message": f"The key {error.details['source_key']} previously belonged to a saved chapter. Move the new chapter to a never-used key and update the index."}])
        except (sqlite3.Error, OSError) as error:
            raise UserFacingError(f"Book storage unavailable ({type(error).__name__}); resume to retry saving.") from None
        if on_progress:
            on_progress("book_saved", success=True)
        return {"sandbox": binding, "completion_status": "complete", "completion_result": result}

    @staticmethod
    def _repair(binding, issues):
        report = json.dumps({"issues": issues}, ensure_ascii=False)
        feedback = HumanMessage(
            content="自动校验结果（程序生成，不是用户回答）：修复以下书稿问题后再结束生成。\n" + report[:12_000],
            additional_kwargs={"chapterflow_internal": "book_validation"},
        )
        return {"sandbox": binding, "completion_status": "repair", "messages": [feedback]}

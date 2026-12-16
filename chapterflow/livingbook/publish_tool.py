"""Livingbook 自主成书工具：在普通对话中直接校验整书并事务保存到书库。"""

import json
import sqlite3
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field

from chapterflow.agent.tools.sandbox import SandboxTool
from chapterflow.livingbook.database import LibraryError
from chapterflow.livingbook.sources import assemble_book


class PublishBookInput(BaseModel):
    summary: str = Field(
        default="",
        max_length=500,
        description="本次发布或修订的一句话说明（可选）。",
    )


class PublishBookTool(SandboxTool):
    """校验 /workspace/work/ 下的整本书稿并事务保存到正式书库。"""

    name: str = "publish_book"
    description: str = (
        "在完成 work/book.json 及对应章节组件与 assessment.json 编写后调用，用于整书校验并正式保存到书库。"
        "首次成书必须且仅索引 1 个完整章节。若校验发现问题，会返回详细 issues 列表，请在当前回合修复后再次调用。"
    )
    args_schema: ArgsSchema | None = PublishBookInput
    store: Any = Field(exclude=True, repr=False)

    async def _arun(self, summary: str = "", *, config: RunnableConfig) -> str:
        configurable = (config or {}).get("configurable") or {}
        session = configurable.get("thread_id", "")
        on_progress = configurable.get("on_progress")

        book = self.manager.book(session)
        if book is None:
            return "Error: publish_book 仅可在 Livingbook 书本会话中使用。"

        try:
            current = await self.store.get_book_catalog(book.book_id)
        except (sqlite3.Error, OSError) as error:
            return f"Error: 书库暂时不可用 ({type(error).__name__})。"

        expected_revision = current["book_revision"] if current else 0

        if on_progress is not None:
            on_progress("book_validating")

        snapshot = await assemble_book(self.manager, config)
        if not snapshot["issues"] and expected_revision == 0 and len(snapshot["chapters"]) != 1:
            snapshot["issues"].append({
                "file": "work/book.json",
                "path": "chapters",
                "code": "initial_chapter_scope",
                "message": (
                    "First delivery must contain ONE complete chapter. Keep later topics in roadmap.md. "
                    "Develop the first chapter with explanations, worked examples and practice."
                ),
            })

        if snapshot["issues"]:
            if on_progress is not None:
                on_progress(
                    "book_validating",
                    success=False,
                    text=f"发现 {len(snapshot['issues'])} 项书稿问题，正在返回修正。",
                )
            return json.dumps(
                {"status": "repair_needed", "issues": snapshot["issues"]},
                ensure_ascii=False,
            )

        try:
            if on_progress is not None:
                on_progress("book_saving")
            saved = await self.store.save_book(
                snapshot["book_id"],
                snapshot,
                expected_revision=expected_revision,
            )
        except LibraryError as error:
            if error.code == "chapter_key_in_use":
                return json.dumps(
                    {
                        "status": "repair_needed",
                        "issues": [{
                            "file": "work/book.json",
                            "path": "chapters",
                            "code": error.code,
                            "message": (
                                f"The key {error.details['source_key']} previously belonged to a saved chapter. "
                                "Move the new chapter to a never-used key and update work/book.json."
                            ),
                        }],
                    },
                    ensure_ascii=False,
                )
            return f"Error: 保存书本失败 ({error.code})。"
        except (sqlite3.Error, OSError) as error:
            return f"Error: 书库写入失败 ({type(error).__name__})，请稍后重试。"

        if on_progress is not None:
            on_progress("book_saved", success=True)

        return json.dumps(
            {
                "status": "saved",
                "book_id": saved["book_id"],
                "book_revision": saved["book_revision"],
                "chapter_count": len(saved["chapters"]),
                "summary": summary,
            },
            ensure_ascii=False,
        )

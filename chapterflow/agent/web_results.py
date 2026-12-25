"""Freeze oversized main-agent web previews once, before checkpointing the tool batch."""

import asyncio
import hashlib
import json
import logging
import re
from urllib.parse import urlsplit

from langchain_core.messages import BaseMessage, ToolMessage

logger = logging.getLogger(__name__)
WEB_INLINE_CHARS = 6_000
WEB_RESULT_TOOLS = {"web_search", "image_search", "web_fetch"}


def web_model_message(message: BaseMessage) -> BaseMessage:
    if (isinstance(message, ToolMessage) and message.name in WEB_RESULT_TOOLS
            and isinstance(message.artifact, dict)):
        preview = message.artifact.get("web_preview")
        if isinstance(preview, str):
            return message.model_copy(update={"content": preview, "artifact": None})
    return message


def _search_preview(payload, paths):
    rows = payload["results"]
    visible = []
    preview = {"saved_paths": paths, "truncated": True, "query": payload["query"],
               "provider": payload["provider"], "results": visible, "omitted_results": len(rows)}
    for key in ("kind", "category", "attempted_queries", "matched_query"):
        if key in payload:
            preview[key] = payload[key]

    def encode():
        return json.dumps(preview, ensure_ascii=False, separators=(",", ":"))

    for row in rows:
        if payload.get("kind") == "web":
            key = "summary" if row.get("summary") else "snippet"
            excerpt = row.get(key, "")
            row = {"title": row["title"], "source_url": row["source_url"],
                   key: excerpt if len(excerpt) <= 600 else excerpt[:599] + "…"}
        # Keep links and image attribution intact, even when the next entry won't fit.
        visible.append(row)
        if len(encode()) > WEB_INLINE_CHARS:
            visible.pop()
        else:
            preview["omitted_results"] -= 1
    if len(encode()) > WEB_INLINE_CHARS:
        # A query with many escaped characters can fill the budget by itself.
        preview.pop("query")
    return encode()


def _fetch_preview(text, paths):
    header, _, body = text.partition("\n\n")
    notice = "Preview only. Read the saved tool result with read_file: " + ", ".join(paths)
    # The range in the original header describes the fetched chunk, not the preview.
    header = header.replace(" | Range: chars ", " | Saved range: chars ", 1)
    prefix = f"{notice}\n{header}\n\n"
    return (prefix + body)[:WEB_INLINE_CHARS - 2] + "\n…"


def _save_book(manager, session, files):
    book = manager.book(session)
    for path, part in files.items():
        relative = path.removeprefix("/workspace/")
        try:
            book.write(relative, part, expected_revision=None)
        except ValueError:
            if book.read(relative)["content"] != part:
                raise


async def prepare_web_results(receipts, manager, config):
    """Only the main graph calls this. Keep the full ToolMessage for recovery and image checks."""
    values = config["configurable"]
    session = values.get("thread_id", "")
    binding = values.get("sandbox")
    for receipt in receipts:
        name, text = receipt.name, receipt.content
        if name not in WEB_RESULT_TOOLS or not isinstance(text, str) or len(text) <= WEB_INLINE_CHARS:
            continue
        if receipt.status == "error" or text.lstrip().startswith("Error"):
            continue
        try:
            payload: dict = {}
            if name in {"web_search", "image_search"}:
                payload = json.loads(text)
                tag = payload.get("category") if name == "image_search" else payload.get("kind", "web")
                label = f"{tag}-{payload['query']}"
                extension = "json"
            else:
                source, action, _ = text.split("\n", 2)
                url = urlsplit(source.removeprefix("Source: "))
                page = action.removeprefix("Action: ").split(" (")[0].replace(" | Range: chars ", "-")
                label = f"{page[:22]}-{url.hostname}{url.path}"
                extension = "txt"
            slug = re.sub(r"[^\w-]+", "-", label).strip("-")[:48]
            data = text.encode("utf-8")
            digest = hashlib.sha256(data).hexdigest()[:16]
            stem = f"/workspace/work/research/{name}/{slug}-{digest}"
            book = session.startswith("livingbook:")
            # Book text files allow 256 KiB. Sandbox RPCs allow 64 KB including JSON escaping.
            fits = (len(data) <= 262_144 if book
                    else len(json.dumps(text, ensure_ascii=False).encode()) <= 60_000)
            if fits:
                files = {f"{stem}.{extension}": text}
            else:
                size = 64_000 if book else 10_000
                files = {f"{stem}.part{i // size + 1}.txt": text[i:i + size] for i in range(0, len(text), size)}
            paths = list(files)
            preview = _search_preview(payload, paths) if name in {"web_search", "image_search"} else _fetch_preview(text, paths)
            if book:
                await asyncio.to_thread(_save_book, manager, session, files)
            else:
                if not manager.is_prepared(binding):
                    binding = await manager.prepare(session, binding)
                run = {**config, "configurable": {**values, "sandbox": binding}}
                for path, part in files.items():
                    await manager.filesystem(run, "write", path=path, content=part)
            receipt.artifact = {"web_preview": preview}
        except Exception as exc:
            # Never hide text or advertise an unreadable path when persistence fails.
            logger.warning("Keeping full %s result after preview failure (%s)", name, type(exc).__name__)
    return binding

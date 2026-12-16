"""分文件创作协议和有界整书快照；正式包继续使用共享章节契约。"""

import asyncio
import json
import math
import re
from functools import lru_cache
from importlib.resources import files
from typing import cast

from jsonschema import Draft202012Validator

from chapterflow.errors import UserFacingValueError
from chapterflow.livingbook.chapter_contract import _validator, validate_chapter
from chapterflow.livingbook.workspace import _DEVICES

MAX_FILE_BYTES = 262_144
MAX_BOOK_BYTES = 8 * 1024 * 1024
MAX_BOOK_FILES = 1000
MAX_ISSUES = 50
KEY = r"[a-z0-9][a-z0-9_-]{0,63}"


def source_path(path: str) -> str:
    return path.removeprefix("/workspace/")


def is_source_path(path: str) -> bool:
    path = source_path(path).casefold()
    return path == "work/book.json" or path.startswith("work/chapters/")


def _kind(path):
    if path == "work/book.json":
        return "book"
    match = re.fullmatch(rf"work/chapters/({KEY})/(chapter\.json|assessment\.json|components/({KEY})\.json)", path)
    if not match or any(p.upper() in _DEVICES for p in (match[1], match[3]) if p):
        return None
    return "component" if match[3] else "chapter" if match[2] == "chapter.json" else "assessment"


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _nonfinite(value):
    raise ValueError(f"Non-finite JSON number: {value}")


def parse_json(content):
    try:
        data = json.loads(content, object_pairs_hook=_pairs, parse_constant=_nonfinite)
    except RecursionError:
        raise ValueError("JSON nesting exceeds the source limit") from None
    pending = [(data, 0)]
    while pending:
        value, depth = pending.pop()
        if depth > 64:
            raise ValueError("JSON nesting exceeds 64 levels")
        if isinstance(value, str):
            value.encode("utf-8")
        elif isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Non-finite JSON number")
        elif isinstance(value, dict):
            pending.extend((key, depth + 1) for key in value)
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
    return data


@lru_cache(maxsize=4)
def _source_validator(kind):
    bundle = json.loads(files("chapterflow.livingbook").joinpath("chapter-source.schema.json").read_text(encoding="utf-8"))
    schema = {**bundle, "$ref": f"#/$defs/{kind}"}
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=_validator().format_checker)


def _issue(file, path, code, message):
    return {"file": file, "path": path, "code": code, "message": str(message)[:600]}


def validate_source(path: str, content: str) -> list[dict]:
    path = source_path(path)
    kind = _kind(path)
    if kind is None:
        return [_issue(path, "", "invalid_source_path", "Use the documented work/book.json or chapter source paths")]
    try:
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError("Source file exceeds 256 KiB")
        data = parse_json(content)
    except (ValueError, UnicodeError, TypeError) as error:
        return [_issue(path, "", "invalid_json", error)]
    issues = []
    for error in _source_validator(kind).iter_errors(data):
        issues.append(_issue(path, ".".join(map(str, error.absolute_path)), "invalid_source", error.message))
        if len(issues) >= MAX_ISSUES:
            return issues
    if not issues:
        references = data["chapters"] if kind == "book" else [data["root"]] if kind == "chapter" else data.get("children", []) if kind == "component" else []
        if any(value.upper() in _DEVICES for value in references):
            issues.append(_issue(path, "", "invalid_source_key", "Reserved device names are not source IDs"))
        if kind == "component":
            protected = cast(dict, _source_validator(kind).schema)["x-protected-assessment-props"]
            for name in protected:
                if name in data["props"]:
                    issues.append(_issue(path, f"props.{name}", "protected_assessment_data", "Keep answers in assessment.json"))
    return issues


def _chapter_issue(key, issue):
    path = issue["path"]
    prefix = f"work/chapters/{key}/"
    if path.startswith("render_spec.elements."):
        element, _, field = path.removeprefix("render_spec.elements.").partition(".")
        return _issue(prefix + f"components/{element}.json", field, issue["code"], issue["message"])
    if path.startswith("assessment"):
        return _issue(prefix + "assessment.json", path.removeprefix("assessment").lstrip("."), issue["code"], issue["message"])
    return _issue(prefix + "chapter.json", "root" if path == "render_spec.root" else path, issue["code"], issue["message"])


async def assemble_book(manager, config) -> dict:
    session = (config or {}).get("configurable", {}).get("thread_id", "")
    book = manager.book(session)
    if book is None:
        raise UserFacingValueError("Book output requires a valid Livingbook session")

    async def filesystem(operation, path):
        return await manager.filesystem(config, operation, path="/workspace/" + path)

    return await assemble_book_sources(book.book_id, book._manifest()["title"], filesystem)


async def assemble_local_book(book) -> dict:
    async def filesystem(operation, path):
        if operation == "read":
            return await asyncio.to_thread(book.read, path)
        entries = await asyncio.to_thread(book.list_dir, path, limit=501)
        return {"entries": entries[:500], "truncated": len(entries) > 500}

    title = (await asyncio.to_thread(book._manifest))["title"]
    return await assemble_book_sources(book.book_id, title, filesystem)


async def assemble_book_sources(book_id, title, filesystem) -> dict:
    result = {"book_id": book_id, "title": title, "chapters": [], "issues": []}
    total_bytes, count = 0, 0

    async def read(path):
        nonlocal total_bytes, count
        if len(result["issues"]) >= MAX_ISSUES:
            return None
        count += 1
        if count > MAX_BOOK_FILES:
            result["issues"].append(_issue(path, "", "book_limit", "Book exceeds 1,000 source files"))
            return None
        try:
            reply = await filesystem("read", path)
            text = reply["content"]
            total_bytes += len(text.encode("utf-8"))
            if total_bytes > MAX_BOOK_BYTES:
                result["issues"].append(_issue(path, "", "book_limit", "Book exceeds 8 MiB"))
                return None
            issues = validate_source(path, text)
            result["issues"].extend(issues)
            return None if issues else parse_json(text)
        except (OSError, ValueError, UnicodeError) as error:
            result["issues"].append(_issue(path, "", "source_unavailable", error))
            return None

    index = await read("work/book.json")
    if index is None:
        return result
    for key in index["chapters"]:
        if total_bytes > MAX_BOOK_BYTES or count > MAX_BOOK_FILES or len(result["issues"]) >= MAX_ISSUES:
            break
        prefix = f"work/chapters/{key}/"
        metadata = await read(prefix + "chapter.json")
        assessment = await read(prefix + "assessment.json")
        elements = {}
        try:
            listing = await filesystem("list", prefix + "components")
            if listing.get("truncated"):
                result["issues"].append(_issue(prefix + "components", "", "book_limit", "Component directory listing is truncated"))
                continue
            for entry in listing["entries"]:
                name = entry["name"]
                if not name.endswith(".json"):
                    continue
                path = prefix + "components/" + name
                if entry["type"] != "file":
                    result["issues"].append(_issue(path, "", "invalid_source_path", "Components must be regular files"))
                    continue
                element = await read(path)
                if element is not None:
                    elements[name[:-5]] = element
        except (OSError, ValueError) as error:
            result["issues"].append(_issue(prefix + "components", "", "source_unavailable", error))
        if metadata is None or assessment is None:
            continue
        content = {name: value for name, value in metadata.items() if name != "root"}
        content.update(render_spec={"root": metadata["root"], "elements": elements}, assessment=assessment)
        issues = validate_chapter({**content, "chapter_id": "validation-only", "version": 1})
        result["issues"].extend(_chapter_issue(key, issue) for issue in issues)
        result["chapters"].append({"source_key": key, "content": content})
    result["issues"] = result["issues"][:MAX_ISSUES]
    return result

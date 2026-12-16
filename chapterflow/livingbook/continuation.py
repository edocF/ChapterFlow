"""Model context and scope checks for an explicit chapter continuation."""

import json
from xml.sax.saxutils import escape

from chapterflow.utils.helpers import truncate_with_notice


def _read_context_source(book, name):
    try:
        return book.read(name)["content"]
    except (OSError, UnicodeError, ValueError):
        return ""


def render_continuation_context(book, chapters, previous_package):
    """Freeze the material a new chapter needs from the validated working copy."""
    previous = chapters[-1]
    goal = _read_context_source(book, "goal.md")
    roadmap = _read_context_source(book, "roadmap.md")
    try:
        nodes = book.parse_roadmap(roadmap)
    except (OSError, UnicodeError, ValueError):
        nodes = []

    # Prefer a named match. Books without an explicit mapping use chapter order.
    start = next(
        (i for i, node in enumerate(nodes) if node["id"] == previous["source_key"] or node["title"] == previous["title"]),
        min(len(chapters) - 1, max(0, len(nodes) - 1)),
    )
    nearby = [{**node,
               "title": truncate_with_notice(node["title"], 300, "/workspace/roadmap.md"),
               "intent": truncate_with_notice(node["intent"], 600, "/workspace/roadmap.md"),
               "notes": node["notes"][:3]} for node in nodes[start:start + 2]]
    previous_source = f"/workspace/work/chapters/{previous['source_key']}/chapter.json"
    handoff = previous_package["handoff"]
    context = {
        "goal": truncate_with_notice(goal, 3_000, "/workspace/goal.md"),
        "roadmap_nodes_near_previous_chapter": nearby,
        "previous_chapter": {
            "title": truncate_with_notice(previous["title"], 300, previous_source),
            "version": previous["version"],
            "source": previous_source,
            "handoff": {key: truncate_with_notice(handoff[key], 800, previous_source)
                        for key in ("summary", "next_focus")},
        },
    }
    if roadmap and not nearby:
        context["roadmap_excerpt"] = truncate_with_notice(roadmap, 1_500, "/workspace/roadmap.md")
    return '<continuation_context source="program_data">\n' + escape(json.dumps(context, ensure_ascii=False)) + "\n</continuation_context>"


def _issue(file, code, message):
    return {"file": file, "path": "chapters", "code": code, "message": message}


async def validate_book_continuation(store, book_id, snapshot, base_chapters, *, appending=True):
    chapters = snapshot["chapters"]
    base_keys = [chapter["source_key"] for chapter in base_chapters]
    keys = [chapter["source_key"] for chapter in chapters]
    expected_count = len(base_keys) + int(appending)
    if keys[:len(base_keys)] != base_keys or len(keys) != expected_count or len(set(keys)) != len(keys):
        message = "Preserve the existing chapter order and append exactly one new key." if appending else "The working index must match the saved book."
        return [_issue("work/book.json", "append_scope", message)]
    issues = []
    for candidate, base in zip(chapters[:len(base_chapters)], base_chapters, strict=True):
        package = await store.get_chapter(book_id, base["chapter_id"], version=base["version"])
        if package is not None:
            expected = {key: value for key, value in package.items() if key not in {"chapter_id", "version"}}
            if json.dumps(candidate["content"], sort_keys=True) == json.dumps(expected, sort_keys=True):
                continue
        issues.append(_issue(f"work/chapters/{base['source_key']}/chapter.json", "existing_chapter_changed",
                             f"Restore the saved content and assessment of {base['source_key']} at version {base['version']}."))
    return issues

"""Run the shipped authoring examples against the real source/book contracts."""

import json
import re
from importlib.resources import files

import pytest

from chapterflow.livingbook.sources import assemble_book, validate_source
from chapterflow.livingbook.workspace import BookWorkspace, create_book
from tests.fakes.book_sources import SourceSandbox

SKILL = files("chapterflow").joinpath("skills/livingbook")


@pytest.mark.asyncio
async def test_authoring_examples_form_a_valid_interactive_book():
    guide = SKILL.joinpath("references/authoring.md").read_text(encoding="utf-8")
    documents = {}
    for block in re.finditer(r"```json\s*\n(.*?)\n```", guide, re.DOTALL):
        labels = re.findall(r"`?((?:work/[a-z0-9_./-]+|components/[a-z0-9_-]+\.json|assessment\.json))`?:", guide[:block.start()])
        assert labels, "Every JSON example needs a file label"
        path = labels[-1]
        if not path.startswith("work/"):
            path = "work/chapters/01/" + path
        text = block.group(1)
        assert validate_source(path, text) == [], path
        documents["/workspace/" + path] = json.loads(text)
    assert any(item.get("type") == "ChoiceQuestion" for item in documents.values())
    sandbox = SourceSandbox(documents)
    snapshot = await assemble_book(sandbox, sandbox.config())
    assert snapshot["issues"] == []
    assert snapshot["chapters"][0]["content"]["assessment"]["q1"]["explanation"]


def test_skill_references_are_shipped_and_resolve_inside_the_skill():
    pending, visited = ["SKILL.md"], set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        content = SKILL.joinpath(name).read_text(encoding="utf-8")
        assert content.strip()
        for target in re.findall(r"\[[^\]]+\]\(([^)]+\.md)\)", content):
            assert ":" not in target and not target.startswith("/") and ".." not in target.split("/")
            parent = name.rpartition("/")[0]
            pending.append(f"{parent}/{target}" if parent else target)


def test_learning_roadmap_example_links_existing_notes(tmp_path):
    guide = SKILL.joinpath("references/learning.md").read_text(encoding="utf-8")
    match = re.search(r"```markdown\n(.*?)\n```", guide, re.DOTALL)
    assert match is not None
    created = create_book(tmp_path, title="异步", goal="理解异步")
    book = BookWorkspace(tmp_path, created["book_id"])
    book.write("notes/async.md", "理解调度，取消有待进一步确认。", expected_revision=None)
    before = book.read("roadmap.md")
    book.write("roadmap.md", match.group(1), expected_revision=before["revision"])
    nodes = book.view()["nodes"]
    assert [node["id"] for node in nodes] == ["event-loop", "cancellation"]
    assert all(node["notes"] == ["notes/async.md"] for node in nodes)

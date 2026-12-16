import json

import pytest

from chapterflow.livingbook.chapter_contract import validate_chapter
from chapterflow.livingbook.sources import assemble_book, validate_source
from tests.fakes.book_sources import SourceSandbox, documents


def test_each_valid_source_can_be_written_before_other_files_exist():
    for path, data in documents().items():
        assert validate_source(path, json.dumps(data)) == [], path
    assert validate_source("work/chapters/01/components/root.json", json.dumps({"type": "ChapterRoot", "props": {}, "children": ["not-created-yet"]})) == []


@pytest.mark.parametrize("path,content", [
    ("work/book.json", '{"chapters":["01","01"]}'),
    ("work/book.json", '{"chapters":[]}'),
    ("work/book.json", '{"chapters":["con"]}'),
    ("work/book.json", '{"chapters":["../other"]}'),
    ("work/chapters/01/components/a.json", '{"type":"RichText","props":{"content":3}}'),
    ("work/chapters/01/components/a.json", '{"type":"Unknown","props":{}}'),
    ("work/chapters/01/components/a.json", '{"type":"ChapterRoot","props":{"correct_answer":"a"}}'),
    ("work/chapters/01/components/a.json", '{"type":"ChapterRoot","type":"RichText","props":{}}'),
    ("work/book.json", '{"chapters":[NaN]}'),
    ("work/chapters/01/components/a.json", '{"type":"ChapterRoot","props":{},"children":["../a"]}'),
    ("work/chapters/01/unknown.json", '{}'),
])
def test_invalid_sources_return_file_and_field_diagnostics(path, content):
    issues = validate_source(path, content)
    assert issues
    assert all(set(issue) == {"file", "path", "code", "message"} for issue in issues)


@pytest.mark.asyncio
async def test_assembly_produces_existing_chapter_contract():
    sandbox = SourceSandbox()
    result = await assemble_book(sandbox, sandbox.config())
    assert result["issues"] == []
    assert result["title"] == "学习异步"
    chapter = result["chapters"][0]
    assert chapter["source_key"] == "01"
    assert validate_chapter({**chapter["content"], "chapter_id": "server-id", "version": 1}) == []
    assert "chapter_id" not in chapter["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["missing", "cycle", "orphan", "assessment", "truncated"])
async def test_final_assembly_rejects_incomplete_or_invalid_books(fault):
    data = documents()
    prefix = "/workspace/work/chapters/01/"
    if fault == "missing":
        del data[prefix + "components/explanation.json"]
    elif fault == "cycle":
        data[prefix + "components/explanation.json"]["children"] = ["root"]
    elif fault == "orphan":
        data[prefix + "components/extra.json"] = {"type": "ChapterRoot", "props": {}}
    elif fault == "assessment":
        data[prefix + "assessment.json"] = {"unknown": {"kind": "choice", "correct_option_ids": ["a"]}}
    sandbox = SourceSandbox(data)
    if fault == "truncated":
        original = sandbox.filesystem
        async def filesystem(config, operation, **args):
            reply = await original(config, operation, **args)
            if operation == "list":
                reply["truncated"] = True
            return reply
        sandbox.filesystem = filesystem
    result = await assemble_book(sandbox, sandbox.config())
    assert result["issues"]
    assert all(issue["file"].startswith("work/") for issue in result["issues"])


@pytest.mark.asyncio
@pytest.mark.parametrize("limit,value", [("MAX_BOOK_FILES", 3), ("MAX_BOOK_BYTES", 100)])
async def test_assembly_rejects_over_limit_without_saving_partial_book(monkeypatch, limit, value):
    monkeypatch.setattr("chapterflow.livingbook.sources." + limit, value)
    sandbox = SourceSandbox()
    result = await assemble_book(sandbox, sandbox.config())
    assert any(issue["code"] == "book_limit" for issue in result["issues"])


def test_oversized_source_file_is_rejected():
    assert validate_source("work/book.json", '{"chapters":["01"]}' + ' ' * 262_144)


@pytest.mark.parametrize("value", ['1e999', '"\\ud800"', '[' * 1200 + '0' + ']' * 1200], ids=["overflow", "surrogate", "depth"])
def test_nonfinite_surrogate_or_deep_json_is_a_file_validation_error(value):
    metadata = json.dumps(documents()["/workspace/work/chapters/01/chapter.json"], ensure_ascii=False)
    # Use a passthrough field so JSON validity, rather than an unknown field, is tested.
    candidate = metadata.replace('"summary": "理解基本调度"', '"extra":' + value + ',"summary":"理解基本调度"')
    assert value in candidate
    issues = validate_source("work/chapters/01/chapter.json", candidate)
    assert issues and issues[0]["code"] == "invalid_json"

import json
from pathlib import Path

import pytest

from chapterflow.livingbook.chapter_contract import validate_chapter

FIXTURES = Path(__file__).resolve().parents[2] / "contracts/fixtures/chapters"


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.json")), ids=lambda p: p.stem)
def test_shared_chapter_fixture(path):
    issues = validate_chapter(json.loads(path.read_text(encoding="utf-8")))
    assert (issues == []) == path.name.startswith("valid-"), issues
    assert all(set(issue) == {"path", "code", "message"} for issue in issues)


def test_validation_returns_specific_property_path():
    data = json.loads((FIXTURES / "invalid-props.json").read_text(encoding="utf-8"))
    assert any(issue["path"] == "render_spec.elements.intro.props.content" for issue in validate_chapter(data))

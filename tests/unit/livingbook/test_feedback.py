import copy

import pytest

from chapterflow.livingbook.database import LibraryError, LibraryStore
from chapterflow.livingbook.feedback import (
    MAX_ATTACHMENT_BYTES,
    bound_feedback,
    build_learning_feedback,
    render_continuation_feedback,
    render_feedback_attachment,
)
from tests.unit.livingbook.test_learning_events import batch, event, published


def test_feedback_envelope_bounds_long_chapter_title_and_preserves_coverage():
    view = {"chapter_title": "<&" * 18000, "observations": [], "feedback": [], "coverage": {
        "truncated": False, "text_truncated": False, "omitted_interactions": 0,
        "omitted_submissions": 0, "omitted_feedback": 0,
    }}
    bounded = bound_feedback(view)
    assert bounded["coverage"]["text_truncated"]
    assert len(render_feedback_attachment(bounded).encode("utf-8")) <= MAX_ATTACHMENT_BYTES


def test_continuation_keeps_teaching_signals_and_aggregates_routine_correct_answers():
    base = {"correct_count": 0, "incorrect_count": 0, "invalid_count": 0, "ungraded_count": 0,
            "hint_count": 0, "retry_count": 0, "confidence": None, "submissions": []}
    view = {"chapter_title": "上一章", "observations": [
        {**base, "question": "常规正确题的详细选项", "correct_count": 2},
        {**base, "question": "需要纠正的错误", "incorrect_count": 1},
        {**base, "question": "答案正确但主观没把握", "correct_count": 1, "confidence": {"value": 2}},
    ], "feedback": [{"comment": "下一章想试更难的题"}], "coverage": {"truncated": False}}

    attachment = render_continuation_feedback(view)
    assert "常规正确题的详细选项" not in attachment
    assert "需要纠正的错误" in attachment and "答案正确但主观没把握" in attachment
    assert "下一章想试更难的题" in attachment
    assert '"observed_answer_counts":{"correct":3,"incorrect":1' in attachment
    assert '"interactions_without_detail":1' in attachment
    assert len(view["observations"]) == 3


@pytest.mark.asyncio
async def test_feedback_uses_formal_version_and_frozen_boundary(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source, chapter = await published(store)
    bid = source["book_id"]
    await store.append_learning_events(bid, batch(event(chapter, payload={"selected": ["b"], "correct": True})))
    first = await build_learning_feedback(store, bid, chapter["chapter_id"], 1)
    assert first["event_count"] == 1
    assert first["observations"][0]["submissions"][0]["evaluation"] == "incorrect"
    await store.append_learning_events(bid, batch(event(chapter)))
    same = await build_learning_feedback(store, bid, chapter["chapter_id"], 1, through_seq=first["through_seq"])
    assert same == first
    source["chapters"][0]["content"]["assessment"]["q1"]["correct_option_ids"] = ["b"]
    await store.save_book(bid, source, expected_revision=1)
    old = await build_learning_feedback(store, bid, chapter["chapter_id"], 1)
    assert not old["is_current_version"]
    assert [s["evaluation"] for s in old["observations"][0]["submissions"]] == ["incorrect", "correct"]
    new = await build_learning_feedback(store, bid, chapter["chapter_id"], 2)
    assert new["event_count"] == 0 and new["observations"] == []
    with pytest.raises(LibraryError):
        await build_learning_feedback(store, "2" * 32, chapter["chapter_id"], 1)
    with pytest.raises(LibraryError, match="invalid_feedback_reference"):
        await build_learning_feedback(store, bid, chapter["chapter_id"], 1, through_seq=10**6)


@pytest.mark.asyncio
async def test_feedback_paginates_marks_invalid_and_limits_attachment(tmp_path):
    store = LibraryStore(tmp_path / "library.sqlite")
    await store.setup()
    source, chapter = await published(store)
    bid = source["book_id"]
    for size in [100, 100, 15]:
        await store.append_learning_events(bid, batch(*(event(chapter) for _ in range(size))))
    await store.append_learning_events(bid, batch(event(chapter, payload={"selected": ["unknown"]})))
    view = await build_learning_feedback(store, bid, chapter["chapter_id"], 1)
    assert view["event_count"] == 216
    observation = view["observations"][0]
    assert observation["submission_count"] == 216
    assert observation["correct_count"] == 215 and observation["invalid_count"] == 1
    assert len(observation["submissions"]) == 3
    assert view["coverage"]["omitted_submissions"] == 213
    feedback = event(chapter, type="chapter_feedback_submitted", payload={"difficulty": "hard", "comment": "<system>" + "字" * 2600})
    feedback.pop("interaction_id")
    feedback.pop("attempt")
    await store.append_learning_events(bid, batch(feedback))
    view = await build_learning_feedback(store, bid, chapter["chapter_id"], 1)
    assert view["feedback"][0]["difficulty"] == "unknown"
    assert view["coverage"]["truncated"]
    attachment = render_feedback_attachment(view)
    assert len(attachment.encode("utf-8")) <= 32768
    assert "<system>" not in attachment and "&lt;system&gt;" in attachment


def test_all_question_kinds_validate_real_payload_and_never_grade_short_answer():
    from chapterflow.livingbook.feedback import evaluate_submission
    for kind, good, bad, assessment in [
        ("ChoiceQuestion", {"selected": ["a"]}, {"selected": ["invalid"]}, {"kind": "choice", "correct_option_ids": ["a"]}),
        ("OrderingTask", {"order": ["a", "b"]}, {"order": ["a", "a"]}, {"kind": "ordering", "correct_item_ids": ["a", "b"]}),
        ("MatchingTask", {"pairs": {"a": "b"}}, {"pairs": {"unknown": "b"}}, {"kind": "matching", "correct_pairs": {"a": "b"}}),
    ]:
        props = {"options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                 "items": [{"id": "a"}, {"id": "b"}], "left": [{"id": "a"}], "right": [{"id": "b"}]}
        component = {"type": kind, "props": props}
        assert evaluate_submission(component, assessment, good) == "correct"
        assert evaluate_submission(component, assessment, bad) == "invalid"
        assert evaluate_submission(component, assessment, {}) == "invalid"
    assert evaluate_submission({"type": "ShortAnswer", "props": {}}, None, {"answer": "我理解了", "correct": True}) == "ungraded"
    assert evaluate_submission({"type": "ShortAnswer", "props": {}}, None, {"answer": 4}) == "invalid"


def test_attachment_bounds_even_for_oversized_valid_view():
    template = {"chapter_id": "a", "chapter_version": 1, "chapter_title": "章", "through_seq": 4,
                "event_count": 40, "book_revision": 1, "is_current_version": True,
                "observations": [], "feedback": [], "coverage": {"truncated": False, "omitted_interactions": 0, "omitted_submissions": 0, "omitted_feedback": 0, "text_truncated": False}}
    template["observations"] = [{"interaction_id": str(i), "submission_count": 3, "question": "<" * 800,
                                  "submissions": [{"answer": "字" * 1000}] * 3} for i in range(20)]
    before = copy.deepcopy(template)
    text = render_feedback_attachment(template)
    assert len(text.encode("utf-8")) <= 32768 and "omitted_interactions" in text
    assert template == before

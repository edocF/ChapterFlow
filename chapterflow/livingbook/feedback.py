"""指定正式章节的事实视图；教学判断留给 Agent。"""

import copy
import json
from collections import deque
from xml.sax.saxutils import escape

MAX_ATTACHMENT_BYTES = 32768
MAX_CONTINUATION_FEEDBACK_BYTES = 8192


def evaluate_submission(component, assessment, payload):
    if not isinstance(payload, dict):
        return "invalid"
    kind, props = component["type"], component.get("props", {})
    if kind == "ShortAnswer":
        return "ungraded" if isinstance(payload.get("answer"), str) and payload["answer"].strip() else "invalid"
    if not assessment:
        return "ungraded"
    if kind in {"ChoiceQuestion", "OrderingTask"}:
        name = "selected" if kind == "ChoiceQuestion" else "order"
        answer = payload.get(name)
        options = props.get("options" if kind == "ChoiceQuestion" else "items", [])
        ids = {o["id"] for o in options}
        if not isinstance(answer, list) or not answer or any(not isinstance(i, str) or i not in ids for i in answer) or len(set(answer)) != len(answer):
            return "invalid"
        if kind == "ChoiceQuestion":
            if props.get("selection", "single") == "single" and len(answer) != 1:
                return "invalid"
            correct = set(answer) == set(assessment["correct_option_ids"])
        else:
            if set(answer) != ids:
                return "invalid"
            correct = answer == assessment["correct_item_ids"]
    elif kind == "MatchingTask":
        answer = payload.get("pairs")
        left, right = {i["id"] for i in props["left"]}, {i["id"] for i in props["right"]}
        if not isinstance(answer, dict) or set(answer) != left or any(not isinstance(i, str) or i not in right for i in answer.values()):
            return "invalid"
        correct = answer == assessment["correct_pairs"]
    else:
        return "ungraded"
    return "correct" if correct else "incorrect"


def _clip(value, limit, coverage):
    if isinstance(value, str):
        if len(value) > limit:
            coverage.update(text_truncated=True, truncated=True)
            suffix = "…[省略]"
            return value[:limit - len(suffix)] + suffix
        return value
    if isinstance(value, list):
        return [_clip(v, limit, coverage) for v in value]
    if isinstance(value, dict):
        return {k: _clip(v, limit, coverage) for k, v in value.items()}
    return value


async def build_learning_feedback(store, book_id, chapter_id, version, *, through_seq=None):
    page = await store.read_chapter_events(book_id, chapter_id, version, through_seq=through_seq)
    chapter = page["chapter"]
    coverage = {"truncated": False, "text_truncated": False, "omitted_interactions": 0, "omitted_submissions": 0, "omitted_feedback": 0}
    result = {"chapter_id": chapter_id, "chapter_version": version, "chapter_title": chapter["title"],
              "through_seq": page["through_seq"], "book_revision": page["book_revision"], "is_current_version": page["is_current_version"],
              "event_count": 0, "invalid_event_count": 0, "observations": [], "feedback": [], "coverage": coverage}
    components = {c["props"]["interaction_id"]: c for c in chapter["render_spec"]["elements"].values()
                  if c.get("type") not in {"Hint", "SynthesisTask"} and "interaction_id" in c.get("props", {})}
    grouped, feedback = {}, deque(maxlen=5)
    feedback_count = 0
    while True:
        for event in page["events"]:
            result["event_count"] += 1
            payload = event.get("payload")
            if not isinstance(payload, dict):
                result["invalid_event_count"] += 1
                continue
            if event["type"] == "chapter_feedback_submitted":
                difficulty = payload.get("difficulty")
                comment = payload.get("comment", "")
                if not isinstance(comment, str):
                    result["invalid_event_count"] += 1
                    continue
                feedback_count += 1
                feedback.append({"event_id": event["event_id"], "seq": event["seq"],
                                 "difficulty": difficulty if difficulty in ("too_easy", "just_right", "too_hard") else "unknown",
                                 "original_difficulty": _clip(difficulty, 1000, coverage), "comment": _clip(comment, 1000, coverage)})
                continue
            iid = event.get("interaction_id")
            component = components.get(iid)
            if component is None:
                if iid:
                    result["invalid_event_count"] += 1
                continue
            if iid not in grouped:
                grouped[iid] = {"interaction_id": iid, "question": _clip(component["props"].get("prompt", ""), 800, coverage),
                                "choices": _clip({k: component["props"][k] for k in ("options", "items", "left", "right") if k in component["props"]}, 800, coverage),
                                "kind": component["type"], "submission_count": 0, "correct_count": 0, "incorrect_count": 0,
                                "invalid_count": 0, "ungraded_count": 0, "hint_count": 0, "retry_count": 0, "confidence": None,
                                "submissions": deque(maxlen=3), "last_seq": 0}
            row = grouped[iid]
            if event["type"] == "hint_opened":
                row["hint_count"] += 1
            elif event["type"] == "retry_started":
                row["retry_count"] += 1
            elif event["type"] == "confidence_submitted":
                row["confidence"] = _clip(payload, 1000, coverage)
            elif event["type"] == "answer_submitted":
                evaluation = evaluate_submission(component, chapter["assessment"].get(iid), payload)
                row["submission_count"] += 1
                row[evaluation + "_count"] += 1
                row["last_seq"] = event["seq"]
                # Keep submitted values only; do not repeat a client's alleged grade.
                answer = {k: payload[k] for k in ("selected", "order", "pairs", "answer", "hint_used") if k in payload}
                row["submissions"].append({"event_id": event["event_id"], "seq": event["seq"], "attempt": event["attempt"],
                                           "answer": _clip(answer, 1000, coverage), "evaluation": evaluation})
        if not page["has_more"]:
            break
        page = await store.read_chapter_events(book_id, chapter_id, version, after=page["next_after"], through_seq=result["through_seq"])
    rows = sorted(grouped.values(), key=lambda r: r["last_seq"], reverse=True)
    selected = rows[:20]
    result["observations"] = [{**r, "submissions": list(r["submissions"])} for r in selected]
    result["feedback"] = list(feedback)
    coverage["omitted_interactions"] = max(0, len(rows) - len(selected))
    coverage["omitted_submissions"] = sum(r["submission_count"] for r in rows) - sum(len(r["submissions"]) for r in selected)
    coverage["omitted_feedback"] = max(0, feedback_count - len(feedback))
    coverage["truncated"] = coverage["truncated"] or any(coverage[k] for k in ("omitted_interactions", "omitted_submissions", "omitted_feedback"))
    return bound_feedback(result)


def _render(view):
    return '<learning_feedback source="program_data">\n' + escape(json.dumps(view, ensure_ascii=False, allow_nan=False, separators=(",", ":"))) + "\n</learning_feedback>"


def bound_feedback(view, *, max_bytes=MAX_ATTACHMENT_BYTES):
    result = copy.deepcopy(view)
    result["chapter_title"] = _clip(result["chapter_title"], 800, result["coverage"])
    while len(_render(result).encode("utf-8")) > max_bytes:
        coverage = result["coverage"]
        coverage["truncated"] = True
        if result["observations"]:
            row = result["observations"].pop()
            coverage["omitted_interactions"] += 1
            coverage["omitted_submissions"] += len(row.get("submissions", []))
        elif result["feedback"]:
            result["feedback"].pop(0)
            coverage["omitted_feedback"] += 1
        else:
            raise ValueError("Feedback envelope exceeds attachment limit")
    return result


def render_feedback_attachment(view):
    return _render(bound_feedback(view))


def render_continuation_feedback(view):
    """Detail the observations that can change teaching in the next chapter."""
    rows = view["observations"]
    detailed = [row for row in rows if (
        row["incorrect_count"] or row["ungraded_count"] or row["hint_count"] or row["retry_count"]
        or (row["confidence"] or {}).get("value") in (1, 2)
    )]
    # Preserve the overall signal from routine correct answers without replaying their choices.
    outcomes = {outcome: sum(row[f"{outcome}_count"] for row in rows)
                for outcome in ("correct", "incorrect", "ungraded", "invalid")}
    selected = {**view, "observations": detailed, "observed_answer_counts": outcomes, "coverage": {
        **view["coverage"], "interactions_without_detail": len(rows) - len(detailed),
    }}
    return _render(bound_feedback(selected, max_bytes=MAX_CONTINUATION_FEEDBACK_BYTES))

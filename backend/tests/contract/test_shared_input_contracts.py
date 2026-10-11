import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from chapterflow.api.schemas.learning_events import LearningEventBatchRequest
from chapterflow.api.schemas.learning_tasks import (
    LearningTaskResponse,
    StartLearningTaskRequest,
)
from chapterflow.api.schemas.messages import UserMessageRequest
from chapterflow.domain.enums import TaskStatus

CONTRACTS_DIR = Path(__file__).parents[3] / "contracts"

START_TASK = {
    "input_id": "90866c6b-bbf5-47c7-9f69-4fb737f394ef",
    "topic": "Python 异步编程",
    "learning_goal": "能够理解事件循环，并独立编写一个异步爬虫",
    "learner_message": "我会 Python 基础，但没有使用过 async 和 await",
}

USER_MESSAGE = {
    "message_id": "msg_user_01",
    "reply_to_message_id": "msg_agent_01",
    "content": "我理解协程，但不清楚事件循环如何调度。",
}

INTERACTION_EVENT_BATCH = {
    "input_id": "50f0814c-ddd7-47c8-884a-871ce1b04ed5",
    "events": [
        {
            "event_id": "event_456",
            "occurred_at": "2026-10-01T14:30:00Z",
            "type": "answer_submitted",
            "chapter_id": "chapter_01",
            "chapter_version": 1,
            "interaction_id": "question_03",
            "attempt": 2,
            "payload": {"answer": "option_b"},
        }
    ],
}

CHAPTER_EVENT_BATCH = {
    "input_id": "79b168a4-5d73-4fef-a2fe-4eef2822532e",
    "events": [
        {
            "event_id": "event_789",
            "occurred_at": "2026-10-01T14:50:00Z",
            "type": "chapter_completed",
            "chapter_id": "chapter_01",
            "chapter_version": 1,
            "payload": {},
        }
    ],
}


def load_validator(filename: str) -> Draft202012Validator:
    schema = json.loads((CONTRACTS_DIR / filename).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


@pytest.mark.parametrize(
    ("schema_file", "model", "payload"),
    [
        ("start-learning-task.schema.json", StartLearningTaskRequest, START_TASK),
        ("user-message.schema.json", UserMessageRequest, USER_MESSAGE),
        ("learning-event.schema.json", LearningEventBatchRequest, INTERACTION_EVENT_BATCH),
        ("learning-event.schema.json", LearningEventBatchRequest, CHAPTER_EVENT_BATCH),
    ],
)
def test_json_schema_and_python_model_accept_the_same_valid_payload(
    schema_file: str,
    model: type[BaseModel],
    payload: dict[str, Any],
) -> None:
    load_validator(schema_file).validate(payload)
    parsed = model.model_validate(payload)

    assert parsed.model_dump(mode="json", exclude_none=True) == payload


@pytest.mark.parametrize(
    ("mutate", "model"),
    [
        (
            lambda payload: payload["events"][0].update(
                {"learning_task_id": "must-come-from-url"}
            ),
            LearningEventBatchRequest,
        ),
        (
            lambda payload: payload["events"][0].update({"type": "answer_evaluated"}),
            LearningEventBatchRequest,
        ),
        (
            lambda payload: payload["events"][0].update(
                {"interaction_id": "not-allowed", "attempt": 1}
            ),
            LearningEventBatchRequest,
        ),
    ],
)
def test_event_contract_rejects_ambiguous_or_server_owned_fields(
    mutate: Any,
    model: type[BaseModel],
) -> None:
    payload = copy.deepcopy(CHAPTER_EVENT_BATCH)
    mutate(payload)

    with pytest.raises(JsonSchemaValidationError):
        load_validator("learning-event.schema.json").validate(payload)
    with pytest.raises(PydanticValidationError):
        model.model_validate(payload)


def test_user_message_rejects_the_removed_diagnostic_answer_envelope() -> None:
    payload = {**USER_MESSAGE, "type": "diagnostic_answer"}

    with pytest.raises(JsonSchemaValidationError):
        load_validator("user-message.schema.json").validate(payload)
    with pytest.raises(PydanticValidationError):
        UserMessageRequest.model_validate(payload)


def test_learning_task_response_reads_orm_attributes_without_persistence_fields() -> None:
    task = SimpleNamespace(
        task_id=UUID("90866c6b-bbf5-47c7-9f69-4fb737f394ef"),
        topic="Python 异步编程",
        learning_goal="能够理解事件循环，并独立编写一个异步爬虫",
        status=TaskStatus.CREATED,
        version=3,
        active_run_id=UUID("50f0814c-ddd7-47c8-884a-871ce1b04ed5"),
        created_at="2026-10-01T14:30:00Z",
        updated_at="2026-10-01T14:50:00Z",
    )

    response = LearningTaskResponse.model_validate(task)

    assert response.task_id == task.task_id
    assert response.status is TaskStatus.CREATED
    assert "active_run_id" not in response.model_dump()

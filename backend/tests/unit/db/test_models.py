from sqlalchemy import inspect

from chapterflow.db.base import SCHEMA_NAME, Base
from chapterflow.db.models.learner_states import EvidenceBatch, LearnerStateSnapshot
from chapterflow.db.models.learning_events import LearningEvent, LearningEventBatch
from chapterflow.db.models.learning_tasks import LearningTask, TaskIntake
from chapterflow.db.models.messages import UserMessage
from chapterflow.db.models.roadmaps import RoadmapVersion
from chapterflow.persistence import models as legacy_models


def test_database_models_register_the_existing_tables_on_one_metadata() -> None:
    expected_tables = {
        "learning_tasks",
        "task_intakes",
        "user_messages",
        "learning_event_batches",
        "learning_events",
        "learner_states",
        "evidence_batches",
        "roadmap_versions",
    }

    assert {table.name for table in Base.metadata.tables.values()} == expected_tables
    assert {table.schema for table in Base.metadata.tables.values()} == {SCHEMA_NAME}


def test_database_model_names_express_entities_instead_of_storage_rows() -> None:
    models = (
        LearningTask,
        TaskIntake,
        UserMessage,
        LearningEventBatch,
        LearningEvent,
        LearnerStateSnapshot,
        EvidenceBatch,
        RoadmapVersion,
    )

    assert all(not model.__name__.endswith("Row") for model in models)
    assert [inspect(model).local_table.name for model in models] == [
        "learning_tasks",
        "task_intakes",
        "user_messages",
        "learning_event_batches",
        "learning_events",
        "learner_states",
        "evidence_batches",
        "roadmap_versions",
    ]


def test_legacy_repository_uses_the_same_mappings_during_migration() -> None:
    assert legacy_models.Base is Base
    assert legacy_models.LearningTaskRow is LearningTask
    assert legacy_models.TaskIntakeRow is TaskIntake
    assert legacy_models.UserMessageRow is UserMessage
    assert legacy_models.LearningEventBatchRow is LearningEventBatch
    assert legacy_models.LearningEventRow is LearningEvent
    assert legacy_models.LearnerStateRow is LearnerStateSnapshot
    assert legacy_models.EvidenceBatchRow is EvidenceBatch
    assert legacy_models.RoadmapVersionRow is RoadmapVersion

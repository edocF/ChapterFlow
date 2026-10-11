from chapterflow.api.schemas.learning_events import (
    ChapterLearningEvent,
    ChapterLearningEventType,
    InteractionLearningEvent,
    InteractionLearningEventType,
    LearningEvent,
    LearningEventBatchRequest,
)

LearningEventBatchInput = LearningEventBatchRequest

__all__ = [
    "ChapterLearningEvent",
    "ChapterLearningEventType",
    "InteractionLearningEvent",
    "InteractionLearningEventType",
    "LearningEvent",
    "LearningEventBatchInput",
]

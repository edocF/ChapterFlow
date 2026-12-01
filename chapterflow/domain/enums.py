from enum import StrEnum


class MasteryStatus(StrEnum):
    UNKNOWN = "unknown"
    DEVELOPING = "developing"
    MASTERED = "mastered"


class ContentStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class TaskStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    WAITING = "waiting"
    PLANNING_READY = "planning_ready"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"

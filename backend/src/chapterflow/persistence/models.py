from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA_NAME = "chapterflow"


class Base(DeclarativeBase):
    pass


class LearningTaskRow(Base):
    __tablename__ = "learning_tasks"
    __table_args__ = {"schema": SCHEMA_NAME}

    task_id: Mapped[UUID] = mapped_column(primary_key=True)
    topic: Mapped[str] = mapped_column(String(200))
    learning_goal: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer)
    active_run_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaskIntakeRow(Base):
    __tablename__ = "task_intakes"
    __table_args__ = {"schema": SCHEMA_NAME}

    input_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learning_tasks.task_id", ondelete="CASCADE"),
        unique=True,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UserMessageRow(Base):
    __tablename__ = "user_messages"
    __table_args__ = (
        Index("ix_user_messages_task_id", "task_id"),
        {"schema": SCHEMA_NAME},
    )

    message_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learning_tasks.task_id", ondelete="CASCADE"),
    )
    reply_to_message_id: Mapped[str | None] = mapped_column(String(128))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LearningEventBatchRow(Base):
    __tablename__ = "learning_event_batches"
    __table_args__ = (
        Index("ix_learning_event_batches_task_id", "task_id"),
        {"schema": SCHEMA_NAME},
    )

    input_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learning_tasks.task_id", ondelete="CASCADE"),
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LearningEventRow(Base):
    __tablename__ = "learning_events"
    __table_args__ = (
        Index("ix_learning_events_task_id", "task_id"),
        {"schema": SCHEMA_NAME},
    )

    event_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    batch_input_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learning_event_batches.input_id", ondelete="CASCADE")
    )
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learning_tasks.task_id", ondelete="CASCADE"),
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    event_type: Mapped[str] = mapped_column(String(64))
    chapter_id: Mapped[str] = mapped_column(String(128))
    chapter_version: Mapped[int] = mapped_column(Integer)
    interaction_id: Mapped[str | None] = mapped_column(String(128))
    attempt: Mapped[int | None] = mapped_column(Integer)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LearnerStateRow(Base):
    __tablename__ = "learner_states"
    __table_args__ = (
        Index("ix_learner_states_task_id", "task_id"),
        UniqueConstraint("task_id", "version", name="uq_learner_states_task_version"),
        {"schema": SCHEMA_NAME},
    )

    record_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learning_tasks.task_id", ondelete="CASCADE"),
    )
    version: Mapped[int] = mapped_column(Integer)
    summary_markdown: Mapped[str] = mapped_column(Text)
    competencies: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EvidenceBatchRow(Base):
    __tablename__ = "evidence_batches"
    __table_args__ = (
        Index("ix_evidence_batches_task_id", "task_id"),
        {"schema": SCHEMA_NAME},
    )

    record_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learning_tasks.task_id", ondelete="CASCADE"),
    )
    learner_state_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learner_states.record_id", ondelete="CASCADE"),
        unique=True,
    )
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RoadmapVersionRow(Base):
    __tablename__ = "roadmap_versions"
    __table_args__ = (
        Index("ix_roadmap_versions_task_id", "task_id"),
        UniqueConstraint("task_id", "version", name="uq_roadmaps_task_version"),
        {"schema": SCHEMA_NAME},
    )

    record_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA_NAME}.learning_tasks.task_id", ondelete="CASCADE"),
    )
    version: Mapped[int] = mapped_column(Integer)
    learning_goal: Mapped[str] = mapped_column(Text)
    nodes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


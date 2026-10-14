from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from chapterflow.db.base import SCHEMA_NAME, Base


class LearnerStateSnapshot(Base):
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


class EvidenceBatch(Base):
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

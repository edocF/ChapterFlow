from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from chapterflow.db.base import SCHEMA_NAME, Base


class RoadmapVersion(Base):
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

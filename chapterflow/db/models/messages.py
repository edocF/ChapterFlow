from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from chapterflow.db.base import SCHEMA_NAME, Base


class UserMessage(Base):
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

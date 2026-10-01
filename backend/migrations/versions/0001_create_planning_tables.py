"""Create ChapterFlow planning product tables."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "chapterflow"


def upgrade() -> None:
    op.execute(sa.schema.CreateSchema(SCHEMA, if_not_exists=True))
    op.create_table(
        "learning_tasks",
        sa.Column("task_id", sa.Uuid(), primary_key=True),
        sa.Column("topic", sa.String(200), nullable=False),
        sa.Column("learning_goal", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("active_run_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )
    op.create_table(
        "task_intakes",
        sa.Column("input_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learning_tasks.task_id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )
    op.create_table(
        "user_messages",
        sa.Column("message_id", sa.String(128), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learning_tasks.task_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("reply_to_message_id", sa.String(128), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )
    op.create_index("ix_user_messages_task_id", "user_messages", ["task_id"], schema=SCHEMA)
    op.create_table(
        "learning_event_batches",
        sa.Column("input_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learning_tasks.task_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_learning_event_batches_task_id",
        "learning_event_batches",
        ["task_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "learning_events",
        sa.Column("event_id", sa.String(128), primary_key=True),
        sa.Column(
            "batch_input_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learning_event_batches.input_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learning_tasks.task_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("chapter_id", sa.String(128), nullable=False),
        sa.Column("chapter_version", sa.Integer(), nullable=False),
        sa.Column("interaction_id", sa.String(128), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=True),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )
    op.create_index("ix_learning_events_task_id", "learning_events", ["task_id"], schema=SCHEMA)
    op.create_table(
        "learner_states",
        sa.Column("record_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learning_tasks.task_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("summary_markdown", sa.Text(), nullable=False),
        sa.Column("competencies", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("task_id", "version", name="uq_learner_states_task_version"),
        schema=SCHEMA,
    )
    op.create_index("ix_learner_states_task_id", "learner_states", ["task_id"], schema=SCHEMA)
    op.create_table(
        "evidence_batches",
        sa.Column("record_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learning_tasks.task_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "learner_state_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learner_states.record_id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )
    op.create_index("ix_evidence_batches_task_id", "evidence_batches", ["task_id"], schema=SCHEMA)
    op.create_table(
        "roadmap_versions",
        sa.Column("record_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.learning_tasks.task_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("learning_goal", sa.Text(), nullable=False),
        sa.Column("nodes", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("task_id", "version", name="uq_roadmaps_task_version"),
        schema=SCHEMA,
    )
    op.create_index("ix_roadmap_versions_task_id", "roadmap_versions", ["task_id"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("roadmap_versions", schema=SCHEMA)
    op.drop_table("evidence_batches", schema=SCHEMA)
    op.drop_table("learner_states", schema=SCHEMA)
    op.drop_table("learning_events", schema=SCHEMA)
    op.drop_table("learning_event_batches", schema=SCHEMA)
    op.drop_table("user_messages", schema=SCHEMA)
    op.drop_table("task_intakes", schema=SCHEMA)
    op.drop_table("learning_tasks", schema=SCHEMA)

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg import AsyncConnection, OperationalError, sql

from chapterflow.config import Settings
from chapterflow.db.base import Base
from chapterflow.db.checkpoint import CheckpointProvider
from chapterflow.db.models import LearningTask
from chapterflow.main import create_app

TEST_DATABASE_URL = os.getenv(
    "CHAPTERFLOW_TEST_DATABASE_URL",
    "postgresql+psycopg://postgres:123456@localhost:5432/mydb",
)
CHECKPOINT_DATABASE_URL = TEST_DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1)


@pytest_asyncio.fixture
async def checkpoint_schema() -> AsyncIterator[str]:
    # Each test owns exactly this schema, never the configured product schema.
    schema = f"chapterflow_checkpoints_test_{uuid4().hex}"
    async with await AsyncConnection.connect(CHECKPOINT_DATABASE_URL, autocommit=True) as conn:
        await conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    try:
        yield schema
    finally:
        async with await AsyncConnection.connect(CHECKPOINT_DATABASE_URL, autocommit=True) as conn:
            await conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


class RecoveryState(TypedDict):
    prepared: bool
    answer: str


def build_recovery_graph(checkpointer: AsyncPostgresSaver):
    def prepare(state: RecoveryState) -> dict[str, bool]:
        return {"prepared": True}

    def ask(state: RecoveryState) -> dict[str, str]:
        return {"answer": interrupt("请解释事件循环。")}

    graph = StateGraph(RecoveryState)
    graph.add_node("prepare", prepare)
    graph.add_node("ask", ask)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "ask")
    graph.add_edge("ask", END)
    return graph.compile(checkpointer=checkpointer)


@pytest.mark.asyncio
async def test_interrupt_restores_after_rebuilding_provider_and_graph(
    checkpoint_schema: str,
) -> None:
    task_id = uuid4()
    config: RunnableConfig = {"configurable": {"thread_id": str(task_id)}, "run_id": uuid4()}
    first = CheckpointProvider(CHECKPOINT_DATABASE_URL, schema=checkpoint_schema)
    async with first.open() as saver:
        graph = build_recovery_graph(saver)
        result = await graph.ainvoke({"prepared": False, "answer": ""}, config)
        assert result["__interrupt__"][0].value == "请解释事件循环。"
        assert isinstance(saver.conn, AsyncConnection)
        first_connection = saver.conn
    assert first_connection.closed

    # Simulate a new process/run: new provider, connection, graph and run_id; same task_id.
    second = CheckpointProvider(CHECKPOINT_DATABASE_URL, schema=checkpoint_schema)
    resumed_config: RunnableConfig = {
        "configurable": {"thread_id": str(task_id)},
        "run_id": uuid4(),
    }
    async with second.open() as saver:
        graph = build_recovery_graph(saver)
        saved = await graph.aget_state(resumed_config)
        assert saved.values["prepared"] is True
        assert saved.next == ("ask",)
        result = await graph.ainvoke(Command(resume="事件循环调度就绪的协程。"), resumed_config)
        assert result["answer"] == "事件循环调度就绪的协程。"
        assert (await graph.aget_state(resumed_config)).next == ()
        other = await graph.aget_state({"configurable": {"thread_id": str(uuid4())}})
        assert other.values == {}


@pytest.mark.asyncio
async def test_app_lifespan_initializes_and_closes_its_checkpointer(
    checkpoint_schema: str,
) -> None:
    settings = Settings(
        database_url="postgresql+psycopg://invalid:invalid@127.0.0.1:1/unreachable",
        checkpoint_database_url=CHECKPOINT_DATABASE_URL,
        checkpoint_schema=checkpoint_schema,
        app_env="test",
        _env_file=None,
    )
    app = create_app(settings)
    assert not hasattr(app.state, "checkpointer")
    async with app.router.lifespan_context(app):
        saver = app.state.checkpointer
        assert isinstance(saver, AsyncPostgresSaver)
        assert isinstance(saver.conn, AsyncConnection)
        connection = saver.conn
        result = await (await connection.execute("SELECT current_schema() AS name")).fetchone()
        assert result is not None
        assert result["name"] == checkpoint_schema
    assert connection.closed
    assert not hasattr(app.state, "checkpointer")


@pytest.mark.asyncio
async def test_provider_closes_connection_when_the_caller_raises(checkpoint_schema: str) -> None:
    provider = CheckpointProvider(CHECKPOINT_DATABASE_URL, schema=checkpoint_schema)
    with pytest.raises(RuntimeError, match="caller failed"):
        async with provider.open() as saver:
            assert isinstance(saver.conn, AsyncConnection)
            connection = saver.conn
            raise RuntimeError("caller failed")
    assert connection.closed


@pytest.mark.asyncio
async def test_provider_closes_connection_if_checkpoint_setup_fails(
    checkpoint_schema: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connections = []

    async def fail_setup(saver: AsyncPostgresSaver) -> None:
        connections.append(saver.conn)
        raise RuntimeError("setup failed")

    # Keep the connection and schema operations real; fail only the library's setup step.
    monkeypatch.setattr(AsyncPostgresSaver, "setup", fail_setup)
    provider = CheckpointProvider(CHECKPOINT_DATABASE_URL, schema=checkpoint_schema)
    with pytest.raises(RuntimeError, match="setup failed"):
        async with provider.open():
            pytest.fail("A provider with failed setup must not be exposed")
    assert len(connections) == 1
    assert isinstance(connections[0], AsyncConnection)
    assert connections[0].closed


@pytest.mark.asyncio
async def test_app_startup_fails_if_checkpoint_database_is_unavailable() -> None:
    settings = Settings(
        database_url=TEST_DATABASE_URL,
        checkpoint_database_url="postgresql://invalid:invalid@127.0.0.1:1/unreachable?connect_timeout=1",
        app_env="test",
        _env_file=None,
    )
    app = create_app(settings)
    with pytest.raises(OperationalError):
        async with app.router.lifespan_context(app):
            pytest.fail("Application must not start without checkpoint persistence")
    assert not hasattr(app.state, "checkpointer")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ambient_database_url",
    [None, "postgresql+psycopg://invalid:invalid@127.0.0.1:1/unreachable?connect_timeout=1"],
)
async def test_checkpoint_tables_are_excluded_from_product_migrations(
    checkpoint_schema: str,
    monkeypatch: pytest.MonkeyPatch,
    ambient_database_url: str | None,
) -> None:
    if ambient_database_url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", ambient_database_url)
    provider = CheckpointProvider(CHECKPOINT_DATABASE_URL, schema=checkpoint_schema)
    async with provider.open() as saver:
        await saver.setup()
        assert isinstance(saver.conn, AsyncConnection)
        cursor = await saver.conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = %s",
            (checkpoint_schema,),
        )
        names = {row["tablename"] for row in await cursor.fetchall()}
        assert {
            "checkpoints",
            "checkpoint_migrations",
            "checkpoint_blobs",
            "checkpoint_writes",
        } <= names
        assert LearningTask.__table__.metadata is Base.metadata
        assert {table.schema for table in Base.metadata.tables.values()} == {"chapterflow"}
        config = Config(Path(__file__).parents[3] / "alembic.ini")
        config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
        # env.py prioritizes DATABASE_URL over the programmatic Alembic URL.
        monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
        await asyncio.to_thread(command.check, config)

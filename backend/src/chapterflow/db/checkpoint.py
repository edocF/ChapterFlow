import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection, sql
from psycopg.rows import DictRow, dict_row

from chapterflow.db.base import SCHEMA_NAME


class CheckpointProvider:
    """Own a native PostgreSQL connection and its LangGraph checkpoint tables."""

    def __init__(
        self,
        database_url: str,
        *,
        schema: str = "chapterflow_checkpoints",
    ) -> None:
        if (
            not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", schema)
            or schema in {SCHEMA_NAME, "public", "information_schema"}
            or schema.startswith("pg_")
        ):
            raise ValueError("checkpoint schema must be a separate, valid PostgreSQL schema")
        self._database_url = database_url
        self._schema = schema

    @asynccontextmanager
    async def open(self) -> AsyncGenerator[AsyncPostgresSaver, None]:
        async with await AsyncConnection[DictRow].connect(
            self._database_url,
            autocommit=True,
            prepare_threshold=0,
            row_factory=dict_row,
        ) as connection:
            await connection.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(self._schema))
            )
            await connection.execute(
                sql.SQL("SET search_path TO {}").format(sql.Identifier(self._schema))
            )
            saver = AsyncPostgresSaver(connection)
            await saver.setup()
            yield saver

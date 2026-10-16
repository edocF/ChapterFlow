from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from chapterflow.config import Settings
from chapterflow.db.checkpoint import CheckpointProvider


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the HTTP application without opening external connections."""

    resolved_settings = settings or Settings()  # type: ignore[call-arg]

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        provider = CheckpointProvider(
            resolved_settings.checkpoint_database_url,
            schema=resolved_settings.checkpoint_schema,
        )
        async with provider.open() as checkpointer:
            app.state.checkpointer = checkpointer
            try:
                yield
            finally:
                del app.state.checkpointer

    app = FastAPI(title="ChapterFlow Backend", version="0.1.0", lifespan=lifespan)
    app.state.settings = resolved_settings

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": "chapterflow-backend",
            "environment": resolved_settings.app_env,
        }

    return app

from fastapi import FastAPI

from chapterflow.config import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the HTTP application without opening external connections."""

    resolved_settings = settings or Settings()  # type: ignore[call-arg]
    app = FastAPI(title="ChapterFlow Backend", version="0.1.0")
    app.state.settings = resolved_settings

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": "chapterflow-backend",
            "environment": resolved_settings.app_env,
        }

    return app

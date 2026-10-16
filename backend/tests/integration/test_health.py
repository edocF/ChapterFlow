import pytest
from httpx import ASGITransport, AsyncClient

from chapterflow.config import Settings
from chapterflow.main import create_app


@pytest.mark.asyncio
async def test_health_reports_process_liveness_without_database_access() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://invalid:invalid@127.0.0.1:1/unreachable",
        checkpoint_database_url="postgresql://invalid:invalid@127.0.0.1:1/unreachable",
        app_env="test",
        _env_file=None,
    )

    # Exercise the liveness route separately from database startup in lifespan.
    transport = ASGITransport(app=create_app(settings))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "chapterflow-backend",
        "environment": "test",
    }

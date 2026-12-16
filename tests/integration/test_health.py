import pytest
from httpx import ASGITransport, AsyncClient

from chapterflow.api.app import create_app
from chapterflow.config import Settings
from chapterflow.config.schema import Config


@pytest.mark.asyncio
async def test_app_starts_and_reports_liveness_without_database_access(tmp_path) -> None:
    settings = Settings(
        database_url="postgresql+psycopg://invalid:invalid@127.0.0.1:1/unreachable",
        app_env="test",
        _env_file=None,
    )

    app = create_app(settings, config=Config(storage={"root": str(tmp_path)}, _env_file=None))
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "chapterflow",
        "environment": "test",
    }


@pytest.mark.asyncio
async def test_unconfigured_gateway_is_unavailable_without_connecting_services(tmp_path) -> None:
    settings = Settings(
        database_url="postgresql+psycopg://invalid@127.0.0.1:1/unreachable",
        app_env="test",
        _env_file=None,
    )
    app = create_app(settings, config=Config(storage={"root": str(tmp_path)}, _env_file=None))
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            assert (await client.get("/health/live")).status_code == 200
            assert (await client.get("/health")).status_code == 503
            assert (
                await client.post("/turns", json={"session_key": "test", "message": "hi"})
            ).status_code == 503

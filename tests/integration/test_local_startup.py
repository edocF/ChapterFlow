from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient

from chapterflow.api.app import create_app
from chapterflow.config.schema import Config, Settings


@pytest.mark.asyncio
async def test_configured_client_starts_without_postgres_or_sandbox(tmp_path):
    config = Config(
        storage={"root": str(tmp_path)},
        agents={"defaults": {"workspace": str(tmp_path / "workspace")}},
        providers={"deepseek": {"api_key": "test-only"}},
        _env_file=None,
    )
    with patch("chapterflow.agent.factory.make_chat_model", return_value=None):
        app = create_app(Settings(_env_file=None), config=config)
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                assert (await client.get("/health")).status_code == 200
                assert config.checkpoint_path.is_file()


def test_relative_storage_does_not_follow_cwd(tmp_path, monkeypatch):
    config = Config(storage={"root": ".chapterflow/test-root"}, _env_file=None)
    original = config.storage_root
    monkeypatch.chdir(tmp_path)
    assert config.storage_root == original

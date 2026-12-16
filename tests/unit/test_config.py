import pytest

from chapterflow.config import Settings


def test_settings_allows_local_client_without_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert Settings(_env_file=None).database_url is None


def test_settings_accepts_injected_local_development_configuration() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://postgres:123456@localhost:5432/mydb",
        app_env="test",
        _env_file=None,
    )

    assert settings.app_env == "test"
    assert settings.database_url == "postgresql+psycopg://postgres:123456@localhost:5432/mydb"

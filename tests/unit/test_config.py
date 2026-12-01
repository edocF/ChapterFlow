import pytest
from pydantic import ValidationError

from chapterflow.config import Settings


def test_settings_reports_missing_product_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    missing_fields = {error["loc"][0] for error in exc_info.value.errors()}
    assert missing_fields == {"database_url"}


def test_settings_accepts_injected_local_development_configuration() -> None:
    settings = Settings(
        database_url="postgresql+psycopg://postgres:123456@localhost:5432/mydb",
        app_env="test",
        _env_file=None,
    )

    assert settings.app_env == "test"
    assert settings.database_url == "postgresql+psycopg://postgres:123456@localhost:5432/mydb"

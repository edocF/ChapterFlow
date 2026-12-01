from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from chapterflow.config import Settings

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("explicit_url", [False, True])
def test_migrations_accept_project_env_and_explicit_config(tmp_path, monkeypatch, explicit_url):
    database_url = "postgresql+psycopg://user:p%40ss@127.0.0.1:1/offline"
    env_file = tmp_path / ".env"
    env_file.write_text(f"DATABASE_URL={database_url}\n", encoding="utf-8")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    output = StringIO()
    config = Config(str(ROOT / "alembic.ini"), output_buffer=output)
    config.set_main_option("script_location", str(ROOT / "migrations"))
    if explicit_url:
        config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
        monkeypatch.setitem(Settings.model_config, "env_file", None)

    command.upgrade(config, "head", sql=True)

    assert config.get_main_option("sqlalchemy.url") == database_url
    assert "CREATE TABLE chapterflow.learning_tasks" in output.getvalue()

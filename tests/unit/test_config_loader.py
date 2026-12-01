import json

import pytest

from chapterflow.config import loader as client_config


def test_client_config_merges_user_json_project_env_and_process_env(tmp_path, monkeypatch):
    user_config = tmp_path / "config.json"
    user_config.write_text(
        json.dumps(
            {
                "providers": {"deepseek": {"apiKey": "json-key"}},
                "agents": {"defaults": {"maxTokens": 1234}},
                "checkpoint": {"postgresDsn": "postgresql://json@localhost/json"},
            }
        ),
        encoding="utf-8",
    )
    env_file = tmp_path / ".env"
    env_file.write_text(
        "CHAPTERFLOW_PROVIDERS__DEEPSEEK__API_KEY=dotenv-key\n"
        "CHAPTERFLOW_CHECKPOINT__POSTGRES_DSN=postgresql://dotenv@localhost/dotenv\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(client_config, "get_config_path", lambda: user_config)
    monkeypatch.setattr(client_config, "ENV_FILE", env_file)
    monkeypatch.setenv("CHAPTERFLOW_PROVIDERS__DEEPSEEK__API_KEY", "process-key")
    config = client_config.load_config()
    assert config.providers.deepseek.api_key == "process-key"
    assert config.agents.defaults.max_tokens == 1234
    assert (
        config.checkpoint.postgres_dsn.get_secret_value() == "postgresql://dotenv@localhost/dotenv"
    )
    assert "postgresql://" not in config.model_dump_json()


def test_invalid_user_config_does_not_echo_its_contents(tmp_path, monkeypatch):
    user_config = tmp_path / "config.json"
    user_config.write_text("secret-value invalid JSON", encoding="utf-8")
    monkeypatch.setattr(client_config, "get_config_path", lambda: user_config)
    with pytest.raises(ValueError, match="Unable to read ChapterFlow") as exc:
        client_config.load_config()
    assert "secret-value" not in str(exc.value)

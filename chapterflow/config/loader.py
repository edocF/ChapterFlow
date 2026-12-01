"""Configuration loading utilities."""

import json
from pathlib import Path
from typing import Any

from chapterflow.config.schema import PROJECT_ENV_FILE, Config

ENV_FILE = PROJECT_ENV_FILE


def get_config_path() -> Path:
    """Get the default configuration file path."""
    return Path.home() / ".chapterflow" / "config.json"


def get_data_dir() -> Path:
    """Get the chapterflow data directory."""
    from chapterflow.utils.helpers import get_data_path

    return get_data_path()


def load_config(config_path: Path | None = None) -> Config:
    """
    Load configuration from file or create default.

    Args:
        config_path: Optional path to config file. Uses default if not provided.

    Returns:
        Loaded configuration object.
    """
    path = config_path or get_config_path()

    data = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError
            data = convert_keys(raw)
        except (ValueError, OSError):
            raise ValueError("Unable to read ChapterFlow user configuration") from None
    return Config(_env_file=ENV_FILE, **data)  # type: ignore[call-arg]


def save_config(config: Config, config_path: Path | None = None) -> None:
    """
    Save configuration to file.

    Args:
        config: Configuration to save.
        config_path: Optional path to save to. Uses default if not provided.
    """
    path = config_path or get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    data = convert_to_camel(config.model_dump())

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def convert_keys(data: Any) -> Any:
    """Convert camelCase keys to snake_case for Pydantic."""
    if isinstance(data, dict):
        return {camel_to_snake(k): convert_keys(v) for k, v in data.items()}
    if isinstance(data, list):
        return [convert_keys(item) for item in data]
    return data


def convert_to_camel(data: Any) -> Any:
    """Convert snake_case keys to camelCase."""
    if isinstance(data, dict):
        return {snake_to_camel(k): convert_to_camel(v) for k, v in data.items()}
    if isinstance(data, list):
        return [convert_to_camel(item) for item in data]
    return data


def camel_to_snake(name: str) -> str:
    """Convert camelCase to snake_case. e.g. apiKey -> api_key"""
    result = []
    for i, char in enumerate(name):
        if char.isupper() and i > 0:
            result.append("_")
        result.append(char.lower())
    return "".join(result)


def snake_to_camel(name: str) -> str:
    """Convert snake_case to camelCase. e.g. api_key -> apiKey"""
    components = name.split("_")
    return components[0] + "".join(x.title() for x in components[1:])

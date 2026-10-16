from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    database_url: str
    checkpoint_database_url: str
    checkpoint_schema: str = "chapterflow_checkpoints"
    log_level: str = "INFO"
    app_env: str = "development"

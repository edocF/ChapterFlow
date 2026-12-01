"""Pydantic 配置模型。连接凭据由运行环境提供。"""

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

PROJECT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class FeishuConfig(BaseModel):
    """Feishu/Lark channel configuration using WebSocket long connection."""

    enabled: bool = False
    app_id: str = ""  # App ID from Feishu Open Platform
    app_secret: str = ""  # App Secret from Feishu Open Platform
    encrypt_key: str = ""  # Encrypt Key for event subscription (optional)
    verification_token: str = ""  # Verification Token for event subscription (optional)
    allow_from: list[str] = Field(default_factory=list)  # Allowed user open_ids


class ChannelsConfig(BaseModel):
    """Configuration for chat channels."""

    feishu: FeishuConfig = Field(default_factory=FeishuConfig)


class AgentDefaults(BaseModel):
    """Default agent configuration."""

    workspace: str = "~/.chapterflow/workspace"
    model: str = "deepseek/deepseek-flash"
    max_tokens: int = 8192
    temperature: float = 0.7
    max_tool_iterations: int = 20


class AgentsConfig(BaseModel):
    """Agent configuration."""

    defaults: AgentDefaults = Field(default_factory=AgentDefaults)


class ProviderConfig(BaseModel):
    """LLM provider configuration."""

    api_key: str = ""
    api_base: str | None = None


class ProvidersConfig(BaseModel):
    """Configuration for LLM providers."""

    openrouter: ProviderConfig = Field(default_factory=ProviderConfig)
    deepseek: ProviderConfig = Field(default_factory=ProviderConfig)


class GatewayConfig(BaseModel):
    """Gateway/server configuration."""

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)


class WebFetchConfig(BaseModel):
    timeout: float = Field(default=20, gt=0)
    max_chars: int = Field(default=20_000, ge=256, le=100_000)


class WebToolsConfig(BaseModel):
    """Web tools configuration."""

    fetch: WebFetchConfig = Field(default_factory=WebFetchConfig)


class ExecToolConfig(BaseModel):
    """Shell exec tool configuration."""

    timeout: float = Field(default=60, gt=0)
    max_output_chars: int = Field(default=10_000, ge=256, le=100_000)


class ToolsConfig(BaseModel):
    """Tools configuration."""

    web: WebToolsConfig = Field(default_factory=WebToolsConfig)
    exec: ExecToolConfig = Field(default_factory=ExecToolConfig)


class LangfuseConfig(BaseModel):
    """Langfuse tracing configuration (not in nanobot)."""

    enabled: bool = False
    public_key: str = ""
    secret_key: str = ""
    host: str = "https://cloud.langfuse.com"
    prompt_label: str = "production"  # which Langfuse prompt version to use


class CheckpointConfig(BaseModel):
    """校验 PostgreSQL URI；DSN 在显示与配置导出中隐藏。"""

    model_config = ConfigDict(hide_input_in_errors=True)
    postgres_dsn: SecretStr = Field(default_factory=lambda: SecretStr(""), exclude=True)

    @field_validator("postgres_dsn")
    @classmethod
    def validate_postgres_dsn(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if not raw:
            return value  # 允许先完成其它课程；真正连接前检查是否配置。
        try:
            uri = urlsplit(raw)
            valid = (
                uri.scheme in {"postgres", "postgresql"} and uri.hostname and uri.path.strip("/")
            )
            _ = uri.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Use a PostgreSQL URI with a host and database name")
        return value


class SandboxConfig(BaseModel):
    """执行环境配置；密钥只用于客户端，不导出到普通配置。"""

    model_config = ConfigDict(hide_input_in_errors=True)
    server_url: str = "http://127.0.0.1:8090"
    api_key: SecretStr = Field(default_factory=lambda: SecretStr(""), exclude=True, repr=False)
    credential_file: Path = PROJECT_ENV_FILE.parent / "deploy/opensandbox/config.local.toml"
    image: str = "nanobot-sandbox:lesson6-v1"
    lease_seconds: int = Field(default=3600, ge=60, le=86400)
    ready_timeout: int = Field(default=90, ge=10, le=300)
    allowed_hosts: list[str] = Field(default_factory=list)
    proxy_fake_ip: bool = False
    memory: str = "512Mi"
    cpu: str = "1000m"


class Config(BaseSettings):
    """Root configuration for chapterflow."""

    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    langfuse: LangfuseConfig = Field(default_factory=LangfuseConfig)
    checkpoint: CheckpointConfig = Field(default_factory=CheckpointConfig)
    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)

    model_config = SettingsConfigDict(
        env_prefix="CHAPTERFLOW_",
        env_nested_delimiter="__",
        hide_input_in_errors=True,
        env_file=PROJECT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # loader 传入的 JSON 作为基础，环境与项目 .env 可以覆盖其中的字段。
        return env_settings, dotenv_settings, init_settings, file_secret_settings

    @property
    def workspace_path(self) -> Path:
        """Get expanded workspace path."""
        return Path(self.agents.defaults.workspace).expanduser()

    def get_api_key(self) -> str | None:
        """Get API key in priority order: OpenRouter > DeepSeek."""
        return self.providers.openrouter.api_key or self.providers.deepseek.api_key or None

    def get_api_base(self) -> str | None:
        """Get API base URL of the provider selected by get_api_key."""
        if self.providers.openrouter.api_key:
            return self.providers.openrouter.api_base or "https://openrouter.ai/api/v1"
        if self.providers.deepseek.api_key:
            return self.providers.deepseek.api_base or "https://api.deepseek.com"
        return None


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    database_url: str
    app_env: str = "development"

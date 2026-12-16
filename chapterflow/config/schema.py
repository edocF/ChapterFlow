"""Pydantic 配置模型。连接凭据由运行环境提供。"""

from pathlib import Path
from typing import Literal

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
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


class ToolFoldingConfig(BaseModel):
    enabled: bool = True
    trigger_tokens: int = Field(default=100_000, gt=0)
    target_tokens: int = Field(default=60_000, gt=0)
    min_savings: int = Field(default=16_000, gt=0)
    keep_batches: int = Field(default=4, ge=1)

    @model_validator(mode="after")
    def validate_target(self):
        if self.target_tokens >= self.trigger_tokens:
            raise ValueError("target_tokens must be below trigger_tokens")
        return self


class TodoReminderConfig(BaseModel):
    enabled: bool = False
    interval_steps: int = Field(default=64, ge=1, le=2**53 - 1)
    max_reminder_chars: int = Field(default=16_384, ge=702, le=2**53 - 1)


class TodoConfig(BaseModel):
    allow_parallel_in_progress: bool
    reminder: TodoReminderConfig = Field(default_factory=TodoReminderConfig)


class AgentDefaults(BaseModel):
    """Default agent configuration."""

    workspace: str = "~/.chapterflow/workspace"
    model: str = "deepseek/deepseek-flash"
    identity_prompt: str = "livingbook-identity"
    max_tokens: int = 131072
    temperature: float = 0.7
    max_tool_iterations: int = 40
    tool_folding: ToolFoldingConfig = Field(default_factory=ToolFoldingConfig)
    todo: TodoConfig = Field(default_factory=lambda: TodoConfig(allow_parallel_in_progress=True))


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
    max_chars: int = Field(default=24_000, ge=256, le=100_000)


class WebSearchConfig(BaseModel):
    """Search APIs run in the client; credentials are never exported to tools/sandbox."""

    model_config = ConfigDict(hide_input_in_errors=True)
    deepseek_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""), exclude=True, repr=False)
    searxng_url: AnyHttpUrl | None = None
    openverse_enabled: bool = True
    timeout: float = Field(default=20, gt=0, le=60)
    max_chars: int = Field(default=36_000, ge=2000, le=100_000)

    @property
    def text_provider(self) -> Literal["deepseek", "searxng"] | None:
        if self.deepseek_api_key.get_secret_value().strip():
            return "deepseek"
        if self.searxng_url:
            return "searxng"
        return None

    @field_validator("searxng_url")
    @classmethod
    def validate_searxng_url(cls, value: AnyHttpUrl | None) -> AnyHttpUrl | None:
        if value is not None and any(part is not None for part in (value.username, value.password, value.query, value.fragment)):
            raise ValueError("Use the SearXNG instance base URL without credentials, query, or fragment")
        return value


class WebToolsConfig(BaseModel):
    """Web tools configuration."""

    fetch: WebFetchConfig = Field(default_factory=WebFetchConfig)
    search: WebSearchConfig = Field(default_factory=WebSearchConfig)


class ExecToolConfig(BaseModel):
    """Shell exec tool configuration."""

    timeout: float = Field(default=60, gt=0)
    max_output_chars: int = Field(default=10_000, ge=256, le=100_000)


class ResearchConfig(BaseModel):
    """DeepSearch Agent configuration."""

    planner_model: str | None = None
    report_model: str | None = None
    worker_model: str | None = None
    max_iterations: int = Field(default=4, ge=1, le=12)
    max_concurrent_units: int = Field(default=3, ge=1, le=8)
    max_researcher_iterations: int = Field(default=5, ge=1, le=12)
    timeout_seconds: float = Field(default=240.0, gt=0, le=900)
    worker_timeout_seconds: float = Field(default=90.0, gt=0, le=600)


class ToolsConfig(BaseModel):
    """Tools configuration."""

    web: WebToolsConfig = Field(default_factory=WebToolsConfig)
    exec: ExecToolConfig = Field(default_factory=ExecToolConfig)
    research: ResearchConfig = Field(default_factory=ResearchConfig)


class LangfuseConfig(BaseModel):
    """Langfuse tracing configuration (not in nanobot)."""

    enabled: bool = False
    public_key: str = ""
    secret_key: str = ""
    host: str = "https://cloud.langfuse.com"
    prompt_label: str = "production"  # which Langfuse prompt version to use


class StorageConfig(BaseModel):
    root: Path = PROJECT_ENV_FILE.parent / ".chapterflow"


class CheckpointConfig(BaseModel):
    sqlite_path: Path | None = None


DEFAULT_SANDBOX_ALLOWED_HOSTS: tuple[str, ...] = (
    # Papers & Academic
    "arxiv.org",
    "ar5iv.labs.arxiv.org",
    "aclanthology.org",
    "openreview.net",
    "proceedings.neurips.cc",
    "proceedings.mlr.press",
    "huggingface.co",
    "paperswithcode.com",
    "semanticscholar.org",
    "dl.acm.org",
    "nature.com",
    "science.org",
    # Code & Official Docs
    "github.com",
    "raw.githubusercontent.com",
    "docs.python.org",
    "developer.mozilla.org",
    "html.spec.whatwg.org",
    "pytorch.org",
    "langchain-ai.github.io",
    "docs.langchain.com",
    "python.langchain.com",
    "en.wikipedia.org",
    # AI & Tech Engineering Blogs
    "www.anthropic.com",
    "anthropic.com",
    "docs.anthropic.com",
    "openai.com",
    "platform.openai.com",
    "cookbook.openai.com",
    "blog.google",
    "deepmind.google",
    "ai.meta.com",
    "sierra.ai",
    "lilianweng.github.io",
    "simonwillison.net",
    "huyenchip.com",
    "magazine.sebastianraschka.com",
    "karpathy.github.io",
    "colah.github.io",
    "distill.pub",
    "transformer-circuits.pub",
    "blog.langchain.dev",
)


class SandboxConfig(BaseModel):
    """执行环境配置；密钥只用于客户端，不导出到普通配置。"""

    model_config = ConfigDict(hide_input_in_errors=True)
    server_url: str = "http://127.0.0.1:8090"
    api_key: SecretStr = Field(default_factory=lambda: SecretStr(""), exclude=True, repr=False)
    credential_file: Path = PROJECT_ENV_FILE.parent / "deploy/opensandbox/config.local.toml"
    image: str = "nanobot-sandbox:lesson6-v1"
    lease_seconds: int = Field(default=3600, ge=60, le=86400)
    ready_timeout: int = Field(default=90, ge=10, le=300)
    allowed_hosts: list[str] = Field(default_factory=lambda: list(DEFAULT_SANDBOX_ALLOWED_HOSTS))
    proxy_fake_ip: bool = False
    memory: str = "512Mi"
    cpu: str = "1000m"
    host_storage_root: str | None = None


class Config(BaseSettings):
    """Root configuration for chapterflow."""

    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    langfuse: LangfuseConfig = Field(default_factory=LangfuseConfig)
    checkpoint: CheckpointConfig = Field(default_factory=CheckpointConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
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

    @model_validator(mode="after")
    def resolve_deepseek_web_key(self) -> "Config":
        search = self.tools.web.search
        provider = self.providers.deepseek
        if provider.api_key.strip() and not search.deepseek_api_key.get_secret_value().strip():
            base = (provider.api_base or "https://api.deepseek.com").rstrip("/")
            if base in {"https://api.deepseek.com", "https://api.deepseek.com/v1", "https://api.deepseek.com/beta"}:
                search = search.model_copy(update={"deepseek_api_key": SecretStr(provider.api_key.strip())})
                self.tools = self.tools.model_copy(update={"web": self.tools.web.model_copy(update={"search": search})})
        return self

    @property
    def workspace_path(self) -> Path:
        """Get expanded workspace path."""
        return Path(self.agents.defaults.workspace).expanduser()

    @property
    def storage_root(self) -> Path:
        path = self.storage.root.expanduser()
        return (path if path.is_absolute() else PROJECT_ENV_FILE.parent / path).resolve()

    @property
    def library_path(self) -> Path:
        return self.storage_root / "library.sqlite"

    @property
    def checkpoint_path(self) -> Path:
        path = self.checkpoint.sqlite_path
        if path is None:
            return self.storage_root / "runtime" / "checkpoints.sqlite"
        path = path.expanduser()
        return (path if path.is_absolute() else PROJECT_ENV_FILE.parent / path).resolve()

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

    database_url: str | None = None
    app_env: str = "development"

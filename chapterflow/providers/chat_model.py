"""统一构造标准 LangChain BaseChatModel（BaseChatOpenAI），兼容 DeepSeek 与 OpenRouter。"""

from urllib.parse import urlsplit

from langchain_openai.chat_models.base import BaseChatOpenAI
from pydantic import SecretStr

from chapterflow.config.schema import Config
from chapterflow.errors import UserFacingValueError


def is_openrouter_endpoint(api_key: str | None, api_base: str | None) -> bool:
    """判断配置是否指向 OpenRouter 路由。"""
    return bool(
        (api_key and api_key.startswith("sk-or-"))
        or (api_base and "openrouter" in api_base.lower())
    )


def is_deepseek_endpoint(api_base: str | None) -> bool:
    """判断配置是否直连 DeepSeek 官方 API。"""
    return bool(api_base and urlsplit(api_base).hostname == "api.deepseek.com")


def resolve_model_name(model: str, *, openrouter: bool) -> str:
    """将配置中的 'provider/model' 映射为目标端点要求的模型名。"""
    # OpenRouter 需保留 vendor 前缀（如 "anthropic/claude-sonnet-4.5" 或 "deepseek/..."）。
    if openrouter:
        return model.removeprefix("openrouter/")
    if model.startswith("deepseek/"):
        return model.removeprefix("deepseek/")
    return model


def make_chat_model(
    config: Config,
    *,
    model: str | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
    max_retries: int | None = None,
) -> BaseChatOpenAI:
    """构造标准 BaseChatOpenAI。

    选用 BaseChatOpenAI 而非 ChatOpenAI：ChatOpenAI 会把 `max_tokens` 改写为
    `max_completion_tokens`，DeepSeek 官方接口会静默忽略后者。
    """
    api_key = config.get_api_key()
    if not api_key:
        raise UserFacingValueError(
            "No model API key configured; check providers in ~/.chapterflow/config.json"
        )
    api_base = config.get_api_base()
    defaults = config.agents.defaults
    selected_model = model or defaults.model
    resolved_model = resolve_model_name(
        selected_model,
        openrouter=is_openrouter_endpoint(api_key, api_base),
    )
    resolved_max_tokens = defaults.max_tokens if max_tokens is None else max_tokens
    resolved_temperature = defaults.temperature if temperature is None else temperature
    kwargs: dict[str, object] = {
        "model": resolved_model,
        "api_key": SecretStr(api_key),
        "base_url": api_base,
        "max_tokens": resolved_max_tokens,
        "temperature": resolved_temperature,
    }
    if max_retries is not None:
        kwargs["max_retries"] = max_retries
    return BaseChatOpenAI(**kwargs)  # type: ignore[arg-type]

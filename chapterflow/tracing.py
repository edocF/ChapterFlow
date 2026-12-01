"""通过 LangChain callbacks 向 Langfuse 记录模型、工具与图运行。"""

from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables import RunnableConfig
from loguru import logger

from chapterflow.config.schema import LangfuseConfig

_public_key: str | None = None
_prompt_label: str = "production"


def init_langfuse(config: LangfuseConfig) -> None:
    """Initialize the global Langfuse client once. No-op if disabled."""
    global _public_key, _prompt_label

    _prompt_label = config.prompt_label
    if not config.enabled:
        return
    if not (config.public_key and config.secret_key):
        logger.warning("Langfuse enabled but publicKey/secretKey missing, tracing disabled")
        return

    from langfuse import Langfuse

    Langfuse(
        public_key=config.public_key,
        secret_key=config.secret_key,
        base_url=config.host,
    )
    _public_key = config.public_key
    logger.info(f"Langfuse tracing enabled ({config.host})")


def get_langfuse_handler() -> BaseCallbackHandler | None:
    """Create a new Langfuse callback handler, or None if tracing is disabled."""
    if _public_key is None:
        return None

    from langfuse.langchain import CallbackHandler

    return CallbackHandler(public_key=_public_key)


def get_langfuse_client():
    """The initialized Langfuse client, or None if tracing is disabled."""
    if _public_key is None:
        return None

    from langfuse import get_client

    return get_client(public_key=_public_key)


def get_prompt_label() -> str:
    """Langfuse prompt label to fetch (langfuse.promptLabel in config)."""
    return _prompt_label


def flush_langfuse() -> None:
    """Send buffered traces before the process exits (important for short CLI runs)."""
    if _public_key is None:
        return

    from langfuse import get_client

    get_client(public_key=_public_key).flush()


def build_run_config(
    session_key: str,
    user_id: str | None = None,
    tags: list[str] | None = None,
) -> RunnableConfig:
    """构造 callbacks 与 session/user/tags 元数据；未启用追踪时 callbacks 为空。"""
    handler = get_langfuse_handler()
    #   RunnableConfig 本质是 TypedDict, 直接返回 dict 即可
    #   user_id / tags 为 None 时不要放进 metadata
    metadata: dict[str, Any] = {"langfuse_session_id": session_key}
    if user_id:
        metadata["langfuse_user_id"] = user_id
    if tags:
        metadata["langfuse_tags"] = tags
    return {"callbacks": [handler] if handler else [], "metadata": metadata}

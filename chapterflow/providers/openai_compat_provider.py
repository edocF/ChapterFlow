"""适配 DeepSeek / OpenRouter 的 OpenAI 兼容接口，返回 LangChain 消息。"""

from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_openai.chat_models.base import BaseChatOpenAI
from pydantic import SecretStr

from chapterflow.providers.base import LLMProvider


class OpenAICompatProvider(LLMProvider):
    """
    LLM provider for any OpenAI-compatible endpoint (DeepSeek, OpenRouter, vLLM, ...).

    Plays the role of LiteLLMProvider in nanobot: model ids keep nanobot's
    "provider/model" style in config, and are mapped to what the endpoint expects.
    """

    def __init__(
        self,
        api_key: str | None = None,
        api_base: str | None = None,
        default_model: str = "deepseek/deepseek-flash",
        *,
        max_retries: int | None = None,
    ):
        super().__init__(api_key, api_base)
        self.default_model = default_model
        self.max_retries = max_retries

        # Detect OpenRouter by api_key prefix or explicit api_base
        self.is_openrouter = bool(
            (api_key and api_key.startswith("sk-or-")) or (api_base and "openrouter" in api_base)
        )

        self._llms: dict[tuple[str, int, float], BaseChatOpenAI] = {}

    def _resolve_model(self, model: str) -> str:
        """Map a config model id (e.g. 'deepseek/deepseek-flash') to the endpoint's model name."""
        # OpenRouter: model ids keep the "vendor/model" form (e.g. "anthropic/claude-sonnet-4.5").
        # Must come before the deepseek/ strip — otherwise "deepseek/..." on OpenRouter loses its vendor.
        if self.is_openrouter:
            return model.removeprefix("openrouter/")

        # DeepSeek official API expects bare names: "deepseek-flash", "deepseek-v4-pro"
        if model.startswith("deepseek/"):
            return model.removeprefix("deepseek/")

        return model

    def _get_llm(self, model: str, max_tokens: int, temperature: float) -> BaseChatOpenAI:
        """Get (or lazily create) a chat model client for the given settings.

        BaseChatOpenAI rather than ChatOpenAI: ChatOpenAI renames `max_tokens` to
        `max_completion_tokens`, which DeepSeek silently ignores.
        """
        key = (model, max_tokens, temperature)
        if key not in self._llms:
            self._llms[key] = BaseChatOpenAI(
                model=self._resolve_model(model),
                api_key=SecretStr(self.api_key) if self.api_key else None,
                base_url=self.api_base,
                max_tokens=max_tokens,
                temperature=temperature,
                max_retries=self.max_retries,
            )
        return self._llms[key]

    async def chat(
        self,
        messages: Sequence[BaseMessage | dict[str, Any]],
        tools: Sequence[BaseTool | dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        config: RunnableConfig | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> AIMessage:
        """
        Send a chat completion request via LangChain.

        Compared with nanobot:
        - `tools=..., tool_choice="auto"` kwargs  ->  `llm.bind_tools(tools)` returns a new Runnable
        - `acompletion(**kwargs)` + `_parse_response()`  ->  `ainvoke()` already returns a parsed AIMessage
        """
        llm = self._get_llm(model or self.default_model, max_tokens, temperature)
        if tools:
            runnable = llm.bind_tools(tools, tool_choice=tool_choice or "auto")
        elif response_format:
            runnable = llm.bind(response_format=response_format)
        else:
            runnable = llm

        metadata = (config or {}).get("metadata", {})
        if metadata.get("chapterflow_vision_turn") and urlsplit(self.api_base or "").hostname == "api.deepseek.com":
            runnable = runnable.bind(extra_body={"thinking": {"type": "disabled"}})

        try:
            return await runnable.ainvoke(list(messages), config=config)
        except Exception as e:
            # Return error as content for graceful handling
            return AIMessage(
                content=f"Error calling LLM: {str(e)}",
                response_metadata={"finish_reason": "error"},
            )

    def get_default_model(self) -> str:
        """Get the default model."""
        return self.default_model

"""Base LLM provider interface.

nanobot 的 LLMResponse / ToolCallRequest 在这里不再需要, LangChain 的 AIMessage 已经包含了:
    LLMResponse.content        -> AIMessage.content
    LLMResponse.tool_calls     -> AIMessage.tool_calls  (list[{"id", "name", "args"}], args 已是 dict)
    LLMResponse.finish_reason  -> AIMessage.response_metadata["finish_reason"]
    LLMResponse.usage          -> AIMessage.usage_metadata  ({"input_tokens", "output_tokens", "total_tokens"})
    LLMResponse.has_tool_calls -> bool(AIMessage.tool_calls)
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool


class LLMProvider(ABC):
    """
    Abstract base class for LLM providers.

    Implementations wrap a LangChain chat model while keeping nanobot's
    `chat()` interface, so the agent loop doesn't care which backend is used.
    """

    def __init__(self, api_key: str | None = None, api_base: str | None = None):
        self.api_key = api_key
        self.api_base = api_base

    @abstractmethod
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
        Send a chat completion request.

        Args:
            messages: LangChain messages, or OpenAI-style dicts ({"role", "content"}).
            tools: LangChain tools, or OpenAI function schemas.
            model: Model identifier (e.g. 'deepseek/deepseek-flash').
            max_tokens: Maximum tokens in response.
            temperature: Sampling temperature.
            config: LangChain RunnableConfig (callbacks / metadata / tags), used for tracing.

        Returns:
            AIMessage with content and/or tool_calls.
        """
        pass

    @abstractmethod
    def get_default_model(self) -> str:
        """Get the default model for this provider."""
        pass

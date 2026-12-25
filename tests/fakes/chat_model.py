"""Standard BaseChatModel fake for unit and integration tests."""

import inspect
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableConfig, ensure_config
from langchain_core.tools import BaseTool
from pydantic import Field, PrivateAttr


class _BoundFakeChatModel(Runnable[Any, AIMessage]):
    """Lightweight bound view forwarding calls back to its owning FakeChatModel."""

    def __init__(
        self,
        owner: "FakeChatModel",
        *,
        tools: list[Any] | None = None,
        bound_kwargs: dict[str, Any] | None = None,
    ) -> None:
        self._owner = owner
        self._tools = list(tools) if tools is not None else []
        self._bound_kwargs = dict(bound_kwargs or {})

    @property
    def model_name(self) -> str:
        return self._owner.model_name

    @property
    def openai_api_base(self) -> str | None:
        return self._owner.openai_api_base

    def bind(self, **kwargs: Any) -> "_BoundFakeChatModel":
        merged = {**self._bound_kwargs, **kwargs}
        return _BoundFakeChatModel(self._owner, tools=self._tools, bound_kwargs=merged)

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> "_BoundFakeChatModel":
        merged = {**self._bound_kwargs, **kwargs}
        if tool_choice is not None:
            merged["tool_choice"] = tool_choice
        return _BoundFakeChatModel(self._owner, tools=list(tools), bound_kwargs=merged)

    def invoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> AIMessage:
        messages = self._coerce_messages(input)
        merged = {**self._bound_kwargs, **kwargs}
        return self._owner._dispatch_sync(
            messages, tools=self._tools, bound_kwargs=merged, config=config or ensure_config()
        )

    async def ainvoke(
        self, input: Any, config: RunnableConfig | None = None, **kwargs: Any
    ) -> AIMessage:
        messages = self._coerce_messages(input)
        merged = {**self._bound_kwargs, **kwargs}
        return await self._owner._dispatch_async(
            messages, tools=self._tools, bound_kwargs=merged, config=config or ensure_config()
        )

    @staticmethod
    def _coerce_messages(input: Any) -> list[BaseMessage]:
        if isinstance(input, list):
            return list(input)
        if hasattr(input, "to_messages"):
            return list(input.to_messages())
        return list(input)


class FakeChatModel(BaseChatModel):
    """Scriptable BaseChatModel that records every invocation, tools, bound kwargs, and config."""

    replies: list[Any] = Field(default_factory=lambda: [AIMessage(content="ok")])
    model_name: str = "fake-model"
    openai_api_base: str | None = None
    _calls: list[dict[str, Any]] = PrivateAttr(default_factory=list)
    _cursor: int = PrivateAttr(default=0)

    def __init__(self, replies: list[Any] | None = None, **kwargs: Any) -> None:
        super().__init__(replies=list(replies) if replies is not None else [AIMessage(content="ok")], **kwargs)
        self._calls = []
        self._cursor = 0

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self._calls

    @property
    def _llm_type(self) -> str:
        return "fake-chat-model"

    def bind(self, **kwargs: Any) -> _BoundFakeChatModel:  # type: ignore[override]
        return _BoundFakeChatModel(self, bound_kwargs=kwargs)

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> _BoundFakeChatModel:  # type: ignore[override]
        extra = dict(kwargs)
        if tool_choice is not None:
            extra["tool_choice"] = tool_choice
        return _BoundFakeChatModel(self, tools=list(tools), bound_kwargs=extra)

    def _next_reply(self) -> Any:
        if self._cursor >= len(self.replies):
            return self.replies[-1]
        reply = self.replies[self._cursor]
        self._cursor += 1
        return reply

    def _dispatch_sync(
        self,
        messages: list[BaseMessage],
        *,
        tools: list[Any],
        bound_kwargs: dict[str, Any],
        config: RunnableConfig | None,
    ) -> AIMessage:
        call = {
            "messages": list(messages),
            "tools": list(tools),
            "bound_kwargs": dict(bound_kwargs),
            "config": config or {},
        }
        self._calls.append(call)
        reply = self._next_reply()
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            reply = reply(call)
        return reply

    async def _dispatch_async(
        self,
        messages: list[BaseMessage],
        *,
        tools: list[Any],
        bound_kwargs: dict[str, Any],
        config: RunnableConfig | None,
    ) -> AIMessage:
        call = {
            "messages": list(messages),
            "tools": list(tools),
            "bound_kwargs": dict(bound_kwargs),
            "config": config or {},
        }
        self._calls.append(call)
        reply = self._next_reply()
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            result = reply(call)
            if inspect.isawaitable(result):
                return await result
            return result
        return reply

    async def ainvoke(
        self,
        input: Any,
        config: RunnableConfig | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> AIMessage:
        messages = _BoundFakeChatModel._coerce_messages(input)
        return await self._dispatch_async(
            messages, tools=[], bound_kwargs=kwargs, config=config or ensure_config()
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        reply = self._dispatch_sync(messages, tools=[], bound_kwargs=kwargs, config=None)
        return ChatResult(generations=[ChatGeneration(message=reply)])

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        reply = await self._dispatch_async(messages, tools=[], bound_kwargs=kwargs, config=None)
        return ChatResult(generations=[ChatGeneration(message=reply)])

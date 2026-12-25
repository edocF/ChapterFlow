import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openai.chat_models.base import BaseChatOpenAI

from chapterflow.config.schema import Config
from chapterflow.errors import UserFacingValueError
from chapterflow.providers.chat_model import (
    is_deepseek_endpoint,
    is_openrouter_endpoint,
    make_chat_model,
    resolve_model_name,
)
from tests.fakes.chat_model import FakeChatModel


def test_resolve_model_name_handles_deepseek_and_openrouter():
    assert is_openrouter_endpoint("sk-or-123", None) is True
    assert is_openrouter_endpoint("ds-123", "https://openrouter.ai/api/v1") is True
    assert is_deepseek_endpoint("https://api.deepseek.com") is True
    assert resolve_model_name("deepseek/deepseek-flash", openrouter=False) == "deepseek-flash"
    assert resolve_model_name("deepseek/deepseek-flash", openrouter=True) == "deepseek/deepseek-flash"
    assert resolve_model_name("openrouter/anthropic/claude-sonnet-4.5", openrouter=True) == "anthropic/claude-sonnet-4.5"


def test_make_chat_model_returns_base_chat_openai_with_max_tokens(tmp_path):
    cfg = Config(
        storage={"root": str(tmp_path)},
        providers={"deepseek": {"api_key": "ds-test", "api_base": "https://api.deepseek.com"}},
        agents={"defaults": {"model": "deepseek/deepseek-flash", "max_tokens": 2048, "temperature": 0.3}},
        _env_file=None,
    )
    model = make_chat_model(cfg, max_retries=0)
    assert isinstance(model, BaseChatOpenAI)
    assert model.model_name == "deepseek-flash"
    assert model.max_tokens == 2048
    assert model.temperature == 0.3
    assert model.max_retries == 0


def test_make_chat_model_requires_api_key(tmp_path):
    cfg = Config(storage={"root": str(tmp_path)}, _env_file=None)
    with pytest.raises(UserFacingValueError, match="API key"):
        make_chat_model(cfg)


@pytest.mark.asyncio
async def test_fake_chat_model_records_bound_tools_and_kwargs():
    fake = FakeChatModel(replies=[AIMessage(content="ok")])
    bound = fake.bind_tools([], tool_choice="auto").bind(extra_body={"thinking": {"type": "disabled"}})
    reply = await bound.ainvoke([HumanMessage(content="hi")], config={"metadata": {"tag": "v1"}})
    assert reply.content == "ok"
    assert fake.calls[0]["bound_kwargs"]["extra_body"] == {"thinking": {"type": "disabled"}}
    assert fake.calls[0]["config"]["metadata"]["tag"] == "v1"

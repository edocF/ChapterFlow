import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain_core.messages import AIMessage

from chapterflow.agent.tools.web import WebFetchTool
from tests.fakes.chat_model import FakeChatModel


@pytest.fixture
def dns(monkeypatch):
    lookup = AsyncMock(return_value=[(None, None, None, None, ("93.184.216.34", 443))])
    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", lookup)
    return lookup


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["404", "timeout", "blocked"])
async def test_direct_markdown_layout_preserves_evidence_and_never_forwards_credentials(dns, failure):
    def handler(request):
        if request.method == "POST":
            if failure == "timeout":
                raise httpx.ReadTimeout("timeout")
            if failure == "blocked":
                return httpx.Response(200, json={"content": "Claude is only available in certain regions"})
            return httpx.Response(404)
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == request.extensions["sni_hostname"] == "example.org"
        assert "authorization" not in request.headers
        return httpx.Response(200, text="My title\nUnchanged evidence.")

    chat_model = FakeChatModel(replies=[AIMessage(content='{"0":"# ","1":"invented text"}')])
    fetch = WebFetchTool(manager=None, chat_model=chat_model, deepseek_api_key="test-secret",
                         transport=httpx.MockTransport(handler))
    output = await fetch.ainvoke({"url": "https://example.org/doc"})
    assert "# My title\nUnchanged evidence." in output and "invented" not in output
    assert "test-secret" not in str(chat_model.calls[0]["messages"])


@pytest.mark.asyncio
async def test_every_redirect_is_resolved_and_private_targets_rejected(dns):
    dns.side_effect = [[(None, None, None, None, (ip, 443))] for ip in ("93.184.216.34", "127.0.0.1")]
    urls = []

    def handler(request):
        urls.append(request.url)
        return httpx.Response(302, headers={"location": "https://next.example.org/"})

    fetch = WebFetchTool(manager=None, transport=httpx.MockTransport(handler))
    assert "公网" in await fetch.ainvoke({"url": "https://example.org/"})
    assert len(urls) == 1 and dns.await_count == 2


@pytest.mark.asyncio
async def test_model_failure_keeps_original_and_native_markdown_skips_model(dns):
    chat_model = FakeChatModel(replies=[TimeoutError()])
    fetch = WebFetchTool(manager=None, chat_model=chat_model,
                         transport=httpx.MockTransport(lambda _: httpx.Response(200, text="original")))
    for path in ("plain", "readme.md"):
        assert "original" in await fetch.ainvoke({"url": "https://example.org/" + path})
    assert len(chat_model.calls) == 1


@pytest.mark.asyncio
async def test_no_fallback_for_access_denial(dns):
    fetch = WebFetchTool(manager=None, deepseek_api_key="test-secret",
                         transport=httpx.MockTransport(lambda _: httpx.Response(403)))
    assert "403" in await fetch.ainvoke({"url": "https://example.org/"})
    dns.assert_not_awaited()

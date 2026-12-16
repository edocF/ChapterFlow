import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain_core.messages import AIMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from chapterflow.agent.tools.image_search import ImageSearchTool
from chapterflow.agent.tools.search import WebSearchTool
from chapterflow.config.schema import WebSearchConfig
from chapterflow.research.retrieval import extract_retrieval


def tool(handler, **options):
    return WebSearchTool(settings=WebSearchConfig(deepseek_api_key="deepseek-secret", **options),
                         transport=httpx.MockTransport(handler))


def image_tool(handler, **options):
    return ImageSearchTool(settings=WebSearchConfig(**options), transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
@pytest.mark.parametrize("include_content", [False, True])
async def test_deepseek_search_returns_summary_and_keeps_original_text_for_evidence(include_content):
    url = "https://example.org/docs"
    original = "原文中的调度细节。" * 600

    def handler(request):
        assert str(request.url) == "https://api.deepseek.com/v1/tools/search"
        assert request.method == "POST"
        assert request.headers["authorization"] == "Bearer deepseek-secret"
        assert json.loads(request.content) == {"query": "事件循环 site:example.org", "count": 2, "need_content": include_content}
        return httpx.Response(200, json={"results": [{
            "title": "调度文档", "url": url, "snippet": "短摘要", "summary": "DeepSeek 提供的单页摘要",
            "content": original if include_content else "", "rerank_score": 2.4, "site_name": None,
            "site_icon": None, "date": None, "authority": 3,
        }]})

    search = tool(handler)
    args = {"query": "事件循环 site:example.org", "limit": 2, "include_content": include_content}
    output = await search.ainvoke(args)
    payload = json.loads(output)
    row = payload["results"][0]
    assert payload["provider"] == "deepseek"
    assert row["source_url"] == url and row["snippet"] == "短摘要"
    assert row["summary"] == "DeepSeek 提供的单页摘要"
    assert extract_retrieval("web_search", args, output).pages == ({url: original} if include_content else {})


@pytest.mark.asyncio
async def test_deepseek_search_reports_query_limit_without_truncating_operators():
    def handler(_request):
        pytest.fail("An unsupported query was sent to the provider")

    search = tool(handler)
    result = await search.ainvoke({"query": "检索" * 64 + " site:example.org"})
    assert result.startswith("Error:") and "128" in result


@pytest.mark.asyncio
async def test_requested_content_is_bounded_and_marked_separately_from_snippets():
    def handler(request):
        assert json.loads(request.content)["need_content"] is True
        return httpx.Response(200, json={"results": [{"title": "文档", "url": "https://example.org/docs", "snippet": "摘要", "content": "完整正文" * 5000}]})

    result = json.loads(await tool(handler, max_chars=4000).ainvoke({"query": "调度", "include_content": True}))
    assert result["results"][0]["content"] and result["results"][0]["snippet"]
    assert result["truncated"] is True
    assert len(json.dumps(result, ensure_ascii=False)) <= 4000


@pytest.mark.asyncio
async def test_image_search_defaults_to_all_categories_without_category_filter():
    def handler(request):
        assert request.url.host == "api.openverse.org"
        assert "category" not in request.url.params
        assert request.url.params["license"] == "cc0,pdm,by"
        assert "authorization" not in request.headers
        return httpx.Response(200, json={
            "results": [{"title": "流程图", "url": "https://images.example.org/loop.png",
                         "foreign_landing_url": "https://example.org/tutorial", "creator": "Alex",
                         "license": "by", "license_version": "4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/"}],
        })

    result = json.loads(await image_tool(handler).ainvoke({"query": "event loop diagram"}))
    image, = result["results"]
    assert result["provider"] == "openverse"
    assert result["category"] == "all"
    assert image["source_url"] == "https://example.org/tutorial"
    assert image["image_url"] == "https://images.example.org/loop.png"
    assert "Alex" in image["attribution"]


@pytest.mark.asyncio
async def test_image_search_uses_openverse_illustrations_with_source_and_attribution():
    def handler(request):
        assert request.url.host == "api.openverse.org"
        assert request.url.params["category"] == "illustration"
        assert request.url.params["license"] == "cc0,pdm,by"
        assert "authorization" not in request.headers
        return httpx.Response(200, json={
            "results": [{"title": "流程图", "url": "https://images.example.org/loop.png",
                         "foreign_landing_url": "https://example.org/tutorial", "creator": "Alex",
                         "license": "by", "license_version": "4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/"}],
        })

    result = json.loads(await image_tool(handler).ainvoke({"query": "event loop diagram", "category": "illustration"}))
    image, = result["results"]
    assert result["provider"] == "openverse"
    assert result["category"] == "illustration"
    assert image["source_url"] == "https://example.org/tutorial"
    assert image["image_url"] == "https://images.example.org/loop.png"
    assert "Alex" in image["attribution"]


@pytest.mark.asyncio
async def test_openverse_small_limit_requests_a_usable_page_and_returns_only_requested_items():
    def handler(request):
        if int(request.url.params["page_size"]) < 3:
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"results": [
            {"title": name, "url": f"https://images.example.org/{name}.jpg",
             "foreign_landing_url": f"https://example.org/{name}", "license": "cc0",
             "license_url": "https://creativecommons.org/publicdomain/zero/1.0/"}
            for name in ("first", "second", "third")
        ]})

    result = json.loads(await image_tool(handler).ainvoke({"query": "gym", "category": "photograph", "limit": 1}))
    assert [row["title"] for row in result["results"]] == ["first"]


@pytest.mark.asyncio
async def test_photos_use_anonymous_openverse_and_keep_creator_license_and_source():
    def handler(request):
        assert request.url.host == "api.openverse.org" and request.url.path == "/v1/images/"
        assert "authorization" not in request.headers
        assert "ChapterFlow" in request.headers["user-agent"]
        assert request.url.params["q"] == "gym" and request.url.params["page_size"] == "5"
        assert request.url.params["category"] == "photograph" and request.url.params["license"] == "cc0,pdm,by"
        return httpx.Response(200, json={"results": [{"title": "训练场地", "url": "https://images.example.org/gym.jpg",
            "foreign_landing_url": "https://example.org/gym/", "creator": "Alex", "creator_url": "https://example.org/alex/",
            "width": 1600, "height": 900, "license": "by", "license_version": "4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/"}]})

    result = json.loads(await image_tool(handler).ainvoke({"query": "gym", "category": "photograph"}))
    image = result["results"][0]
    assert result["provider"] == "openverse"
    assert image["image_url"] == "https://images.example.org/gym.jpg"
    assert image["source_url"] == "https://example.org/gym/"
    assert "Alex" in image["attribution"] and "训练场地" in image["attribution"]
    assert image["photographer_url"] == "https://example.org/alex/"
    assert image["license"] == "by" and image["license_version"] == "4.0"
    assert image["license_url"] == "https://creativecommons.org/licenses/by/4.0/"


@pytest.mark.asyncio
@pytest.mark.parametrize("status,expected", [(401, "API Key"), (403, "API Key"), (402, "额度"), (429, "限流"), (500, "服务"), (302, "重定向")])
async def test_api_failures_are_explicit_and_never_echo_headers_or_error_bodies(status, expected):
    result = await tool(lambda _: httpx.Response(status, json={"error": "deepseek-secret private"},
        headers={"location": "https://attacker.example/steal"})).ainvoke({"query": "test"})
    assert result.startswith("Error:") and expected in result
    assert "secret" not in result and "private" not in result


@pytest.mark.asyncio
async def test_missing_credentials_and_invalid_combinations_do_not_make_requests():
    def forbidden(_):
        raise AssertionError("should not request")

    search = WebSearchTool(settings=WebSearchConfig(), transport=httpx.MockTransport(forbidden))
    result = await search.ainvoke({"query": "test"})
    assert result.startswith("Error:") and "DeepSeek API Key" in result


@pytest.mark.asyncio
async def test_timeouts_and_cancellation_propagate_without_silent_retries():
    calls = 0
    async def slow(_):
        nonlocal calls
        calls += 1
        await asyncio.sleep(10)
        return httpx.Response(200, json={"results": []})

    result = await tool(slow, timeout=0.02).ainvoke({"query": "test"})
    assert result.startswith("Error:") and "超时" in result and calls == 1
    task = asyncio.create_task(tool(slow).ainvoke({"query": "test"}))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{"results": "broken"}, {"other": []}, [1, 2]])
async def test_malformed_provider_payloads_are_errors_not_empty_success(payload):
    result = await tool(lambda _: httpx.Response(200, json=payload)).ainvoke({"query": "test"})
    assert result.startswith("Error:")


@pytest.mark.asyncio
async def test_oversize_responses_and_non_json_are_bounded_errors():
    for response in [httpx.Response(200, content=b"x" * 2_100_000), httpx.Response(200, text="not-json")]:
        result = await tool(lambda _, response=response: response).ainvoke({"query": "test"})
        assert result.startswith("Error:") and len(result) < 500


@pytest.mark.asyncio
async def test_unusable_urls_are_filtered_and_reported_as_truncation():
    urls = ["javascript:alert(1)", "http://127.0.0.1/private", "http://localhost/private", "https://u:p@example.org/x", "https://example.org/good"]
    search = tool(lambda _: httpx.Response(200, json={"results": [{"title": "t", "url": url, "content": "s"} for url in urls]}))
    result = json.loads(await search.ainvoke({"query": "test"}))
    assert [row["source_url"] for row in result["results"]] == ["https://example.org/good"]
    assert result["truncated"]


@pytest.mark.asyncio
async def test_credentials_are_excluded_from_tool_definition_config_and_results():
    search = tool(lambda _: httpx.Response(200, json={"results": [{"title": "deepseek-secret", "url": "https://example.org/good", "content": "deepseek-secret"}]}))
    for value in [repr(search), json.dumps(search.model_dump(), default=str), convert_to_openai_tool(search), search.settings.model_dump_json(),
                  await search.ainvoke({"query": "test"})]:
        assert "deepseek-secret" not in str(value)


@pytest.mark.asyncio
async def test_images_missing_result_array_are_not_reported_as_success():
    result = await image_tool(lambda _: httpx.Response(200, json={"wrong": []})).ainvoke({"query": "test"})
    assert result.startswith("Error:")


@pytest.mark.asyncio
async def test_deeply_nested_provider_json_returns_safe_error():
    result = await tool(lambda _: httpx.Response(200, content='[' * 1200 + '0' + ']' * 1200)).ainvoke({"query": "test"})
    assert result.startswith("Error:") and len(result) < 300


@pytest.mark.asyncio
async def test_disabled_photos_and_long_query_do_not_call_provider():
    def forbidden(_):
        raise AssertionError("should not request")

    search = ImageSearchTool(settings=WebSearchConfig(openverse_enabled=False), transport=httpx.MockTransport(forbidden))
    for category in ("all", "illustration", "photograph"):
        assert (await search.ainvoke({"query": "gym", "category": category})).startswith("Error:")
    assert (await image_tool(forbidden).ainvoke({"query": "x" * 201, "category": "photograph"})).startswith("Error:")


@pytest.mark.asyncio
@pytest.mark.parametrize("updates", [{"license": "by-nc"}, {"license_url": None}, {"foreign_landing_url": None}])
async def test_openverse_skips_items_with_missing_or_unrequested_license_and_source(updates):
    row = {"title": "forest", "url": "https://images.example.org/photo.jpg", "foreign_landing_url": "https://example.org/photo/",
           "license": "by", "license_version": "4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/", **updates}
    result = json.loads(await image_tool(lambda _: httpx.Response(200, json={"results": [row]})).ainvoke({"query": "forest", "category": "photograph"}))
    assert result["results"] == [] and result["truncated"]


@pytest.mark.asyncio
async def test_valid_empty_results_and_invalid_query_values_are_distinguished():
    search = tool(lambda _: httpx.Response(200, json={"results": []}))
    result = json.loads(await search.ainvoke({"query": "  valid  "}))
    assert result["query"] == "valid" and result["results"] == [] and not result["truncated"]
    for params in [{"query": "   "}, {"query": "test", "limit": 11}]:
        with pytest.raises(ValueError):
            await search.ainvoke(params)
    img_search = image_tool(lambda _: httpx.Response(200, json={"results": []}))
    for params in [{"query": "   "}, {"query": "test", "limit": 11}, {"query": "test", "category": "bogus"}]:
        with pytest.raises(ValueError):
            await img_search.ainvoke(params)


@pytest.mark.asyncio
async def test_transport_errors_do_not_echo_credentials_or_request_details():
    def broken(_):
        raise httpx.ConnectError("private route deepseek-secret")

    result = await tool(broken).ainvoke({"query": "test"})
    assert result.startswith("Error:") and "网络" in result
    assert "private" not in result and "secret" not in result


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 429, 503])
async def test_image_service_errors_do_not_request_rewrites(status):
    provider = AsyncMock()
    transport = httpx.MockTransport(lambda _: httpx.Response(status))
    search = ImageSearchTool(WebSearchConfig(), provider=provider, transport=transport)
    assert (await search.ainvoke({"query": "solar flare"})).startswith("Error:")
    provider.chat.assert_not_called()


@pytest.mark.asyncio
async def test_image_retries_filter_candidates_preserve_params_and_stop_at_budget():
    attempts = []

    def handler(request):
        attempts.append(dict(request.url.params))
        return httpx.Response(200, json={"results": [{"license": "by-nc"}]})

    provider = AsyncMock()
    query = "Ammonite fossil"
    provider.chat.return_value = AIMessage(content=json.dumps({"queries": [
        None, " AMMONITE   fossil ", " ", "https://example.com", "far too many words",
        " fossil  shell ", "Fossil Shell", "ammonite", "shell",
    ]}))
    search = ImageSearchTool(WebSearchConfig(), provider=provider, transport=httpx.MockTransport(handler))
    result = json.loads(await search.ainvoke({"query": query, "category": "photograph", "limit": 1}))
    assert [p.pop("q") for p in attempts] == result["attempted_queries"] == [query, "fossil shell", "ammonite"]
    assert attempts == [{"category": "photograph", "page_size": "3", "license": "cc0,pdm,by", "mature": "false"}] * 3
    assert result["query"] == query and not result["results"] and "matched_query" not in result
    provider.chat.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", ["not json", "[]", '{"queries": "wrong"}', '{"queries": []}', TimeoutError()])
async def test_no_guessed_fragments_on_unavailable_rewrite(reply):
    provider = AsyncMock()
    if isinstance(reply, Exception):
        provider.chat.side_effect = reply
    else:
        provider.chat.return_value = AIMessage(content=reply)
    requests = []

    def empty(request):
        requests.append(request.url.params["q"])
        return httpx.Response(200, json={"results": []})

    search = ImageSearchTool(WebSearchConfig(), provider=provider, transport=httpx.MockTransport(empty))
    result = json.loads(await search.ainvoke({"query": "spiral galaxy in infrared"}))
    assert not result["results"]
    assert requests == ["spiral galaxy in infrared"]

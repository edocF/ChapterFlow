"""HTTP and URL handling shared by the client-side web tools."""

import asyncio
import ipaddress
import json
from urllib.parse import urlsplit

import httpx

DEEPSEEK_WEB_API = "https://api.deepseek.com/v1/tools"
MAX_RESPONSE_BYTES = 2_000_000


class WebApiError(Exception):
    pass


def public_http_url(value, *, max_chars: int = 2048) -> str | None:
    if not isinstance(value, str) or len(value) > max_chars or any(c in value for c in "\r\n\t"):
        return None
    try:
        parsed = urlsplit(value)
        _ = parsed.port
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme not in {"https", "http"} or not host or parsed.username is not None or parsed.password is not None:
            return None
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan")):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            if "." not in host:
                return None
        return value
    except ValueError:
        return None


async def request_json(method, url, *, headers, timeout_seconds, transport, **kwargs) -> dict:
    async with asyncio.timeout(timeout_seconds), httpx.AsyncClient(
        transport=transport, timeout=timeout_seconds, follow_redirects=False,
    ) as client, client.stream(method, url, headers=headers, **kwargs) as response:
        if response.status_code != 200:
            raise httpx.HTTPStatusError("Unexpected status", request=response.request, response=response)
        body = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
            body.extend(chunk)
            if len(body) > MAX_RESPONSE_BYTES:
                raise WebApiError("响应过大，已停止读取。")
        data = json.loads(body)
        if not isinstance(data, dict):
            raise WebApiError("API 响应必须是 JSON 对象。")
        return data

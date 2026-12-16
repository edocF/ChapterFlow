"""Resolve Openverse candidates and send short-lived image blocks to the main model."""

import asyncio
import base64
import ipaddress
import json
import socket
from collections.abc import Awaitable, Callable

import httpx
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from langgraph.types import StateSnapshot
from pydantic import BaseModel, Field, PrivateAttr

from chapterflow.agent.tools.web_api import public_http_url

MAX_IMAGE_BYTES = 3_000_000
FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")
PUBLIC_IMAGE_CDNS = {"api.openverse.org", "upload.wikimedia.org", "live.staticflickr.com"}


def current_turn(history):
    for index in range(len(history) - 1, -1, -1):
        message = history[index]
        if isinstance(message, HumanMessage) and not message.additional_kwargs.get("chapterflow_internal"):
            return history[index + 1:]
    return []


def image_media_type(data: bytes | bytearray) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("Unsupported image format")


async def load_image_data(url: str) -> str:
    """Fetch bounded public bytes or hand the original URL to the vision provider."""
    async with asyncio.timeout(12), httpx.AsyncClient(
        trust_env=False, follow_redirects=False, limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:
        for hop in range(3):
            if not public_http_url(url):
                raise ValueError("Invalid public image URL")
            target = httpx.URL(url)
            if target.port not in (None, 80, 443):
                raise ValueError("Unsupported image port")
            hostname = target.raw_host.decode("ascii")
            port = target.port or (443 if target.scheme == "https" else 80)
            addresses = await asyncio.get_running_loop().getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
            ips = [ipaddress.ip_address(row[4][0]) for row in addresses]
            # Some proxy clients give public hosts synthetic DNS addresses. Leave
            # fetching those original search URLs to the vision provider.
            fake_ip = bool(ips) and all(ip in FAKE_IP_NETWORK for ip in ips)
            if fake_ip:
                if target.scheme != "https" or target.port not in (None, 443):
                    raise ValueError("Image proxy requires HTTPS")
                if hostname not in PUBLIC_IMAGE_CDNS:
                    if hop != 0 or target.path.lower().endswith(".svg"):
                        raise ValueError("SVG needs a raster preview or redirect left the image CDN")
                    return url
            elif not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
                raise ValueError("Image URL resolved outside the public internet")
            host = target.netloc.decode("ascii")
            async with client.stream(
                "GET", target.copy_with(host=str(ips[0])), headers={"Host": host, "Accept-Encoding": "identity",
                                                                    "User-Agent": "ChapterFlow/0.1 (image preview)"},
                extensions={"sni_hostname": hostname},
            ) as response:
                if response.is_redirect and (location := response.headers.get("location")):
                    url = str(target.join(location))
                    continue
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_raw(chunk_size=64 * 1024):
                    data.extend(chunk)
                    if len(data) > MAX_IMAGE_BYTES:
                        raise ValueError("Image exceeds preview size limit")
                mime = image_media_type(data)
                return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
        raise ValueError("Too many image redirects")


class InspectImageInput(BaseModel):
    image_urls: list[str] = Field(min_length=1, max_length=3, description="Original image_url values from this turn's image_search results.")


class InspectImageTool(BaseTool):
    name: str = "inspect_image"
    description: str = "View up to three images returned by this turn's image_search tool. Inspect the actual pictures against the chapter context before choosing an image and writing its alt text."
    args_schema: ArgsSchema | None = InspectImageInput
    _inspect_state: Callable[[str], Awaitable[StateSnapshot]] = PrivateAttr()
    _supports_vision: bool = PrivateAttr()

    def __init__(self, *, inspect_state, model):
        super().__init__()
        self._inspect_state = inspect_state
        self._supports_vision = model in {"deepseek-flash", "deepseek/deepseek-flash"}

    def _run(self, **kwargs):
        raise NotImplementedError("Use inspect_image through ainvoke")

    async def _arun(self, image_urls: list[str], *, config: RunnableConfig) -> str:
        if not self._supports_vision:
            return "Error: 当前主模型未配置看图能力。"
        session = config.get("configurable", {}).get("thread_id", "")
        if not session.startswith("livingbook:"):
            return "Error: 当前会话没有章节搜图记录。"
        history = (await self._inspect_state(session)).values.get("messages", [])
        available = {}
        for message in reversed(current_turn(history)):
            if not isinstance(message, ToolMessage) or message.name != "image_search" or not isinstance(message.content, str):
                continue
            try:
                search = json.loads(message.content)
            except ValueError:
                continue
            if isinstance(search, dict) and search.get("provider") == "openverse":
                for item in search.get("results", []):
                    if original := public_http_url(item.get("image_url")):
                        available.setdefault(original, public_http_url(item.get("preview_url")) or original)
        results = []
        for number, url in enumerate(dict.fromkeys(image_urls), 1):
            if url in available:
                results.append({"number": number, "image_url": url, "preview_url": available[url], "status": "pending"})
            else:
                results.append({"number": number, "status": "unavailable", "reason": "Link was not returned by this turn's image_search."})
        return json.dumps({"images": results}, ensure_ascii=False)

    async def model_messages(self, messages):
        """Expand only the tool-reply batch waiting for the next assistant message."""
        recent = []
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if not isinstance(message, ToolMessage):
                break
            if message.name == self.name and isinstance(message.content, str):
                recent.append(index)
        if not recent:
            return messages, False, []
        receipts = []
        prepared = list(messages)
        has_images = False
        for index in reversed(recent):
            receipt = messages[index]
            try:
                payload = json.loads(receipt.content)
            except ValueError:
                continue
            rows = payload.get("images", []) if isinstance(payload, dict) else []
            items = await asyncio.gather(*(self._prepare(row) for row in rows))
            text = json.dumps({"images": [row for row, _ in items]}, ensure_ascii=False)
            receipts.append(receipt.model_copy(update={"content": text}))
            blocks: list[dict] = [{"type": "text", "text": text}]
            for row, image in items:
                if image:
                    blocks.append({"type": "text", "text": f"Candidate {row['number']}"})
                    blocks.append({"type": "image_url", "image_url": {"url": image, "detail": "high"}})
                    has_images = True
            prepared[index] = receipt.model_copy(update={"content": blocks if len(blocks) > 1 else text})
        return prepared, has_images, receipts

    @staticmethod
    def mark_delivery_failed(receipts):
        for receipt in receipts:
            payload = json.loads(receipt.content)
            for row in payload["images"]:
                if row["status"] in {"provider_fetch", "viewable"}:
                    row.update(status="unavailable", reason="Image preview could not be sent to the model.")
            receipt.content = json.dumps(payload, ensure_ascii=False)

    @staticmethod
    async def _prepare(row):
        if row["status"] != "pending":
            return row, None
        for url in dict.fromkeys((row["preview_url"], row["image_url"])):
            try:
                image = await load_image_data(url)
                status = "viewable" if image.startswith("data:") else "provider_fetch"
                return {**row, "status": status}, image
            except (TimeoutError, OSError, ValueError, httpx.HTTPError, httpx.InvalidURL):
                continue
        return {**row, "status": "unavailable", "reason": "Unable to download a supported image preview."}, None

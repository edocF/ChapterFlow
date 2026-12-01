"""Loopback-only developer preview of the real ContextBuilder output."""

import json
from datetime import datetime
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from chapterflow.agent.context import ContextBuilder
from chapterflow.prompts import TEMPLATES_DIR


def _digest(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


def build_snapshot(builder: ContextBuilder) -> dict:
    """Use the same sections, separators and templates as the agent; never call a model."""
    parts = builder.build_system_prompt_sections()
    versions = builder.prompt_metadata().get("prompt_versions", {})
    sections = []
    for section in parts:
        sources = []
        for source in section.sources:
            if source.startswith("prompt:"):
                name = source.removeprefix("prompt:")
                version = versions.get(name, "local")
                source = (
                    str(TEMPLATES_DIR / f"{name}.md")
                    if version == "local"
                    else f"Langfuse · {name} · v{version}"
                )
            sources.append(source)
        sections.append(
            {
                "key": section.key,
                "title": section.title,
                "content": section.content,
                "sources": sources,
                "char_count": len(section.content),
                "sha256": _digest(section.content),
            }
        )
    system_prompt = "\n\n---\n\n".join(section.content for section in parts)
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "workspace": str(builder.workspace.expanduser().resolve()),
        "system_prompt": system_prompt,
        "char_count": len(system_prompt),
        "sha256": _digest(system_prompt),
        "sections": sections,
        "environment": builder.build_environment_context(),
        "prompt_versions": versions,
    }


def create_server(builder: ContextBuilder, port: int = 8787) -> ThreadingHTTPServer:
    """Serve only the preview and explicit snapshots, never arbitrary filesystem paths."""
    page = Path(__file__).with_name("context_preview.html").read_bytes()
    snapshot_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/":
                self.send_body(200, "text/html; charset=utf-8", page)
                return
            if path not in ("/api/context", "/system-prompt.txt"):
                self.send_body(404, "text/plain; charset=utf-8", b"Not found")
                return
            try:
                with snapshot_lock:
                    snapshot = build_snapshot(builder)
            except Exception as exc:
                data = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
                self.send_body(500, "application/json; charset=utf-8", data)
                return
            if path == "/system-prompt.txt":
                self.send_body(
                    200, "text/plain; charset=utf-8", snapshot["system_prompt"].encode("utf-8")
                )
            else:
                data = json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
                self.send_body(200, "application/json; charset=utf-8", data)

        def send_body(self, status: int, content_type: str, data: bytes):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)

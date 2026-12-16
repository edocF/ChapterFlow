import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from chapterflow.api.app import create_app
from chapterflow.config import Config, Settings
from chapterflow.runtime.runner import AgentRuntime


class ScriptAgent:
    def __init__(self):
        self.entered = asyncio.Event()
        self.closed = False

    async def process_direct(self, content, session_key, *, on_progress=None):
        self.entered.set()
        if content == "wait":
            await asyncio.Event().wait()
        if on_progress:
            on_progress("message", text="progress")
        return f"answer:{content}"

    async def resume_direct(self, session_key, *, on_progress=None):
        return "resumed"

    async def close(self):
        self.closed = True


def settings():
    return Settings(
        database_url="postgresql+psycopg://invalid@127.0.0.1:1/unreachable",
        app_env="test",
        _env_file=None,
    )


@pytest.mark.asyncio
async def test_chapterflow_gateway_runs_replays_cancels_and_closes(tmp_path):
    agent = ScriptAgent()
    runtime = AgentRuntime(agent)
    app = create_app(settings(), runtime=runtime, config=Config(storage={"root": str(tmp_path)}, _env_file=None))
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            start = await client.post(
                "/turns", json={"session_key": "chapterflow:task:chapter", "message": "hello"}
            )
            assert start.status_code == 202
            assert start.headers["Content-Security-Policy"] == "frame-src 'self'"
            turn = start.json()
            await runtime.active_turn.wait()
            result = (await client.get(turn["result_url"])).json()
            assert result["status"] == "completed"
            assert result["result"] == "answer:hello"
            stream = await client.get(turn["events_url"])
            assert "event: turn_started" in stream.text
            assert "event: turn_finished" in stream.text
            replay = await client.get(turn["events_url"], headers={"Last-Event-ID": "0"})
            assert "event: turn_started" not in replay.text
            assert "event: turn_finished" in replay.text
            assert (await client.get("/api/chat/sessions/old/messages")).status_code == 404
            start = await client.post(
                "/turns", json={"session_key": "chapterflow:task:chapter", "message": "wait"}
            )
            await asyncio.sleep(0)
            cancelled = await client.post(start.json()["cancel_url"])
            assert cancelled.json()["turn"]["status"] == "cancelled"
            resumed = await client.post(
                "/turns", json={"session_key": "chapterflow:task:chapter", "resume": True}
            )
            await runtime.active_turn.wait()
            assert (await client.get(resumed.json()["result_url"])).json()["result"] == "resumed"
    assert agent.closed


@pytest.mark.asyncio
async def test_chapterflow_gateway_keeps_local_origin_policy(tmp_path):
    app = create_app(settings(), runtime=AgentRuntime(ScriptAgent()), config=Config(storage={"root": str(tmp_path)}, _env_file=None))
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            assert (
                await client.get("/health", headers={"Origin": "https://other.example"})
            ).status_code == 403
            assert (
                await client.get("/health", headers={"Origin": "http://127.0.0.1"})
            ).status_code == 200
            assert (
                await client.get("/health", headers={"Host": "other.example"})
            ).status_code == 400

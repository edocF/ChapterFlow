"""应用入口：创建应用、管理生命周期、配置中间件并注册路由。"""

import asyncio
import sqlite3
from collections import OrderedDict
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from chapterflow.api.book_routes import router as book_router
from chapterflow.api.research_routes import router as research_router
from chapterflow.api.routes import router
from chapterflow.config import Config, Settings, load_config
from chapterflow.livingbook.database import LibraryError, LibraryStore
from chapterflow.livingbook.service import BookService
from chapterflow.runtime.runner import AgentRuntime

UI_DIST = Path(__file__).resolve().parents[2] / "ui" / "dist"


def create_app(
    settings: Settings | None = None,
    *,
    runtime=None,
    config: Config | None = None,
    max_retained_turns=32,
    max_active_research_runs=4,
):
    if not 1 <= max_retained_turns <= 256:
        raise ValueError("max_retained_turns must be between 1 and 256")
    if max_active_research_runs < 1:
        raise ValueError("max_active_research_runs must be positive")
    product_settings = settings or Settings()  # type: ignore[call-arg]
    client_config = config or load_config()

    @asynccontextmanager
    async def lifespan(app):
        async with AsyncExitStack() as resources:
            library = LibraryStore(client_config.library_path)
            await library.setup()
            app.state.library = library
            active_runtime = runtime
            active_provider = getattr(active_runtime.agent, "provider", None) if active_runtime is not None else None
            if active_runtime is None:
                from chapterflow.agent.factory import make_provider
                from chapterflow.livingbook.agent import make_livingbook_agent
                from chapterflow.session.checkpoint import open_checkpointer
                from chapterflow.tracing import flush_langfuse, init_langfuse

                init_langfuse(client_config.langfuse)
                resources.callback(flush_langfuse)
                saver = await resources.enter_async_context(
                    open_checkpointer(client_config.checkpoint_path)
                )
                active_provider = make_provider(client_config) if client_config.get_api_key() else None
                agent = make_livingbook_agent(client_config, active_provider, saver, library, user_input=True)
                active_runtime = AgentRuntime(agent)
            resources.push_async_callback(active_runtime.agent.close)
            app.state.config = client_config
            app.state.provider = active_provider
            app.state.runtime = active_runtime
            app.state.turns = OrderedDict()
            app.state.research_runs = OrderedDict()
            app.state.control_lock = asyncio.Lock()
            app.state.books = BookService(client_config.storage_root, library, active_runtime, app.state.control_lock)
            app.state.storage_ready = True
            app.state.accepting = runtime is not None or bool(client_config.get_api_key())
            try:
                yield
            finally:
                app.state.accepting = False
                app.state.storage_ready = False
                for run in list(app.state.research_runs.values()):
                    if not run.done:
                        await run.cancel()
                await active_runtime.close()

    app = FastAPI(title="ChapterFlow", version="0.1.0", lifespan=lifespan)
    app.state.settings = product_settings
    app.state.max_retained_turns = max_retained_turns
    app.state.max_active_research_runs = max_active_research_runs

    @app.exception_handler(LibraryError)
    async def library_error(request, error):
        status = 404 if error.code in {"book_not_found", "chapter_not_found", "file_not_found"} else (
            409 if error.code in {"workspace_unavailable", "revision_conflict", "session_busy", "pending_execution", "idempotency_conflict", "version_conflict", "answer_required", "answer_conflict", "question_closed", "working_copy_changed", "feedback_source_changed"}
            else 503 if error.code in {"checkpoint_unavailable", "answer_not_stable"} else 422)
        return JSONResponse({"detail": {"code": error.code}}, status_code=status)

    @app.exception_handler(sqlite3.Error)
    async def storage_error(request, error):
        return JSONResponse({"detail": {"code": "storage_unavailable"}}, status_code=503)

    @app.middleware("http")
    async def local_origin(request, call_next):
        origin = request.headers.get("origin")
        if origin is not None and origin != str(request.base_url).rstrip("/"):
            return JSONResponse(
                {"detail": "Cross-origin requests are not allowed"}, status_code=403
            )
        response = await call_next(request)
        # Authored srcdoc experiments may run scripts, but must not navigate to external sites.
        response.headers["Content-Security-Policy"] = "frame-src 'self'"
        return response

    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"], www_redirect=False
    )
    app.include_router(router)
    app.include_router(book_router)
    app.include_router(research_router)

    @app.get("/health/live", tags=["system"])
    async def health():
        return {"status": "ok", "service": "chapterflow", "environment": product_settings.app_env}

    if UI_DIST.is_dir():
        app.mount("/", StaticFiles(directory=UI_DIST, html=True), name="ui")
    return app

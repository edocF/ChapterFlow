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
):
    if not 1 <= max_retained_turns <= 256:
        raise ValueError("max_retained_turns must be between 1 and 256")
    product_settings = settings or Settings()  # type: ignore[call-arg]
    client_config = config or load_config()

    @asynccontextmanager
    async def lifespan(app):
        async with AsyncExitStack() as resources:
            library = LibraryStore(client_config.library_path)
            await library.setup()
            app.state.library = library
            active_runtime = runtime
            active_model = getattr(active_runtime.agent, "chat_model", None) if active_runtime is not None else None
            authoring_workflow = None
            course_lead = None
            if active_runtime is None:
                from chapterflow.agent.factory import make_chat_model
                from chapterflow.agent.tools.search import WebSearchTool
                from chapterflow.agent.tools.web import WebFetchTool
                from chapterflow.authoring.course_lead import CourseLeadAgent
                from chapterflow.authoring.workflow import AuthoringWorkflow
                from chapterflow.session.checkpoint import open_checkpointer
                from chapterflow.tracing import flush_langfuse, init_langfuse

                init_langfuse(client_config.langfuse)
                resources.callback(flush_langfuse)
                saver = await resources.enter_async_context(
                    open_checkpointer(client_config.checkpoint_path)
                )
                active_model = make_chat_model(client_config) if client_config.get_api_key() else None
                search_cfg = client_config.tools.web.search
                fetch_cfg = client_config.tools.web.fetch
                search_tool = WebSearchTool(settings=search_cfg) if search_cfg.text_provider else None
                fetch_tool = WebFetchTool(
                    manager=None,
                    chat_model=active_model,
                    timeout=fetch_cfg.timeout,
                    max_chars=fetch_cfg.max_chars,
                    deepseek_api_key=search_cfg.deepseek_api_key,
                )
                authoring_workflow = AuthoringWorkflow(
                    artifact_root=client_config.storage_root,
                    chat_model=active_model,
                    checkpointer=saver,
                    store=library,
                    search_tool=search_tool,
                    fetch_tool=fetch_tool,
                    tool_folding=client_config.agents.defaults.tool_folding,
                )
                course_lead = CourseLeadAgent(
                    artifact_root=client_config.storage_root,
                    chat_model=active_model,
                    checkpointer=saver,
                    store=library,
                    workflow=authoring_workflow,
                    model_name=client_config.agents.defaults.model,
                    max_iterations=client_config.agents.defaults.max_tool_iterations,
                    user_input=True,
                    user_input_prefix="livingbook:",
                )
                active_runtime = AgentRuntime(course_lead)
            resources.push_async_callback(active_runtime.agent.close)
            app.state.config = client_config
            app.state.chat_model = active_model
            app.state.runtime = active_runtime
            app.state.turns = OrderedDict()
            app.state.control_lock = asyncio.Lock()
            app.state.books = BookService(
                client_config.storage_root,
                library,
                active_runtime,
                app.state.control_lock,
                authoring_workflow=authoring_workflow,
                course_lead=course_lead,
            )
            app.state.storage_ready = True
            app.state.accepting = runtime is not None or bool(client_config.get_api_key())
            try:
                yield
            finally:
                app.state.accepting = False
                app.state.storage_ready = False
                await active_runtime.close()

    app = FastAPI(title="ChapterFlow", version="0.1.0", lifespan=lifespan)
    app.state.settings = product_settings
    app.state.max_retained_turns = max_retained_turns

    @app.exception_handler(LibraryError)
    async def library_error(request, error):
        status = 404 if error.code in {"book_not_found", "chapter_not_found", "file_not_found"} else (
            409 if error.code in {"workspace_unavailable", "revision_conflict", "session_busy", "pending_execution", "idempotency_conflict", "version_conflict", "answer_required", "answer_conflict", "question_closed", "working_copy_changed"}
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

    @app.get("/health/live", tags=["system"])
    async def health():
        return {"status": "ok", "service": "chapterflow", "environment": product_settings.app_env}

    if UI_DIST.is_dir():
        app.mount("/", StaticFiles(directory=UI_DIST, html=True), name="ui")
    return app

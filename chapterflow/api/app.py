"""应用入口：创建应用、管理生命周期、配置中间件并注册路由。"""

from collections import OrderedDict
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from chapterflow.api.routes import router
from chapterflow.config import Config, Settings, load_config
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
        if runtime is None and not (
            client_config.get_api_key() and client_config.checkpoint.postgres_dsn.get_secret_value()
        ):
            app.state.accepting = False
            yield
            return
        async with AsyncExitStack() as resources:
            active_runtime = runtime
            if active_runtime is None:
                from chapterflow.agent.factory import make_agent, make_provider
                from chapterflow.session.checkpoint import open_checkpointer, require_postgres_dsn
                from chapterflow.tracing import flush_langfuse, init_langfuse

                init_langfuse(client_config.langfuse)
                resources.callback(flush_langfuse)
                saver = await resources.enter_async_context(
                    open_checkpointer(require_postgres_dsn(client_config))
                )
                agent = make_agent(client_config, make_provider(client_config), saver)
                active_runtime = AgentRuntime(agent)
            resources.push_async_callback(active_runtime.agent.close)
            app.state.runtime = active_runtime
            app.state.turns = OrderedDict()
            app.state.accepting = True
            try:
                yield
            finally:
                app.state.accepting = False
                await active_runtime.close()

    app = FastAPI(title="ChapterFlow", version="0.1.0", lifespan=lifespan)
    app.state.settings = product_settings
    app.state.max_retained_turns = max_retained_turns

    @app.middleware("http")
    async def local_origin(request, call_next):
        origin = request.headers.get("origin")
        if origin is not None and origin != str(request.base_url).rstrip("/"):
            return JSONResponse(
                {"detail": "Cross-origin requests are not allowed"}, status_code=403
            )
        return await call_next(request)

    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"], www_redirect=False
    )
    app.include_router(router)

    @app.get("/health/live", tags=["system"])
    async def health():
        return {"status": "ok", "service": "chapterflow", "environment": product_settings.app_env}

    if UI_DIST.is_dir():
        app.mount("/", StaticFiles(directory=UI_DIST, html=True), name="ui")
    return app

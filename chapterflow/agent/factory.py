"""CLI 和 HTTP 共用的构造入口，业务逻辑仍在 AgentLoop。"""

from chapterflow.errors import UserFacingValueError


def make_provider(config):
    from chapterflow.providers.openai_compat_provider import OpenAICompatProvider

    api_key = config.get_api_key()
    if not api_key:
        raise UserFacingValueError(
            "No model API key configured; check providers in ~/.chapterflow/config.json"
        )
    return OpenAICompatProvider(
        api_key=api_key, api_base=config.get_api_base(), default_model=config.agents.defaults.model
    )


def make_agent(config, provider, checkpointer):
    from chapterflow.agent.loop import AgentLoop
    from chapterflow.sandbox.manager import SandboxManager
    from chapterflow.session.checkpoint import require_postgres_dsn
    from chapterflow.session.lock import SessionGuard

    defaults = config.agents.defaults
    return AgentLoop(
        provider=provider,
        workspace=config.workspace_path,
        model=defaults.model,
        max_iterations=defaults.max_tool_iterations,
        max_tokens=defaults.max_tokens,
        temperature=defaults.temperature,
        checkpointer=checkpointer,
        tools_config=config.tools,
        sandbox=SandboxManager(config.sandbox, config.workspace_path),
        session_guard=SessionGuard(require_postgres_dsn(config)),
    )

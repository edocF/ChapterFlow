"""CLI 和 HTTP 共用的构造入口，业务逻辑仍在 AgentLoop。"""

from chapterflow.errors import UserFacingValueError


def make_provider(config, *, max_retries=None):
    from chapterflow.providers.openai_compat_provider import OpenAICompatProvider

    api_key = config.get_api_key()
    if not api_key:
        raise UserFacingValueError(
            "No model API key configured; check providers in ~/.chapterflow/config.json"
        )
    return OpenAICompatProvider(
        api_key=api_key, api_base=config.get_api_base(), default_model=config.agents.defaults.model, max_retries=max_retries
    )


def make_agent(config, provider, checkpointer, *, identity_prompt: str | None = None, sandbox=None, completion=None, user_input=False):
    from chapterflow.agent.loop import AgentLoop
    from chapterflow.sandbox.manager import SandboxManager
    from chapterflow.session.lock import SessionGuard

    defaults = config.agents.defaults
    return AgentLoop(
        provider=provider,
        workspace=config.workspace_path,
        model=defaults.model,
        max_iterations=defaults.max_tool_iterations,
        tool_folding=defaults.tool_folding,
        todo=defaults.todo,
        max_tokens=defaults.max_tokens,
        temperature=defaults.temperature,
        checkpointer=checkpointer,
        tools_config=config.tools,
        sandbox=sandbox or SandboxManager(config.sandbox, config.workspace_path, storage_root=config.storage_root),
        session_guard=SessionGuard(),
        identity_prompt=defaults.identity_prompt if identity_prompt is None else identity_prompt,
        completion=completion,
        user_input=user_input,
    )

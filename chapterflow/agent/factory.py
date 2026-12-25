"""HTTP 服务共用的构造入口：装配 BaseChatModel 与 AgentLoop。"""

from chapterflow.providers.chat_model import make_chat_model

__all__ = ["make_agent", "make_chat_model"]


def make_agent(
    config,
    chat_model,
    checkpointer,
    *,
    identity_prompt: str | None = None,
    sandbox=None,
    completion=None,
    user_input: bool = False,
    user_input_prefix: str | None = None,
    extra_tools=(),
):
    from chapterflow.agent.loop import AgentLoop
    from chapterflow.sandbox.manager import SandboxManager
    from chapterflow.session.lock import SessionGuard

    defaults = config.agents.defaults
    return AgentLoop(
        chat_model=chat_model,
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
        user_input_prefix=user_input_prefix,
        extra_tools=extra_tools,
    )

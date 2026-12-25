"""Livingbook 角色装配：沿用通用 Agent，注入文件检查、发布与看图工具后一次性编译图。"""

from chapterflow.agent.factory import make_agent
from chapterflow.agent.tools.filesystem import EditFileTool, WriteFileTool
from chapterflow.agent.tools.inspect_image import InspectImageTool
from chapterflow.livingbook.completion import BookCompletion
from chapterflow.livingbook.files import BookFiles
from chapterflow.livingbook.publish_tool import PublishBookTool
from chapterflow.sandbox.manager import SandboxManager


async def _uninitialized_inspect_state(session: str):
    raise RuntimeError(f"Agent state inspection unavailable for {session}")


def make_livingbook_agent(
    config,
    chat_model,
    checkpointer,
    store,
    *,
    identity_prompt=None,
    sandbox=None,
    user_input: bool = False,
):
    sandbox = sandbox or SandboxManager(config.sandbox, config.workspace_path, storage_root=config.storage_root)
    files = BookFiles(sandbox)
    extra_tools = [
        WriteFileTool(manager=files),
        EditFileTool(manager=files),
        PublishBookTool(manager=sandbox, store=store),
    ]
    inspect_tool = None
    if checkpointer is not None and config.tools.web.search.openverse_enabled:
        inspect_tool = InspectImageTool(
            inspect_state=_uninitialized_inspect_state,
            model=config.agents.defaults.model,
        )
        extra_tools.append(inspect_tool)

    agent = make_agent(
        config,
        chat_model,
        checkpointer,
        identity_prompt=identity_prompt,
        sandbox=sandbox,
        completion=BookCompletion(sandbox, store),
        user_input=user_input,
        user_input_prefix="livingbook:" if user_input else None,
        extra_tools=extra_tools,
    )
    if inspect_tool is not None:
        inspect_tool._inspect_state = agent.inspect_state
    return agent

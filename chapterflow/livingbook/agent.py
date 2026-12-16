"""Livingbook 角色装配：沿用通用 Agent，注入文件检查与完成条件。"""

from chapterflow.agent.factory import make_agent
from chapterflow.agent.tools.deep_search import DeepSearchTool
from chapterflow.agent.tools.filesystem import EditFileTool, WriteFileTool
from chapterflow.agent.tools.inspect_image import InspectImageTool
from chapterflow.agent.user_input import UserInput
from chapterflow.livingbook.completion import BookCompletion
from chapterflow.livingbook.files import BookFiles
from chapterflow.livingbook.publish_tool import PublishBookTool
from chapterflow.sandbox.manager import SandboxManager


def make_livingbook_agent(config, provider, checkpointer, store, *, identity_prompt=None, sandbox=None, user_input=False):
    sandbox = sandbox or SandboxManager(config.sandbox, config.workspace_path, storage_root=config.storage_root)
    agent = make_agent(config, provider, checkpointer, identity_prompt=identity_prompt, sandbox=sandbox,
                       completion=BookCompletion(sandbox, store), user_input=user_input)
    files = BookFiles(sandbox)
    if user_input:
        # Only book sessions expose a durable question UI and answer route.
        agent.user_input = UserInput(agent, session_prefix="livingbook:")
    agent.tools.register(WriteFileTool(manager=files))
    agent.tools.register(EditFileTool(manager=files))
    agent.tools.register(PublishBookTool(manager=sandbox, store=store))
    if checkpointer is not None and config.tools.web.search.openverse_enabled:
        agent.tools.register(InspectImageTool(inspect_state=agent.inspect_state, model=agent.model))
    if provider is not None:
        search_cfg = config.tools.web.search
        search_tool = agent.tools.get("web_search") if search_cfg.text_provider else None
        rcfg = config.tools.research
        fetch_tool = agent.tools.get("web_fetch")
        agent.tools.register(
            DeepSearchTool(
                manager=sandbox,
                provider=provider,
                search_tool=search_tool,
                fetch_tool=fetch_tool,
                planner_model=rcfg.planner_model or agent.model,
                worker_model=rcfg.worker_model or agent.model,
                research_config=rcfg,
            )
        )
    return agent

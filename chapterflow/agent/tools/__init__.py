"""Agent tools module.

nanobot 的自定义 Tool 基类在这里不再需要, LangChain 的 BaseTool 已经包含了:
    Tool.name / description / parameters  ->  BaseTool 的同名字段 (parameters 换成 Pydantic args_schema)
    Tool.execute(**kwargs)               ->  BaseTool._arun(**kwargs)  (同步版是 _run)
    Tool.validate_params()               ->  Pydantic 在 ainvoke 时自动校验
    Tool.to_schema()                     ->  直接把 BaseTool 交给 llm.bind_tools()
    ToolRegistry                         ->  仍然保留 (LangChain 没有等价物), 见 registry.py
"""

from chapterflow.agent.tools.registry import ToolRegistry

__all__ = ["ToolRegistry"]

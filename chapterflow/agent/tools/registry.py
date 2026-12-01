"""工具注册与执行。参数由 LangChain 校验，执行错误转换成模型可读的结果。"""

from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool


class ToolRegistry:
    """按名称管理 LangChain 工具。"""

    def __init__(self):
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        """Register a tool."""
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> None:
        """Unregister a tool by name."""
        self._tools.pop(name, None)

    def get(self, name: str) -> BaseTool | None:
        """Get a tool by name."""
        return self._tools.get(name)

    def has(self, name: str) -> bool:
        """Check if a tool is registered."""
        return name in self._tools

    def get_definitions(self) -> list[BaseTool]:
        """Get all registered tools (pass directly to provider.chat / llm.bind_tools)."""
        return list(self._tools.values())

    async def execute(
        self, name: str, params: dict[str, Any], config: RunnableConfig | None = None
    ) -> str:
        """执行工具并传递追踪 config；普通工具错误转换成结果字符串。"""
        tool = self.get(name)
        if tool is None:
            return f"Error: Tool '{name}' not found"
        try:
            result = await tool.ainvoke(params, config=config)
            if not isinstance(result, str):
                result = str(result)
            return result
        except Exception as e:
            return f"Error executing {name}: {e}"

    @property
    def tool_names(self) -> list[str]:
        """Get list of registered tool names."""
        return list(self._tools.keys())

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: str) -> bool:
        return name in self._tools

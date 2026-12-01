"""沙箱工具共用的依赖注入与异步约定。"""

from typing import Any

from langchain_core.tools import BaseTool
from pydantic import Field


class SandboxTool(BaseTool):
    manager: Any = Field(exclude=True, repr=False)

    def _run(self, *args, **kwargs):
        raise NotImplementedError("Use sandbox tools through ainvoke")

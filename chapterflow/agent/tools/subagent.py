"""父 Agent 的后台委托工具：启动返回 ID，随后等待并领取结果。"""

import json
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field


class SpawnSubagentInput(BaseModel):
    task: str = Field(
        min_length=1,
        max_length=8000,
        description="A self-contained read-only task with relevant /workspace paths and required findings. The child does not see this conversation.",
    )


class SpawnSubagentTool(BaseTool):
    name: str = "spawn_subagent"
    description: str = (
        "Start a read-only sub-agent in the background and immediately return its task_id. "
        "Continue independent work, then collect the result with wait_subagent before your final answer. "
        "At most four children per parent turn; each can only list/read this session sandbox. "
        "Children cannot write, execute commands, browse the web, or spawn more children."
    )
    args_schema: ArgsSchema | None = SpawnSubagentInput
    group: Any = Field(exclude=True, repr=False)

    def _run(self, *args, **kwargs):
        raise NotImplementedError("Use sub-agent tools through ainvoke")

    async def _arun(self, task: str, *, config: RunnableConfig) -> str:
        task_id = self.group.start(task, config=config)
        return json.dumps(
            {
                "task_id": task_id,
                "status": "running",
                "next": "Continue your work, then call wait_subagent.",
            }
        )


class WaitSubagentInput(BaseModel):
    task_id: str = Field(
        min_length=1, description="The task_id returned by spawn_subagent in this parent turn."
    )


class WaitSubagentTool(BaseTool):
    name: str = "wait_subagent"
    description: str = "Wait for one background child and collect its final result. Other children keep running while you wait."
    args_schema: ArgsSchema | None = WaitSubagentInput
    group: Any = Field(exclude=True, repr=False)

    def _run(self, *args, **kwargs):
        raise NotImplementedError("Use sub-agent tools through ainvoke")

    async def _arun(self, task_id: str) -> str:
        return await self.group.wait(task_id)

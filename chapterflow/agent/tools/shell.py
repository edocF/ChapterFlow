"""命令只在当前会话沙箱执行，不提供宿主回退。"""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field

from chapterflow.agent.tools.output import limit_output
from chapterflow.agent.tools.sandbox import SandboxTool


class ExecInput(BaseModel):
    command: str = Field(
        min_length=1, description="Linux shell command inside the session sandbox."
    )
    working_dir: str | None = Field(
        default=None, description="Directory under /workspace; defaults to /workspace."
    )


class ExecTool(SandboxTool):
    name: str = "exec"
    description: str = (
        "Run a command in this session's Linux sandbox; returns exit code, stdout and stderr."
    )
    args_schema: ArgsSchema | None = ExecInput
    timeout: float = Field(default=60, gt=0)
    max_output_chars: int = Field(default=10_000, ge=256)

    async def _arun(
        self, command: str, working_dir: str | None = None, *, config: RunnableConfig
    ) -> str:
        try:
            result = await self.manager.run(
                config,
                command,
                working_dir,
                timeout=self.timeout,
                output_limit=self.max_output_chars,
            )
            parts = [
                f"Exit code: {result.exit_code if result.exit_code is not None else 'unknown'}"
            ]
            parts.extend(item.text for item in result.logs.stdout)
            if result.logs.stderr:
                parts.append("STDERR:\n" + "".join(item.text for item in result.logs.stderr))
            if result.error is not None:
                parts.append(f"Error: {result.error.name}: {result.error.value}")
            return limit_output("\n".join(parts), self.max_output_chars)
        except Exception as error:
            return limit_output(f"Error executing command: {error}", self.max_output_chars)

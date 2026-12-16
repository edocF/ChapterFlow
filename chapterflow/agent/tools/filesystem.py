"""任务文件工具：沙箱后端，保留分页、行号和精确编辑反馈。"""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field

from chapterflow.agent.tools.output import limit_output
from chapterflow.agent.tools.sandbox import SandboxTool

DEFAULT_READ_LIMIT = 2000
MAX_READ_CHARS = 128_000


def _number_lines(lines: list[str], start: int) -> str:
    return "\n".join(f"{start + i}| {line}" for i, line in enumerate(lines))


def format_read(content: str, path: str, offset: int = 1, limit: int | None = None) -> str:
    lines = content.splitlines()
    if not lines:
        return f"(empty file: {path})"
    if offset > len(lines):
        return f"Error: offset {offset} is beyond end of file ({len(lines)} lines)"
    selected = lines[offset - 1 : offset - 1 + (limit or DEFAULT_READ_LIMIT)]
    result = _number_lines(selected, offset)
    end = offset + len(selected) - 1
    if end < len(lines):
        result += (
            f"\n\n(Showing lines {offset}-{end} of {len(lines)}. Use offset={end + 1} to continue.)"
        )
    return limit_output(result, MAX_READ_CHARS)


class ReadFileInput(BaseModel):
    path: str = Field(description="Sandbox text file under /workspace, /skills or /memory.")
    offset: int = Field(default=1, ge=1, description="1-based starting line.")
    limit: int | None = Field(default=None, ge=1, description="Maximum lines; defaults to 2000.")


class ReadFileTool(SandboxTool):
    name: str = "read_file"
    description: str = "Read a sandbox text file with line numbers and pagination. Task files: /workspace; read-only skills: /skills; read-only memory: /memory."
    args_schema: ArgsSchema | None = ReadFileInput

    async def _arun(
        self, path: str, offset: int = 1, limit: int | None = None, *, config: RunnableConfig
    ) -> str:
        try:
            result = await self.manager.filesystem(config, "read", path=path)
            return format_read(result["content"], path, offset, limit)
        except Exception as error:
            return limit_output(f"Error reading file: {error}", MAX_READ_CHARS)


class WriteFileInput(BaseModel):
    path: str = Field(description="Destination under /workspace; parent directories are created.")
    content: str = Field(
        max_length=64_000, description="UTF-8 text to write; operation input is limited to 64 KiB."
    )


class WriteFileTool(SandboxTool):
    name: str = "write_file"
    description: str = "Create or overwrite a task file under /workspace. No prior read required. Replaces the entire file; use edit_file for partial changes."
    args_schema: ArgsSchema | None = WriteFileInput

    async def _arun(self, path: str, content: str, *, config: RunnableConfig) -> str:
        try:
            await self.manager.filesystem(config, "write", path=path, content=content)
            return f"Successfully wrote {len(content.splitlines())} lines ({len(content)} chars) to {path}"
        except Exception as error:
            return limit_output(f"Error writing file: {error}", 10_000)


class EditFileInput(BaseModel):
    path: str = Field(description="Task file under /workspace.")
    old_text: str = Field(
        min_length=1, description="Exact text that must match once; omit displayed line prefixes."
    )
    new_text: str = Field(description="Replacement text; empty string deletes the matched text.")


class EditFileTool(SandboxTool):
    name: str = "edit_file"
    description: str = "Replace one exact match in a sandbox task file and show the edited lines."
    args_schema: ArgsSchema | None = EditFileInput

    async def _arun(
        self, path: str, old_text: str, new_text: str, *, config: RunnableConfig
    ) -> str:
        try:
            result = await self.manager.filesystem(
                config, "edit", path=path, old_text=old_text, new_text=new_text
            )
            line = result["line"]
            if result["added"] == 0:
                header = (
                    f"Successfully edited {path} (deleted at line {line}, +0/-{result['removed']})"
                )
            else:
                header = f"Successfully edited {path} (lines {line}-{line + result['added'] - 1}, +{result['added']}/-{result['removed']})"
            return limit_output(
                header + "\n" + _number_lines(result["snippet"], result["snippet_start"]), 10_000
            )
        except Exception as error:
            return limit_output(f"Error editing file: {error}", 10_000)


class ListDirInput(BaseModel):
    path: str = Field(description="Sandbox directory under /workspace, /skills or /memory.")


class ListDirTool(SandboxTool):
    name: str = "list_dir"
    description: str = "List the session sandbox's task directory, without following symlinks."
    args_schema: ArgsSchema | None = ListDirInput

    async def _arun(self, path: str, *, config: RunnableConfig) -> str:
        try:
            result = await self.manager.filesystem(config, "list", path=path)
            lines = [f"[{item['type']}] {item['name']}" for item in result["entries"]]
            if result.get("truncated"):
                lines.append("[Listing truncated after 500 entries]")
            return limit_output("\n".join(lines) or f"Directory {path} is empty", 10_000)
        except Exception as error:
            return limit_output(f"Error listing directory: {error}", 10_000)

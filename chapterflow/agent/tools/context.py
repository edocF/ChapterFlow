"""宿主上下文只读入口：接受登记的 context:// 引用，不接受宿主路径。"""

from pathlib import Path
from urllib.parse import urlsplit

from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field

from chapterflow.agent.skills import SkillsLoader
from chapterflow.agent.tools.filesystem import format_read


class ContextReadInput(BaseModel):
    path: str = Field(
        description="A context://skills/... or context://memory/... reference from the catalog."
    )
    offset: int = Field(default=1, ge=1)
    limit: int | None = Field(default=None, ge=1)


class ReadContextTool(BaseTool):
    name: str = "read_context"
    description: str = "Read registered skill or memory text from context:// references. Read-only; never accepts arbitrary host paths."
    args_schema: ArgsSchema | None = ContextReadInput
    workspace: Path = Field(exclude=True)

    def _resolve(self, reference):
        uri = urlsplit(reference)
        if (
            uri.scheme != "context"
            or uri.netloc not in ("skills", "memory")
            or uri.query
            or uri.fragment
        ):
            raise ValueError("Use a registered context://skills or context://memory reference")
        parts = uri.path.lstrip("/").split("/")
        if any(
            not part or part.startswith(".") or "\\" in part or ":" in part or "%" in part
            for part in parts
        ):
            raise ValueError("Invalid context reference")
        if uri.netloc == "memory":
            if len(parts) != 1 or parts[0] not in ("MEMORY.md", "memory_summary.md"):
                raise ValueError("Memory reference is not registered")
            root = (self.workspace / "memory").resolve()
            target = root / parts[0]
            if not root.is_relative_to(self.workspace.resolve()):
                raise ValueError("Context links cannot leave the registered directory")
        else:
            if len(parts) < 2:
                raise ValueError("Skill reference must include its document path")
            entries = {
                s["name"]: s
                for s in SkillsLoader(self.workspace).list_skills(filter_unavailable=False)
            }
            if parts[0] not in entries:
                raise ValueError("Skill is not registered")
            root = Path(entries[parts[0]]["path"]).parent.resolve()
            target = root.joinpath(*parts[1:])
        if not target.resolve().is_relative_to(root) or target.suffix.lower() not in (
            ".md",
            ".txt",
            ".json",
            ".yaml",
            ".yml",
            ".toml",
            ".py",
            ".sh",
            ".js",
            ".ts",
        ):
            raise ValueError("Context target is outside the registered text documents")
        return target

    def _run(self, path: str, offset: int = 1, limit: int | None = None) -> str:
        try:
            target = self._resolve(path)
            with target.open("rb") as stream:
                data = stream.read(262_145)
            if len(data) > 262_144:
                raise ValueError("Context document exceeds the 256 KiB limit")
            return format_read(data.decode("utf-8"), path, offset, limit)
        except Exception as error:
            return f"Error reading context: {type(error).__name__}: {error}"

    async def _arun(self, path: str, offset: int = 1, limit: int | None = None) -> str:
        return self._run(path, offset, limit)

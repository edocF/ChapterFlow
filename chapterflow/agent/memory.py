"""文件型长期记忆：短索引随上下文加载，详细正文由工具按需读取。"""

from pathlib import Path

from chapterflow.prompts import load_prompt
from chapterflow.utils.helpers import ensure_dir, truncate_with_notice

MEMORY_SUMMARY_MAX_CHARS = 4_000


class MemoryStore:
    """Long-term MEMORY.md + always-loaded memory_summary.md."""

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.memory_dir = ensure_dir(workspace / "memory")
        self.memory_file = self.memory_dir / "MEMORY.md"
        self.summary_file = self.memory_dir / "memory_summary.md"

    def read_long_term(self) -> str:
        """Read long-term memory (MEMORY.md)."""
        if self.memory_file.exists():
            return self.memory_file.read_text(encoding="utf-8")
        return ""

    def write_long_term(self, content: str) -> None:
        """Overwrite long-term memory (MEMORY.md)."""
        self.memory_file.write_text(content, encoding="utf-8")

    def read_summary(self) -> str:
        """Read the always-loaded memory index (memory_summary.md)."""
        if self.summary_file.exists():
            return self.summary_file.read_text(encoding="utf-8")
        return ""

    def write_summary(self, content: str) -> None:
        """Overwrite the memory index (memory_summary.md)."""
        self.summary_file.write_text(content, encoding="utf-8")

    def get_memory_context(self) -> str:
        """
        Memory block for the system prompt.

        Layout (Codex read path, adapted):
          <memory>
          usage rules
          <memory_summary> index, truncated to MEMORY_SUMMARY_MAX_CHARS </memory_summary>
          <memory_files> paths to read on demand </memory_files>
          </memory>

        Without memory_summary.md, falls back to the head of MEMORY.md so old
        workspaces still get their long-term memory.
        """
        instructions = load_prompt(
            "memory-instructions", required_variables=("context_read_tool",)
        ).compile(
            memory_dir="context://memory",
            context_read_tool="read_context",
            summary_max_chars=MEMORY_SUMMARY_MAX_CHARS,
        )
        parts = [instructions]
        self.context_sources: list[str] = []

        summary = self.read_summary().strip()
        source = self.summary_file
        if not summary:
            summary = self.read_long_term().strip()
            source = self.memory_file
        if summary:
            self.context_sources.append(str(source))
            reference = f"context://memory/{source.name}"
            summary = truncate_with_notice(summary, MEMORY_SUMMARY_MAX_CHARS, reference)
            parts.append(f'<memory_summary source="{reference}">\n{summary}\n</memory_summary>')

        if self.memory_file.exists():
            if str(self.memory_file) not in self.context_sources:
                self.context_sources.append(f"{self.memory_file}（仅文件索引，正文按需读取）")
            line_count = len(self.read_long_term().splitlines())
            parts.append(
                f"<memory_files>\n- context://memory/MEMORY.md ({line_count} lines)\n</memory_files>"
            )

        return "<memory>\n" + "\n\n".join(parts) + "\n</memory>"

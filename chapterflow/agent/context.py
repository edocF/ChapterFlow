"""模型输入构建：当前系统提示词 + 对话历史 + 临时环境消息。系统与环境消息不写回 checkpoint。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
)

from chapterflow.agent.memory import MemoryStore
from chapterflow.agent.skills import SkillsLoader
from chapterflow.prompts import load_prompt, prompt_metadata
from chapterflow.utils.helpers import truncate_with_notice

BOOTSTRAP_MAX_CHARS = 32_000


@dataclass(frozen=True)
class SystemPromptSection:
    """系统提示词的一个区块，模型输入与浏览器预览共用。"""

    key: str
    title: str
    content: str
    sources: tuple[str, ...]


class ContextBuilder:
    """集中组装系统提示词和本次模型输入。"""

    BOOTSTRAP_FILES = ["AGENTS.md", "SOUL.md", "USER.md", "TOOLS.md", "IDENTITY.md"]

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.memory = MemoryStore(workspace)
        self.skills = SkillsLoader(workspace)

    # ------------------------------------------------------------------
    # System prompt
    # ------------------------------------------------------------------

    def build_system_prompt(self) -> str:
        """按身份、workspace 指令、skills、memory 的顺序拼接系统前缀。"""
        return "\n\n---\n\n".join(
            section.content for section in self.build_system_prompt_sections()
        )

    def build_system_prompt_sections(self) -> list[SystemPromptSection]:
        """保留区块边界供预览使用，不改变实际发送的文本。"""
        parts = [
            SystemPromptSection("identity", "身份说明", self._get_identity(), ("prompt:identity",))
        ]

        bootstrap = self._load_bootstrap_files()
        if bootstrap:
            sources = tuple(self._bootstrap_sources)
            parts.append(SystemPromptSection("workspace", "Workspace 指令", bootstrap, sources))

        skills = self.skills.get_skills_context()
        if skills:
            parts.append(
                SystemPromptSection(
                    "skills",
                    "Skills · 渐进式目录",
                    skills,
                    (
                        "prompt:skills-instructions",
                        str(self.skills.builtin_skills),
                        str(self.skills.workspace_skills),
                    ),
                )
            )

        parts.append(
            SystemPromptSection(
                "memory",
                "Memory · 规则与索引",
                self.memory.get_memory_context(),
                ("prompt:memory-instructions", *self.memory.context_sources),
            )
        )
        return parts

    def _get_identity(self) -> str:
        identity = load_prompt("identity").compile(workspace_path="/workspace")
        return identity + (
            "\n\n<execution_environment>\n"
            "Task files and commands run in this session's Linux sandbox under /workspace. "
            "Use read_context for catalog context:// references; it is read-only. "
            "Host source paths are provenance, not task paths. "
            "The execution sandbox has deny-by-default networking with an application-configured allowlist. "
            "Do not claim to have changed host memory or policy using sandbox tools.\n"
            "</execution_environment>"
        )

    def prompt_metadata(self) -> dict[str, Any]:
        """返回当前已加载模板的版本信息，供模型调用追踪使用。"""
        return prompt_metadata()

    def _load_bootstrap_files(self) -> str:
        """按共享字符预算加载 workspace 指令，并标明截断或跳过的文件。"""
        parts = []
        self._bootstrap_sources: list[str] = []
        remaining = BOOTSTRAP_MAX_CHARS
        for filename in self.BOOTSTRAP_FILES:
            file_path = self.workspace / filename
            if not file_path.exists():
                continue
            if remaining <= 0:
                parts.append(
                    f"# {filename} skipped: instruction budget exhausted. Path: {file_path}"
                )
                self._bootstrap_sources.append(f"{file_path}（预算已用尽，仅显示跳过提示）")
                continue

            content = file_path.read_text(encoding="utf-8").strip()
            if not content:
                continue
            self._bootstrap_sources.append(str(file_path))
            content = truncate_with_notice(content, remaining, str(file_path))
            remaining -= len(content)
            parts.append(
                f"# {filename} instructions from {file_path}\n\n<INSTRUCTIONS>\n{content}\n</INSTRUCTIONS>"
            )
        return "\n\n".join(parts)

    def build_environment_context(self) -> str:
        """生成本次推理使用的时间、时区与 workspace 信息。"""
        now = datetime.now().astimezone()
        return (
            "<environment_context>\n"
            f"  <current_time>{now.strftime('%Y-%m-%d %H:%M (%A)')}</current_time>\n"
            f"  <timezone>{now.strftime('%z')}</timezone>\n"
            "  <workspace>/workspace</workspace>\n"
            "</environment_context>"
        )

    # ------------------------------------------------------------------
    # Model messages
    # ------------------------------------------------------------------

    def build_model_messages(self, history: list[BaseMessage]) -> list[BaseMessage]:
        """在最近的用户消息前插入环境信息，保持工具调用顺序与原历史不变。"""
        # 临时系统消息只用于本次推理。
        system = SystemMessage(content=self.build_system_prompt())
        for index in range(len(history) - 1, -1, -1):
            message = history[index]
            if isinstance(message, HumanMessage):
                environment_message = HumanMessage(content=self.build_environment_context())
                return [system, *history[:index], environment_message, *history[index:]]
        raise ValueError("没有找到 HumanMessage")

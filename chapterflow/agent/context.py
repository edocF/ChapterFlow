"""模型输入构建。环境快照来自本轮用户消息，临时环境消息不写回 checkpoint。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
)

from chapterflow.agent.graph import repair_invalid_tool_history
from chapterflow.agent.memory import MemoryStore
from chapterflow.agent.skills import SkillsLoader
from chapterflow.prompts import load_prompt, prompt_metadata, read_local_prompt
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

    BOOTSTRAP_FILES = ["AGENTS.md", "SOUL.md", "USER.md", "TOOLS.md"]

    def __init__(self, workspace: Path, *, identity_prompt: str = "generic-identity"):
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", identity_prompt):
            raise ValueError("Invalid identity prompt name; use a template name without a path or extension")
        try:
            read_local_prompt(identity_prompt)
        except FileNotFoundError:
            raise ValueError(f"Unknown identity prompt: {identity_prompt}") from None
        self.workspace = workspace
        self.identity_prompt = identity_prompt
        self._prompt_names: set[str] = set()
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
            SystemPromptSection("identity", "身份说明", self._get_identity(),
                                (f"prompt:{self.identity_prompt}", "prompt:agent-instructions"))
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
        self._prompt_names = {
            source.removeprefix("prompt:")
            for section in parts for source in section.sources
            if source.startswith("prompt:")
        }
        return parts

    def _get_identity(self) -> str:
        identity = load_prompt(self.identity_prompt).compile(workspace_path="/workspace")
        instructions = load_prompt("agent-instructions", required_variables=("workspace_path",)).compile(workspace_path="/workspace")
        return identity + "\n\n" + instructions

    def prompt_metadata(self) -> dict[str, Any]:
        """返回当前已加载模板的版本信息，供模型调用追踪使用。"""
        metadata = prompt_metadata()
        metadata["prompt_versions"] = {
            name: version for name, version in metadata["prompt_versions"].items()
            if name in self._prompt_names
        }
        return metadata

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

    def build_environment_context(self, *, required_output: str | None = None) -> str:
        """生成本次推理使用的时间、时区与 workspace 信息。"""
        now = datetime.now().astimezone()
        requirement = f"  <required_output>{escape(required_output)}</required_output>\n" if required_output else ""
        return (
            "<environment_context>\n"
            f"  <turn_started_at>{now.strftime('%Y-%m-%d %H:%M (%A)')}</turn_started_at>\n"
            f"  <timezone>{now.strftime('%z')}</timezone>\n"
            "  <workspace>/workspace</workspace>\n"
            f"{requirement}"
            "</environment_context>"
        )

    # ------------------------------------------------------------------
    # Model messages
    # ------------------------------------------------------------------

    def build_model_messages(self, history: list[BaseMessage], *, required_output: str | None = None) -> list[BaseMessage]:
        """组装本次模型输入，保持本轮工具消息顺序，不改写 checkpoint。"""
        # 临时系统消息只用于本次推理。
        system = SystemMessage(content=self.build_system_prompt())
        # An attachment belongs to the latest explicit request, including when
        # the current request is being repaired or resumed after a tool reply.
        first_message = 0
        history = history.copy()
        for index in range(len(history) - 1, -1, -1):
            message = history[index]
            if not isinstance(message, HumanMessage) or message.additional_kwargs.get("chapterflow_internal"):
                continue
            request = message.additional_kwargs.get("chapterflow_request", {})
            continuation = request.get("continuation_context")
            feedback = request.get("context_attachment")
            # The frozen context marks new scoped turns. Older pending turns
            # keep their original history and remain resumable without migration.
            if request.get("book_continuation") and isinstance(continuation, str):
                first_message = index
            attachments = [part for part in (continuation, feedback) if isinstance(part, str) and part]
            if isinstance(message.content, str) and attachments:
                history[index] = message.model_copy(update={"content": "\n\n".join([message.content, *attachments])})
            environment = message.additional_kwargs.get("turn_environment")
            if not environment:
                # Legacy checkpoints have no reliable start time.
                requirement = f"<required_output>{escape(required_output)}</required_output>" if required_output else ""
                environment = f"<environment_context><workspace>/workspace</workspace>{requirement}</environment_context>"
            history.insert(index, HumanMessage(content=environment))
            return [system, *repair_invalid_tool_history(history[first_message:])]
        raise ValueError("没有找到 HumanMessage")

"""Livingbook 深度研究工具：薄封装 DeepSearchAgent，落盘证据包并维护跨章复用索引。"""

import asyncio
import hashlib
import json
import logging
from typing import Annotated, Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field, StringConstraints

from chapterflow.agent.tools.sandbox import SandboxTool
from chapterflow.config.schema import ResearchConfig
from chapterflow.research import DeepSearchAgent, EvidencePack
from chapterflow.research.report import CITATION, report_sections

RESEARCH_DIR = "/workspace/work/research"
RESEARCH_INDEX_PATH = f"{RESEARCH_DIR}/index.json"
MAX_RECEIPT_CHARS = 4_000


def _encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _evidence_lines(content: str):
    # Use the same line boundaries as read_file, including Unicode line separators.
    lines = content.splitlines()
    headers = {f'  "{key}": [': key for key in ("findings", "source_docs", "gaps", "warnings")}
    sections = {headers[line]: i for i, line in enumerate(lines, 1) if line in headers}
    offsets = []
    for i in range(sections.get("findings", len(lines)), len(lines)):
        if lines[i].startswith("  ]"):
            break
        if lines[i] == "    {":
            offsets.append(i + 1)
    return sections, offsets


def report_receipt(pack: EvidencePack, path: str, content: str, report_path: str, report: str) -> str:
    sections = report_sections(report)
    summary = sections[0][2]
    _, offsets = _evidence_lines(content)
    refs = dict.fromkeys(CITATION.findall(summary))
    result = {
        "path": path, "report_path": report_path, "index_path": RESEARCH_INDEX_PATH,
        "research_on": pack.research_on, "finding_count": len(pack.findings),
        "source_count": len(pack.source_docs), "gap_count": len(pack.gaps), "warning_count": len(pack.warnings),
        "summary": summary,
        "limitations": sections[-2][2][:320],
        "report_sections": [{"title": title[:60], "line": line} for title, line, _ in sections[1:]],
        "evidence_lines": {ref: offsets[int(ref[1:]) - 1] for ref in refs},
        "read": "Use read_file(report_path, offset=line) for sections or read_file(path, offset=line, limit=10) for evidence.",
    }
    if len(_encode(result)) > MAX_RECEIPT_CHARS:
        result["limitations"] = "See Limitations in report."
        result["report_sections"] = [{"title": title[:24], "line": line} for title, line, _ in sections[1:]]
    if len(_encode(result)) > MAX_RECEIPT_CHARS:
        raise ValueError("Report summary exceeds the handoff budget")
    return _encode(result)


def evidence_receipt(pack: EvidencePack, path: str, content: str) -> str:
    """Fallback when synthesis is unavailable. Line numbers refer to the saved JSON."""
    sections, offsets = _evidence_lines(content)
    findings: list[dict[str, Any]] = []
    sources: dict[str, str] = {}
    result = {
        "path": path, "index_path": RESEARCH_INDEX_PATH, "research_on": pack.research_on[:32],
        "status": "evidence_only" if pack.findings else "no_verified_evidence",
        "finding_count": len(pack.findings), "source_count": len(pack.source_docs),
        "findings": findings, "sources": sources,
        "gap_count": len(pack.gaps), "warning_count": len(pack.warnings),
        "gaps": [],
        "warnings": [],
        "omitted_findings": len(pack.findings),
        "sections": sections,
        "read": "read_file(path, offset=line, limit=10) for exact evidence. Use sections for omitted items.",
    }
    for key, items in (("gaps", pack.gaps), ("warnings", pack.warnings)):
        result[key] = [text[:159] + "…" if len(text) > 160 else text for text in items[:2]
                       if len(_encode(text[:160])) <= 320]

    # Workers often return groups sorted by topic. Sample across the pack first.
    count = len(pack.findings)
    sample = [i * (count - 1) // 7 for i in range(8)] if count >= 8 else []
    for i in dict.fromkeys([*sample, *range(count)]):
        finding = pack.findings[i]
        item = {"id": finding.id, "claim": finding.claim, "source_id": finding.source_id}
        if finding.qualification:
            item["qualification"] = finding.qualification
        if i < len(offsets):
            item["line"] = offsets[i]
        findings.append(item)
        new_source = finding.source_id not in sources
        sources[finding.source_id] = finding.source_url
        # Never split a claim from its qualification or clip a URL.
        if len(_encode(result)) > MAX_RECEIPT_CHARS:
            findings.pop()
            if new_source:
                del sources[finding.source_id]
        else:
            result["omitted_findings"] = count - len(findings)
    findings.sort(key=lambda item: item.get("line", 0))
    return _encode(result)


class DeepSearchInput(BaseModel):
    topic: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)] = Field(
        description="需要深度研究的学习主题与范围约束（可包含时效范围、偏好来源或需重点核实的机制）。"
    )


class DeepSearchTool(SandboxTool):
    """围绕主题运行 Orchestrator-Worker 深度研究，并将经原文核验的证据包保存到工作区。"""

    name: str = "deep_search"
    description: str = (
        "用于在组织路线图或编写章节前，对学习主题进行多角度深度检索与一手来源核验。"
        "适合需要可靠事实、官方规范、边界条件或最新信息的主题；不适合单次简单查图或普通闲聊。"
        "工具会自动拆分并并行调研子问题、对每条发现做原文摘录校验，将结构化证据包保存到 "
        "/workspace/work/research/deep_search/ 下并更新研究索引。返回综合摘要、限制和目录。"
        "用 read_file 按 report_path 和 report_sections 的行号深入阅读，按 path 和 evidence_lines "
        "核对原始证据。报告不可用时返回证据概览。没有有效证据时不要据此推断事实。"
    )
    args_schema: ArgsSchema | None = DeepSearchInput
    provider: Any = Field(exclude=True, repr=False)
    search_tool: BaseTool | None = Field(default=None, exclude=True, repr=False)
    fetch_tool: BaseTool | None = Field(default=None, exclude=True, repr=False)
    planner_model: str | None = Field(default=None, exclude=True, repr=False)
    worker_model: str | None = Field(default=None, exclude=True, repr=False)
    research_config: ResearchConfig = Field(default_factory=ResearchConfig, exclude=True, repr=False)

    async def _arun(self, topic: str, *, config: RunnableConfig) -> str:
        if self.search_tool is None and self.fetch_tool is None:
            return "Error: 深度研究需要配置 DeepSeek 或 SearXNG 网页搜索，或提供网页读取工具。"

        raw_configurable = (config or {}).get("configurable") or {}
        raw_on_progress = raw_configurable.get("on_progress")
        parent_call_id = str(raw_configurable.get("tool_call_id") or "")

        def forward_progress(kind: str, **kwargs: Any) -> None:
            if raw_on_progress is None:
                return
            if kind == "research_step" and parent_call_id and "parent_call_id" not in kwargs:
                raw_on_progress(kind, parent_call_id=parent_call_id, **kwargs)
            else:
                raw_on_progress(kind, **kwargs)

        on_progress = forward_progress if raw_on_progress is not None else None
        # 清理父图 LangGraph 内部 __pregel_* 键，避免独立子图 (checkpointer=False) 误挂载父 checkpoint 循环
        child_configurable = {
            key: raw_configurable[key]
            for key in ("thread_id", "sandbox")
            if key in raw_configurable
        }
        child_config: RunnableConfig = {
            **(config or {}),
            "configurable": child_configurable,
            "metadata": {**(config or {}).get("metadata", {}), "agent_role": "deep_search"},
            "run_name": "deep_search",
        }
        agent = DeepSearchAgent(
            self.provider,
            search_tool=self.search_tool,
            fetch_tool=self.fetch_tool,
            planner_model=self.planner_model,
            worker_model=self.worker_model,
            max_iterations=self.research_config.max_iterations,
            max_concurrent_units=self.research_config.max_concurrent_units,
            max_researcher_iterations=self.research_config.max_researcher_iterations,
            timeout_seconds=self.research_config.timeout_seconds,
            worker_timeout_seconds=self.research_config.worker_timeout_seconds,
        )
        try:
            pack, report = await agent.run_result(
                topic, config=child_config, on_progress=on_progress,
                report_model=self.research_config.report_model or self.planner_model or self.provider.get_default_model(),
            )
        except TimeoutError:
            return f"Error: 深度研究超时（超过 {int(self.research_config.timeout_seconds)} 秒），请缩小研究范围后重试。"

        content = pack.model_dump_json(indent=2)
        fingerprint = hashlib.sha256((content + (report or "")).encode("utf-8")).hexdigest()[:16]
        directory = f"{RESEARCH_DIR}/deep_search/{fingerprint}"
        path = f"{directory}/evidence.json"
        report_path = f"{directory}/report.md"
        entry = {
            "path": path, "topic": pack.topic, "research_on": pack.research_on,
            "finding_count": len(pack.findings), "source_count": len(pack.source_docs),
            "gap_count": len(pack.gaps),
        }
        session = raw_configurable.get("thread_id", "")
        book = await asyncio.to_thread(self.manager.book, session) if session.startswith("livingbook:") else None

        async def save(target, text, revision=None):
            # Mounted books allow 256 KiB text files, beyond the sandbox RPC's 64 KiB request limit.
            if book is None:
                await self.manager.filesystem(config, "write", path=target, content=text)
                return
            relative = target.removeprefix("/workspace/")
            try:
                await asyncio.to_thread(book.write, relative, text, expected_revision=revision)
            except ValueError:
                if (await asyncio.to_thread(book.read, relative))["content"] != text:
                    raise

        await save(path, content)
        receipt = None
        if report:
            try:
                candidate = report_receipt(pack, path, content, report_path, report)
                await save(report_path, report)
                receipt = candidate
                entry.update(report_path=report_path, summary=json.loads(candidate)["summary"][:180])
            except Exception as error:
                logging.getLogger(__name__).warning("Could not deliver report (%s)", type(error).__name__)
                forward_progress("research_step", stage="write_report", actor="报告",
                                 text="报告保存失败，返回已保存的证据包", success=False)

        try:
            try:
                if book is not None:
                    existing = await asyncio.to_thread(book.read, RESEARCH_INDEX_PATH.removeprefix("/workspace/"))
                else:
                    existing = await self.manager.filesystem(config, "read", path=RESEARCH_INDEX_PATH)
            except FileNotFoundError:
                existing = {"content": "[]"}
            entries = json.loads(existing["content"])
            if not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries):
                raise ValueError("Invalid research index")
            entries = [item for item in entries if item.get("path") != path]
            entries.append(entry)
            await save(RESEARCH_INDEX_PATH, json.dumps(entries, ensure_ascii=False, indent=2), existing.get("revision"))
        except Exception as error:
            # Never replace a malformed or unreadable historical index with a partial one.
            logging.getLogger(__name__).warning("Could not update research index (%s)", type(error).__name__)
            forward_progress("research_step", stage="verify_pack", actor="核验",
                             text="索引更新失败，研究文件仍可通过本次返回的路径读取", success=False)
        return receipt or evidence_receipt(pack, path, content)

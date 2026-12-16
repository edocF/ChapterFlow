"""内层研究员子图：researcher ⇄ researcher_tools → extract_findings。"""

import asyncio
import json
import re
import time
from typing import Any, cast

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, ValidationError

from chapterflow.agent.tools.registry import ToolRegistry
from chapterflow.prompts import Prompt, load_prompt
from chapterflow.providers.base import LLMProvider
from chapterflow.research.models import Finding, ThinkTool
from chapterflow.research.retrieval import RetrievalResult, extract_retrieval
from chapterflow.research.state import ResearcherState
from chapterflow.runtime.events import ProgressCallback

WORKER_PROMPT_NAME = "research-worker"
EXTRACT_PROMPT_NAME = "research-extract"
MAX_PAGE_CHARS = 12_000
MAX_EXTRACT_PAGES = 8
MAX_TOTAL_EXTRACT_CHARS = 48_000


class ResearchThinkTool(BaseTool):
    """战略反思工具：记录当前已知证据、来源质量与缺口，辅助决定下一步检索或结束。"""

    name: str = "think_tool"
    description: str = (
        "用于在检索或读页之后暂停并分析进展。适合评估已读来源是否权威、是否覆盖子课题核心要点、"
        "以及是否需要继续补搜。不产生外部网络请求或持久化副作用。"
    )
    args_schema: ArgsSchema | None = ThinkTool

    def _run(self, reflection: str) -> str:
        return f"Reflection recorded: {reflection.strip()}"

    async def _arun(self, reflection: str) -> str:
        return self._run(reflection)


class ExtractedFindings(BaseModel):
    """研究员最终压缩输出的结构化结果。"""

    compressed_research: str = Field(default="", description="面向主管的高信噪比研究摘要。")
    findings: list[Finding] = Field(default_factory=list, description="带原文摘录的原子化发现列表。")
    gaps: list[str] = Field(default_factory=list, description="尚未查清的信息缺口或来源分歧。")


_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", re.IGNORECASE)
_FENCED_PREFIX_RE = re.compile(r"^```(?:json)?\s*", re.IGNORECASE)
_INVALID_JSON_ESCAPE_RE = re.compile(r'\\(?![\\"/bfnrt]|u[0-9a-fA-F]{4})')


def _repair_json_escapes(text: str) -> str:
    """把 LaTeX 等未转义反斜杠（如 \\prod、\\binom）补全为合法 JSON 转义。"""
    return _INVALID_JSON_ESCAPE_RE.sub(r"\\\\", text)


def _extract_json_text(text: str) -> str:
    """从模型回复中提取 JSON 对象文本，兼容前后说明文字与 ```json 代码块。"""
    cleaned = text.strip()
    match = _FENCED_JSON_RE.search(cleaned)
    if match:
        return match.group(1).strip()
    cleaned = _FENCED_PREFIX_RE.sub("", cleaned).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        return cleaned[start : end + 1].strip()
    if start != -1:
        return cleaned[start:].strip()
    return cleaned


def _decode_json_object(json_text: str) -> dict[str, Any] | None:
    """尝试直接或修复非法反斜杠后解析 JSON 对象。"""
    for candidate in (json_text, _repair_json_escapes(json_text)):
        try:
            loaded = json.loads(candidate)
            if isinstance(loaded, dict):
                return loaded
        except json.JSONDecodeError:
            continue
    return None


def _salvage_truncated_json(text: str) -> dict[str, Any] | None:
    """当输出因 length 被截断时，从头部已闭合片段中抢救摘要、完整 finding 对象与 gaps。"""
    repaired = _repair_json_escapes(_extract_json_text(text))
    decoder = json.JSONDecoder()
    recovered: dict[str, Any] = {}

    cr_match = re.search(r'"compressed_research"\s*:\s*"', repaired)
    if cr_match:
        try:
            val, _ = decoder.raw_decode(repaired, cr_match.end() - 1)
            if isinstance(val, str):
                recovered["compressed_research"] = val
        except json.JSONDecodeError:
            pass

    findings_list: list[dict[str, Any]] = []
    f_match = re.search(r'"findings"\s*:\s*\[', repaired)
    if f_match:
        idx = f_match.end()
        length = len(repaired)
        while idx < length:
            while idx < length and repaired[idx] in " \t\r\n,":
                idx += 1
            if idx >= length or repaired[idx] == "]":
                break
            if repaired[idx] != "{":
                next_obj = repaired.find("{", idx)
                if next_obj == -1:
                    break
                idx = next_obj
            try:
                obj, end_idx = decoder.raw_decode(repaired, idx)
                if isinstance(obj, dict):
                    findings_list.append(obj)
                idx = end_idx
            except json.JSONDecodeError:
                break
    if findings_list:
        recovered["findings"] = findings_list

    gaps_list: list[str] = []
    g_match = re.search(r'"gaps"\s*:\s*\[', repaired)
    if g_match:
        idx = g_match.end()
        length = len(repaired)
        while idx < length:
            while idx < length and repaired[idx] in " \t\r\n,":
                idx += 1
            if idx >= length or repaired[idx] == "]":
                break
            if repaired[idx] != '"':
                break
            try:
                item, end_idx = decoder.raw_decode(repaired, idx)
                if isinstance(item, str) and item.strip():
                    gaps_list.append(item)
                idx = end_idx
            except json.JSONDecodeError:
                break
    if gaps_list:
        recovered["gaps"] = gaps_list

    return recovered if ("compressed_research" in recovered or findings_list) else None


def _build_extracted_findings(
    payload: dict[str, Any], *, default_sub_topic: str
) -> tuple[ExtractedFindings, list[str]]:
    """逐条校验提取结果 dict，避免单条字段瑕疵或 null 值整批作废。"""
    item_warnings: list[str] = []
    compressed = str(payload.get("compressed_research") or "").strip()
    raw_gaps = payload.get("gaps")
    gaps = [str(g).strip() for g in raw_gaps if isinstance(g, str) and g.strip()] if isinstance(raw_gaps, list) else []

    findings: list[Finding] = []
    raw_findings = payload.get("findings")
    if isinstance(raw_findings, list):
        for idx, item in enumerate(raw_findings, start=1):
            if not isinstance(item, dict):
                item_warnings.append(f"跳过非对象结构的第 {idx} 条 finding。")
                continue
            normalized = {
                "id": str(item.get("id") or ""),
                "sub_topic": str(item.get("sub_topic") or default_sub_topic).strip() or default_sub_topic,
                "claim": str(item.get("claim") or "").strip(),
                "source_url": str(item.get("source_url") or "").strip(),
                "source_id": str(item.get("source_id") or ""),
                "excerpt": str(item.get("excerpt") or "").strip(),
                "qualification": str(item.get("qualification") or "").strip(),
            }
            if not normalized["claim"] or not normalized["source_url"] or not normalized["excerpt"]:
                item_warnings.append(f"跳过缺少必填字段（claim/source_url/excerpt）的第 {idx} 条 finding。")
                continue
            try:
                findings.append(Finding.model_validate(normalized))
            except ValidationError as exc:
                item_warnings.append(f"跳过校验失败的第 {idx} 条 finding：{exc.error_count()} 个字段错误。")

    return ExtractedFindings(compressed_research=compressed, findings=findings, gaps=gaps), item_warnings


_MD_EXTRACTED_RE = re.compile(
    r"(?m)^#{2,3}\s+(?:Summary|摘要|研究摘要|Findings|发现|Finding\b)",
    re.IGNORECASE,
)
_MD_SECTION_RE = re.compile(r"(?m)^##\s+([^\n]+)$")
_MD_FIELD_RE = re.compile(
    r"^(?:[-*]|\d+\.)?\s*\*{0,2}(sub_topic|claim|source_url|excerpt|qualification)\*{0,2}\s*[:：]\s*(.*)$",
    re.IGNORECASE | re.MULTILINE,
)
_MD_LINK_RE = re.compile(r"^\[[^\]]*\]\((https?://[^)\s]+)\)$", re.IGNORECASE)


def _clean_md_url(value: str) -> str:
    cleaned = value.strip().strip("`<>")
    match = _MD_LINK_RE.match(cleaned)
    return match.group(1).strip() if match else cleaned


def _parse_markdown_finding_block(block_text: str) -> dict[str, str]:
    fields: dict[str, list[str]] = {}
    current_key: str | None = None
    for raw_line in block_text.splitlines():
        match = _MD_FIELD_RE.match(raw_line.strip())
        if match:
            key = match.group(1).lower()
            current_key = key
            fields.setdefault(key, [])
            initial = match.group(2).strip()
            if initial:
                fields[key].append(initial)
        elif current_key is not None:
            stripped = raw_line.rstrip()
            if stripped.strip() == "```" or stripped.strip().startswith("```"):
                continue
            if current_key == "excerpt" and stripped.lstrip().startswith("> "):
                stripped = stripped.lstrip()[2:]
            if stripped.strip():
                fields[current_key].append(stripped.strip() if current_key != "excerpt" else stripped.lstrip())

    qual = "\n".join(fields.get("qualification", [])).strip()
    if qual.lower() in {"", "none", "n/a", "null", "无", "暂无", "-"}:
        qual = ""

    return {
        "sub_topic": " ".join(fields.get("sub_topic", [])).strip(),
        "claim": " ".join(fields.get("claim", [])).strip(),
        "source_url": _clean_md_url(" ".join(fields.get("source_url", []))),
        "excerpt": "\n".join(fields.get("excerpt", [])).strip(),
        "qualification": qual,
    }


def _parse_markdown_findings(
    raw_text: str, *, default_sub_topic: str
) -> tuple[ExtractedFindings, list[str]]:
    """解析结构化 Markdown 提取输出（## Summary / ## Findings / ## Gaps）。"""
    matches = list(_MD_SECTION_RE.finditer(raw_text))
    sections: dict[str, str] = {}
    for idx, m in enumerate(matches):
        heading = m.group(1).strip().lower()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw_text)
        body = raw_text[start:end].strip()
        if any(k in heading for k in ("summary", "摘要")):
            sections["summary"] = body
        elif any(k in heading for k in ("finding", "发现")):
            sections["findings"] = body
        elif any(k in heading for k in ("gap", "缺口")):
            sections["gaps"] = body

    findings_body = sections.get("findings") or raw_text
    block_splits = re.split(r"(?m)^###\s+[^\n]*$", findings_body)
    raw_blocks = [b.strip() for b in block_splits if _MD_FIELD_RE.search(b)]

    # 兼容未写 ### 子标题、直接重复 "- sub_topic:" 的情况
    if len(raw_blocks) <= 1 and len(re.findall(r"(?mi)^(?:[-*]|\d+\.)?\s*\*{0,2}sub_topic\*{0,2}\s*[:：]", findings_body)) > 1:
        raw_blocks = [
            chunk.strip()
            for chunk in re.split(
                r"(?mi)(?=^(?:[-*]|\d+\.)?\s*\*{0,2}sub_topic\*{0,2}\s*[:：])",
                findings_body,
            )
            if _MD_FIELD_RE.search(chunk)
        ]

    parsed_items = [_parse_markdown_finding_block(b) for b in raw_blocks]
    if not parsed_items and not sections.get("summary"):
        raise ValueError("Markdown response contained neither Summary nor Finding fields")

    raw_gaps = []
    for line in (sections.get("gaps") or "").splitlines():
        cleaned = re.sub(r"^(?:[-*]|\d+\.)\s*", "", line.strip()).strip()
        if cleaned and cleaned.lower() not in {"none", "n/a", "无", "无。"}:
            raw_gaps.append(cleaned)

    payload: dict[str, Any] = {
        "compressed_research": sections.get("summary", "").strip(),
        "findings": parsed_items,
        "gaps": raw_gaps,
    }
    return _build_extracted_findings(payload, default_sub_topic=default_sub_topic)


def _parse_extracted_findings(
    raw_text: str, *, default_sub_topic: str
) -> tuple[ExtractedFindings, list[str]]:
    """宽容解析证据提取输出：优先识别结构化 Markdown，同时兼容历史 JSON 与截断抢救。"""
    if _MD_EXTRACTED_RE.search(raw_text):
        return _parse_markdown_findings(raw_text, default_sub_topic=default_sub_topic)

    json_text = _extract_json_text(raw_text)
    payload = _decode_json_object(json_text)
    extra_warnings: list[str] = []
    if payload is None:
        payload = _salvage_truncated_json(raw_text)
        if payload is None:
            raise ValueError("Could not parse extracted findings")
        extra_warnings.append(
            f"子研究员 ({default_sub_topic}) 的证据输出发生截断或格式异常，已抢救部分完整条目。"
        )

    extracted, item_warnings = _build_extracted_findings(payload, default_sub_topic=default_sub_topic)
    return extracted, [*extra_warnings, *item_warnings]


def _with_prompt_metadata(config: RunnableConfig, prompt: Prompt) -> RunnableConfig:
    """将当前使用的 Prompt 版本与 Langfuse 句柄写入 metadata，便于追踪关联。"""
    existing = dict(config.get("metadata") or {})
    versions = dict(existing.get("prompt_versions") or {})
    versions[prompt.name] = prompt.version or "local"
    existing["prompt_versions"] = versions
    if prompt.client is not None:
        existing["langfuse_prompt"] = prompt.client
    return {**config, "metadata": existing}


def _worker_actor(config: RunnableConfig | None) -> str:
    label = (config or {}).get("configurable", {}).get("worker_label")
    return str(label).strip() if isinstance(label, str) and label.strip() else "研究员"


def build_researcher_subgraph(
    provider: LLMProvider,
    *,
    search_tool: BaseTool | None = None,
    fetch_tool: BaseTool | None = None,
    model: str | None = None,
    max_iterations: int = 5,
    max_tokens: int = 4096,
    on_progress: ProgressCallback | None = None,
    deadline: float | None = None,
):
    """构建并编译单课题研究员 LangGraph 子图。"""
    if max_iterations < 1:
        raise ValueError("max_iterations must be at least 1")

    def _emit_step(*, stage: str, actor: str, text: str, detail: str = "", success: bool | None = None) -> None:
        if on_progress is not None:
            on_progress("research_step", stage=stage, actor=actor, text=text, detail=detail, success=success)

    tools = ToolRegistry()
    if search_tool is not None:
        tools.register(search_tool)
    if fetch_tool is not None:
        tools.register(fetch_tool)
    tools.register(ResearchThinkTool())

    async def researcher_node(state: ResearcherState, config: RunnableConfig) -> dict[str, Any]:
        """节点 1：从 Langfuse/本地加载提示词，调用模型决定检索、读页、反思或结束。"""
        prompt = load_prompt(WORKER_PROMPT_NAME)
        messages = [SystemMessage(content=prompt.compile()), *state["research_messages"]]
        response = await provider.chat(
            messages=messages,
            tools=tools.get_definitions(),
            model=model,
            max_tokens=max_tokens,
            temperature=0.2,
            config=_with_prompt_metadata(config, prompt),
        )
        if response.response_metadata.get("finish_reason") == "error":
            return {
                "research_messages": [AIMessage(content="模型请求出错，基于已收集资料收敛。")],
                "tool_call_interactions": state.get("tool_call_interactions", 0) + 1,
                "warnings": [str(response.content)],
            }
        return {
            "research_messages": [response],
            "tool_call_interactions": state.get("tool_call_interactions", 0) + 1,
        }

    def route_after_researcher(state: ResearcherState) -> str:
        """条件边：无工具调用或接近截止时间时，进入压缩提取节点。"""
        last = state["research_messages"][-1]
        if not isinstance(last, AIMessage) or not last.tool_calls:
            return "extract_findings"
        eff_deadline = state.get("deadline") if state.get("deadline") is not None else deadline
        if eff_deadline is not None and time.monotonic() >= eff_deadline:
            return "extract_findings"
        return "researcher_tools"

    async def researcher_tools_node(state: ResearcherState, config: RunnableConfig) -> dict[str, Any]:
        """节点 2：并发执行本轮所有工具调用，并从输出中收集已读正文。"""
        last = cast(AIMessage, state["research_messages"][-1])
        actor = _worker_actor(config)
        outputs = await asyncio.gather(*(
            tools.execute(call["name"], call.get("args") or {}, config=config)
            for call in last.tool_calls
        ))

        receipts: list[ToolMessage] = []
        collected = RetrievalResult()
        for call, output in zip(last.tool_calls, outputs, strict=True):
            args = call.get("args") or {}
            name = call["name"]
            receipts.append(ToolMessage(content=output, name=name, tool_call_id=call["id"]))
            item = extract_retrieval(name, args, output)
            collected.merge(item)
            if name == "web_search":
                query = str(args.get("query", "")).strip()
                _emit_step(
                    stage="worker_search",
                    actor=actor,
                    text=f"检索：{query[:80]}" if query else "检索网页资料",
                    detail=f"读到 {len(item.pages)} 篇正文" if item.pages else "返回搜索线索",
                    success=not item.warnings,
                )
            elif name == "web_fetch":
                url = str(args.get("url", "")).strip()
                _emit_step(
                    stage="worker_fetch",
                    actor=actor,
                    text="读取网页正文",
                    detail=url[:160],
                    success=bool(item.pages),
                )
            elif name == "think_tool":
                reflection = str(args.get("reflection", "")).strip()
                _emit_step(
                    stage="worker_think",
                    actor=actor,
                    text="评估已读资料与缺口",
                    detail=reflection[:200],
                    success=True,
                )

        return {
            "research_messages": receipts,
            "page_store": collected.pages,
            "page_titles": collected.titles,
            "queries_used": collected.queries,
            "warnings": collected.warnings,
        }

    async def extract_findings_node(state: ResearcherState, config: RunnableConfig) -> dict[str, Any]:
        """节点 3：把已读网页正文无损压缩为结构化 Finding 与摘要。"""
        actor = _worker_actor(config)
        page_store = state.get("page_store", {})
        if not page_store:
            _emit_step(
                stage="worker_extract",
                actor=actor,
                text="未读到可用正文，跳过提取",
                success=False,
            )
            return {
                "compressed_research": "未能读取到任何可用网页正文。",
                "findings": [],
                "gaps": [f"未找到可读取正文的一手来源来回答：{state['research_topic']}"],
            }

        prompt = load_prompt(EXTRACT_PROMPT_NAME)
        pages_payload: list[dict[str, str]] = []
        remaining_chars = MAX_TOTAL_EXTRACT_CHARS
        for url, text in list(page_store.items())[:MAX_EXTRACT_PAGES]:
            if remaining_chars < 800:
                break
            slice_len = min(MAX_PAGE_CHARS, remaining_chars)
            chunk = text[:slice_len]
            pages_payload.append({
                "url": url,
                "title": state.get("page_titles", {}).get(url, ""),
                "text": chunk,
            })
            remaining_chars -= len(chunk)

        user_payload = json.dumps(
            {"research_topic": state["research_topic"], "pages": pages_payload},
            ensure_ascii=False,
        )
        extract_messages = [SystemMessage(content=prompt.compile()), HumanMessage(content=user_payload)]
        extract_config = _with_prompt_metadata(config, prompt)
        response = await provider.chat(
            messages=extract_messages,
            model=model,
            max_tokens=max(max_tokens, 32768),
            temperature=0.0,
            config=extract_config,
        )

        raw_text = response.content if isinstance(response.content, str) else ""
        finish_reason = response.response_metadata.get("finish_reason") or "unknown"
        short_topic = state["research_topic"].splitlines()[0][:80]
        try:
            extracted, item_warnings = _parse_extracted_findings(
                raw_text, default_sub_topic=short_topic
            )
            _emit_step(
                stage="worker_extract",
                actor=actor,
                text=f"提炼结构化发现 · {len(extracted.findings)} 条",
                detail=extracted.compressed_research[:200],
                success=True,
            )
            return {
                "compressed_research": extracted.compressed_research,
                "findings": extracted.findings,
                "gaps": extracted.gaps,
                "warnings": item_warnings,
            }
        except (json.JSONDecodeError, ValueError, ValidationError) as exc:
            _emit_step(
                stage="worker_extract",
                actor=actor,
                text="证据提取解析失败",
                detail=f"finish_reason={finish_reason}",
                success=False,
            )
            return {
                "compressed_research": raw_text[:2000],
                "findings": [],
                "gaps": [f"证据提取格式无效：{short_topic}"],
                "warnings": [
                    f"子研究员 ({short_topic}) 返回了无法解析的证据输出"
                    f"（finish_reason={finish_reason}, error={type(exc).__name__}）。"
                ],
            }

    graph = StateGraph(ResearcherState)
    graph.add_node("researcher", researcher_node)
    graph.add_node("researcher_tools", researcher_tools_node)
    graph.add_node("extract_findings", extract_findings_node)

    graph.add_edge(START, "researcher")
    graph.add_conditional_edges(
        "researcher",
        route_after_researcher,
        {"researcher_tools": "researcher_tools", "extract_findings": "extract_findings"},
    )
    def after_tools(state: ResearcherState) -> str:
        # The last model turn still owns a tool batch. Extract only once its results are merged.
        end = state.get("deadline") if state.get("deadline") is not None else deadline
        if state["tool_call_interactions"] >= max_iterations or (end is not None and time.monotonic() >= end):
            return "extract_findings"
        return "researcher"

    graph.add_conditional_edges("researcher_tools", after_tools, ["researcher", "extract_findings"])
    graph.add_edge("extract_findings", END)

    return graph.compile(checkpointer=False)

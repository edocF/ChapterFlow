"""外层研究主管子图：write_brief → supervisor ⇄ supervisor_tools → verify_and_pack → write_report。"""

import asyncio
import logging
import time
from collections.abc import Mapping
from datetime import date
from typing import Any, cast

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from chapterflow.agent.tools.registry import ToolRegistry
from chapterflow.prompts import load_prompt
from chapterflow.providers.base import LLMProvider
from chapterflow.research.models import ConductResearch, EvidencePack, ResearchComplete
from chapterflow.research.report import write_report
from chapterflow.research.researcher import (
    ResearchThinkTool,
    _with_prompt_metadata,
    build_researcher_subgraph,
)
from chapterflow.research.state import ResearcherState, SupervisorState, merge_page_content
from chapterflow.research.verifier import build_evidence_pack
from chapterflow.runtime.events import ProgressCallback

BRIEF_PROMPT_NAME = "research-brief"
SUPERVISOR_PROMPT_NAME = "research-supervisor"


class _ConductResearchTool(BaseTool):
    """主管元工具：派发独立子研究员（实际并发执行由 supervisor_tools 节点编排）。"""

    name: str = "conduct_research"
    description: str = ConductResearch.__doc__ or "派发子研究员调研单一子课题。"
    args_schema: ArgsSchema | None = ConductResearch

    def _run(self, research_topic: str) -> str:
        raise NotImplementedError("Handled by supervisor_tools_node")


class _ResearchCompleteTool(BaseTool):
    """主管元工具：宣布研究充分，结束编排并进入核验打包。"""

    name: str = "research_complete"
    description: str = ResearchComplete.__doc__ or "结束研究阶段并进入证据核验。"
    args_schema: ArgsSchema | None = ResearchComplete

    def _run(self, summary: str = "") -> str:
        return summary or "Research marked complete."


def _make_worker_input(research_topic: str, *, deadline: float | None = None) -> ResearcherState:
    return {
        "research_topic": research_topic,
        "research_messages": [HumanMessage(content=research_topic)],
        "tool_call_interactions": 0,
        "page_store": {},
        "page_titles": {},
        "queries_used": [],
        "warnings": [],
        "compressed_research": "",
        "findings": [],
        "gaps": [],
        "deadline": deadline,
    }


def build_supervisor_graph(
    provider: LLMProvider,
    *,
    search_tool: BaseTool | None = None,
    fetch_tool: BaseTool | None = None,
    planner_model: str | None = None,
    report_model: str | None = None,
    report_deadline: float | None = None,
    worker_model: str | None = None,
    max_iterations: int = 4,
    max_concurrent_units: int = 3,
    max_researcher_iterations: int = 5,
    max_tokens: int = 4096,
    on_progress: ProgressCallback | None = None,
    research_on: str | None = None,
    deadline: float | None = None,
    worker_timeout_seconds: float = 90.0,
):
    """构建并编译外层 Orchestrator-Worker 研究总图。"""
    if max_iterations < 1 or max_concurrent_units < 1:
        raise ValueError("max_iterations and max_concurrent_units must be at least 1")

    # 内层研究员子图（可使用更轻量的 worker_model）
    researcher_subgraph = build_researcher_subgraph(
        provider,
        search_tool=search_tool,
        fetch_tool=fetch_tool,
        model=worker_model,
        max_iterations=max_researcher_iterations,
        max_tokens=max_tokens,
        on_progress=on_progress,
    )

    # 主管持有的 3 个元工具，复用 ToolRegistry 统一管理定义
    supervisor_tools = ToolRegistry()
    supervisor_tools.register(_ConductResearchTool())
    supervisor_tools.register(ResearchThinkTool())
    supervisor_tools.register(_ResearchCompleteTool())

    def _emit(
        text: str,
        *,
        stage: str,
        actor: str,
        detail: str = "",
        success: bool | None = None,
    ) -> None:
        if on_progress is not None:
            on_progress(
                "research_step",
                stage=stage,
                actor=actor,
                text=text,
                detail=detail,
                success=success,
            )

    async def write_brief_node(state: SupervisorState, config: RunnableConfig) -> dict[str, Any]:
        """Phase 1：将原始研究主题改写为结构化 Research Brief。"""
        _emit("正在拆解研究范围与核心子问题…", stage="brief", actor="规划")
        prompt = load_prompt(BRIEF_PROMPT_NAME)
        response = await provider.chat(
            messages=[
                SystemMessage(content=prompt.compile()),
                HumanMessage(content=state["topic"]),
            ],
            model=planner_model,
            max_tokens=1024,
            temperature=0.2,
            config=_with_prompt_metadata(config, prompt),
        )
        brief = response.content.strip() if isinstance(response.content, str) and response.content.strip() else state["topic"]
        _emit("研究简报已生成", stage="brief", actor="规划", detail=brief[:220], success=True)
        return {
            "research_brief": brief,
            "supervisor_messages": [HumanMessage(content=f"Research Brief:\n\n{brief}")],
        }

    async def supervisor_node(state: SupervisorState, config: RunnableConfig) -> dict[str, Any]:
        """Phase 2a：主管根据 Research Brief 与已有压缩笔记决定下一步派发、反思或收工。"""
        prompt = load_prompt(SUPERVISOR_PROMPT_NAME)
        system_text = prompt.compile(max_concurrent_units=max_concurrent_units)
        response = await provider.chat(
            messages=[SystemMessage(content=system_text), *state["supervisor_messages"]],
            tools=supervisor_tools.get_definitions(),
            model=planner_model,
            max_tokens=max_tokens,
            temperature=0.2,
            config=_with_prompt_metadata(config, prompt),
        )
        return {
            "supervisor_messages": [response],
            "research_iterations": state.get("research_iterations", 0) + 1,
        }

    def route_after_supervisor(state: SupervisorState) -> str:
        """条件边：决定继续执行主管工具，还是结束研究进入确定性核验打包。"""
        last = state["supervisor_messages"][-1]
        if not isinstance(last, AIMessage) or not last.tool_calls:
            return "verify_and_pack"
        if any(call["name"] == "research_complete" for call in last.tool_calls):
            return "verify_and_pack"
        if state.get("research_iterations", 0) >= max_iterations:
            return "verify_and_pack"
        if deadline is not None and time.monotonic() >= deadline:
            return "verify_and_pack"
        return "supervisor_tools"

    async def supervisor_tools_node(state: SupervisorState, config: RunnableConfig) -> dict[str, Any]:
        """Phase 2b：处理 think_tool，并按并发上限异步扇出多个独立 researcher_subgraph。"""
        last = cast(AIMessage, state["supervisor_messages"][-1])
        tool_messages: list[ToolMessage] = []
        notes: list[str] = []
        raw_findings = []
        page_store: dict[str, str] = {}
        page_titles: dict[str, str] = {}
        queries_used: list[str] = []
        gaps: list[str] = []
        warnings: list[str] = []

        # 1. 处理非派发类工具（think_tool / 未知工具）
        research_calls: list[tuple[Mapping[str, Any], str]] = []
        for call in last.tool_calls:
            name = call["name"]
            args = call.get("args") or {}
            call_id = call["id"]

            if name == "think_tool":
                reflection = str(args.get("reflection", "")).strip()
                _emit("主管反思与调度判断", stage="supervisor_think", actor="主管", detail=reflection[:220], success=True)
                tool_messages.append(
                    ToolMessage(content=f"Reflection recorded: {reflection}", name=name, tool_call_id=call_id)
                )
            elif name == "conduct_research":
                try:
                    parsed = ConductResearch.model_validate(args)
                    research_calls.append((call, parsed.research_topic))
                except ValidationError as exc:
                    err = f"Error: conduct_research 参数无效：{exc}"
                    tool_messages.append(ToolMessage(content=err, name=name, tool_call_id=call_id))
                    warnings.append(err)
            else:
                err = f"Error: 未知主管工具 {name}"
                tool_messages.append(ToolMessage(content=err, name=name, tool_call_id=call_id))
                warnings.append(err)

        # 2. 施加单轮最大并发硬护栏，并行运行允许的 researcher_subgraph
        allowed = research_calls[:max_concurrent_units]
        overflow = research_calls[max_concurrent_units:]

        if allowed:
            _emit(
                f"正在并行调研 {len(allowed)} 个子方向…",
                stage="supervisor_plan",
                actor="主管",
                detail=" / ".join(t.splitlines()[0][:36] for _, t in allowed),
            )
            raw_cfg = (config or {}).get("configurable") or {}
            base_worker_configurable = {
                key: raw_cfg[key] for key in ("thread_id", "sandbox") if key in raw_cfg
            }
            coros = []
            worker_labels: list[str] = []
            remaining = (deadline - time.monotonic() - 10.0) if deadline is not None else worker_timeout_seconds
            w_timeout = min(worker_timeout_seconds, max(15.0, remaining))
            w_deadline = time.monotonic() + max(10.0, w_timeout - 20.0)
            for idx, (_, topic) in enumerate(allowed, start=1):
                actor = f"研究员 {idx}"
                worker_labels.append(actor)
                _emit(
                    f"开始调研：{topic.splitlines()[0][:60]}",
                    stage="worker_started",
                    actor=actor,
                )
                per_worker_config: RunnableConfig = {
                    **(config or {}),
                    "configurable": {**base_worker_configurable, "worker_label": actor},
                    "metadata": {**(config or {}).get("metadata", {}), "agent_role": "research_worker"},
                    "run_name": "research_worker",
                }
                coros.append(
                    asyncio.wait_for(
                        researcher_subgraph.ainvoke(
                            _make_worker_input(topic, deadline=w_deadline),
                            config=per_worker_config,
                        ),
                        timeout=w_timeout,
                    )
                )
            results = await asyncio.gather(*coros, return_exceptions=True)

            for (call, sub_topic), actor, res in zip(allowed, worker_labels, results, strict=True):
                if isinstance(res, BaseException):
                    if isinstance(res, asyncio.CancelledError):
                        raise res
                    err = f"子研究员执行失败 ({sub_topic[:40]}): {type(res).__name__}: {res}"
                    warnings.append(err)
                    _emit(
                        f"调研失败：{type(res).__name__}",
                        stage="worker_finished",
                        actor=actor,
                        detail=str(res)[:160],
                        success=False,
                    )
                    tool_messages.append(
                        ToolMessage(content=f"Error: {err}", name="conduct_research", tool_call_id=call["id"])
                    )
                    continue

                summary = str(res.get("compressed_research") or "").strip() or "子研究员未返回摘要。"
                worker_gaps = list(res.get("gaps") or [])
                worker_findings = list(res.get("findings") or [])
                notes.append(summary)
                raw_findings.extend(worker_findings)
                for url, text in (res.get("page_store") or {}).items():
                    page_store[url] = merge_page_content(page_store.get(url, ""), text)
                page_titles.update(res.get("page_titles") or {})
                queries_used.extend(res.get("queries_used") or [])
                gaps.extend(worker_gaps)
                warnings.extend(res.get("warnings") or [])
                _emit(
                    f"完成调研 · {len(worker_findings)} 条候选发现",
                    stage="worker_finished",
                    actor=actor,
                    detail=summary[:180],
                    success=True,
                )

                feedback = summary
                if worker_gaps:
                    feedback += "\n\n剩余缺口：\n- " + "\n- ".join(worker_gaps)
                tool_messages.append(
                    ToolMessage(content=feedback, name="conduct_research", tool_call_id=call["id"])
                )

        for call, _ in overflow:
            tool_messages.append(
                ToolMessage(
                    content=f"Error: 超过单次最大并发子研究员数 ({max_concurrent_units})，未执行此任务，请分批派发。",
                    name="conduct_research",
                    tool_call_id=call["id"],
                )
            )

        return {
            "supervisor_messages": tool_messages,
            "notes": notes,
            "raw_findings": raw_findings,
            "page_store": page_store,
            "page_titles": page_titles,
            "queries_used": queries_used,
            "gaps": gaps,
            "warnings": warnings,
        }

    def verify_and_pack_node(state: SupervisorState) -> dict[str, Any]:
        """Phase 3：调用 Step 1 确定性核验器，生成最终带编号的 EvidencePack。"""
        pack: EvidencePack = build_evidence_pack(
            topic=state["topic"],
            research_brief=state.get("research_brief") or state["topic"],
            research_on=research_on or date.today().isoformat(),
            raw_findings=state.get("raw_findings") or [],
            page_store=state.get("page_store") or {},
            page_titles=state.get("page_titles") or {},
            queries_used=state.get("queries_used") or [],
            gaps=state.get("gaps") or [],
            extra_warnings=state.get("warnings") or [],
        )
        _emit(
            f"研究核验完成：保留 {len(pack.findings)} 条可核验发现，来自 {len(pack.source_docs)} 篇已读来源。",
            stage="verify_pack",
            actor="核验",
            detail=f"检索词 {len(pack.queries_used)} 个 · 缺口 {len(pack.gaps)} 项",
            success=True,
        )
        return {"evidence_pack": pack}

    async def write_report_node(state: SupervisorState, config: RunnableConfig) -> dict[str, Any]:
        pack = state["evidence_pack"]
        if not pack or not pack.findings or not report_model:
            return {}
        _emit("正在综合研究结论与适用条件…", stage="write_report", actor="报告")
        try:
            remaining = report_deadline - time.monotonic() if report_deadline is not None else None
            if remaining is not None and remaining <= 0:
                raise TimeoutError("No time left for synthesis")
            async with asyncio.timeout(remaining):
                report = await write_report(provider, report_model, pack, state["notes"], config)
        except Exception as error:
            logging.getLogger(__name__).warning("Research report unavailable (%s)", type(error).__name__)
            _emit("报告未生成，保留已核验的证据包", stage="write_report", actor="报告", success=False)
            return {}
        _emit("研究报告已生成，引用编号已检查", stage="write_report", actor="报告", success=True)
        return {"report": report}

    graph = StateGraph(SupervisorState)
    graph.add_node("write_brief", write_brief_node)
    graph.add_node("supervisor", supervisor_node)
    graph.add_node("supervisor_tools", supervisor_tools_node)
    graph.add_node("verify_and_pack", verify_and_pack_node)

    graph.add_edge(START, "write_brief")
    graph.add_edge("write_brief", "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        route_after_supervisor,
        {"supervisor_tools": "supervisor_tools", "verify_and_pack": "verify_and_pack"},
    )
    graph.add_edge("supervisor_tools", "supervisor")
    if report_model:
        graph.add_node("write_report", write_report_node)
        graph.add_edge("verify_and_pack", "write_report")
        graph.add_edge("write_report", END)
    else:
        graph.add_edge("verify_and_pack", END)

    return graph.compile(checkpointer=False)

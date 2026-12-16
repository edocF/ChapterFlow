"""DeepSearchAgent 对外统一入口：封装总图、超时控制与结果解包。"""

import asyncio
import time

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from chapterflow.providers.base import LLMProvider
from chapterflow.research.models import EvidencePack
from chapterflow.research.state import SupervisorState
from chapterflow.research.supervisor import build_supervisor_graph
from chapterflow.runtime.events import ProgressCallback


class DeepSearchAgent:
    """独立可运行、可接入 Livingbook 的 Orchestrator-Worker 深度研究 Agent。"""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        search_tool: BaseTool | None = None,
        fetch_tool: BaseTool | None = None,
        planner_model: str | None = None,
        worker_model: str | None = None,
        max_iterations: int = 4,
        max_concurrent_units: int = 3,
        max_researcher_iterations: int = 5,
        max_tokens: int = 4096,
        timeout_seconds: float = 240.0,
        worker_timeout_seconds: float = 90.0,
    ) -> None:
        self.provider = provider
        self.search_tool = search_tool
        self.fetch_tool = fetch_tool
        self.planner_model = planner_model
        self.worker_model = worker_model
        self.max_iterations = max_iterations
        self.max_concurrent_units = max_concurrent_units
        self.max_researcher_iterations = max_researcher_iterations
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds
        self.worker_timeout_seconds = worker_timeout_seconds

    async def run(
        self,
        topic: str,
        *,
        config: RunnableConfig | None = None,
        on_progress: ProgressCallback | None = None,
        research_on: str | None = None,
    ) -> EvidencePack:
        pack, _ = await self.run_result(topic, config=config, on_progress=on_progress, research_on=research_on)
        return pack

    async def run_result(
        self,
        topic: str,
        *,
        config: RunnableConfig | None = None,
        on_progress: ProgressCallback | None = None,
        research_on: str | None = None,
        report_model: str | None = None,
    ) -> tuple[EvidencePack, str | None]:
        """Only callers consuming a report opt into the extra model call."""
        cleaned = topic.strip()
        if not cleaned:
            raise ValueError("Research topic must not be blank")

        start = time.monotonic()
        end = start + self.timeout_seconds
        soft_deadline = start + max(20.0, self.timeout_seconds - 25.0)
        if report_model:
            # Leave part of the existing total run budget for synthesis.
            soft_deadline = end - min(self.timeout_seconds * 0.30, 60.0)
        graph = build_supervisor_graph(
            self.provider,
            search_tool=self.search_tool,
            fetch_tool=self.fetch_tool,
            planner_model=self.planner_model,
            report_model=report_model,
            report_deadline=end - 0.5,
            worker_model=self.worker_model,
            max_iterations=self.max_iterations,
            max_concurrent_units=self.max_concurrent_units,
            max_researcher_iterations=self.max_researcher_iterations,
            max_tokens=self.max_tokens,
            on_progress=on_progress,
            research_on=research_on,
            deadline=soft_deadline,
            worker_timeout_seconds=self.worker_timeout_seconds,
        )
        initial_state: SupervisorState = {
            "topic": cleaned,
            "research_brief": "",
            "supervisor_messages": [],
            "research_iterations": 0,
            "notes": [],
            "raw_findings": [],
            "page_store": {},
            "page_titles": {},
            "queries_used": [],
            "gaps": [],
            "warnings": [],
            "evidence_pack": None,
        }
        async with asyncio.timeout(self.timeout_seconds):
            final = await graph.ainvoke(initial_state, config=config)

        pack = final.get("evidence_pack")
        if not isinstance(pack, EvidencePack):
            raise RuntimeError("DeepSearch graph finished without producing an EvidencePack")
        return pack, final.get("report")

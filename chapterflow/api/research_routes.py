"""独立 DeepSearch 测试与运行路由：不依赖 Livingbook 书籍或对话 Turn。"""

import asyncio
import time
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from chapterflow.agent.tools.search import WebSearchTool
from chapterflow.api.event_stream import event_response
from chapterflow.api.schemas.research import (
    CancelledResearchRun,
    ResearchRunView,
    ResearchStepView,
    StartedResearchRun,
    StartResearchRequest,
)
from chapterflow.config.schema import Config, ResearchConfig
from chapterflow.research.agent import DeepSearchAgent
from chapterflow.research.models import EvidencePack
from chapterflow.runtime.events import AgentEvent
from chapterflow.runtime.progress import ProgressRun
from chapterflow.tracing import build_run_config

router = APIRouter(prefix="/research", tags=["research"])


class ResearchRun(ProgressRun):
    """单次独立 DeepSearch 运行的状态、进度历史与取消控制。"""

    def __init__(
        self,
        agent: DeepSearchAgent,
        topic: str,
        *,
        research_on: str | None = None,
        history_limit: int = 512,
    ) -> None:
        run_id = uuid.uuid4().hex
        started = AgentEvent(
            turn_id=run_id,
            session_key=f"research:{run_id}",
            seq=0,
            kind="turn_started",
            stage="research",
            actor="DeepSearch",
            text=f"开始独立研究：{topic[:80]}",
        )
        super().__init__(started, history_limit)
        self.topic = topic
        self.evidence_pack: EvidencePack | None = None
        self.error: str | None = None
        self._started_at = time.monotonic()
        self._finished_at: float | None = None
        self._task: asyncio.Task[EvidencePack | None] = asyncio.create_task(
            self._run(agent, research_on=research_on)
        )

    @property
    def duration_seconds(self) -> float:
        end = self._finished_at if self._finished_at is not None else time.monotonic()
        return round(max(0.0, end - self._started_at), 3)

    async def _run(self, agent: DeepSearchAgent, *, research_on: str | None) -> EvidencePack | None:
        self._entered.set()
        try:
            base_cfg = build_run_config(
                self.session_key,
                user_id="user",
                tags=["deep_search", "standalone_api"],
            )
            run_config: dict[str, Any] = {
                **base_cfg,
                "metadata": {**base_cfg.get("metadata", {}), "agent_role": "deep_search"},
                "run_name": "deep_search",
            }
            self.evidence_pack = await agent.run(
                self.topic,
                config=run_config,  # type: ignore[arg-type]
                on_progress=self._record_progress,
                research_on=research_on,
            )
            self.status = "completed"
        except TimeoutError:
            self.status = "failed"
            self.error = f"DeepSearch timed out after {agent.timeout_seconds:.1f}s"
        except asyncio.CancelledError:
            self.status = "cancelled"
        except Exception as exc:
            self.status = "failed"
            self.error = f"DeepSearch failed ({type(exc).__name__}): {exc}"
        finally:
            self._finished_at = time.monotonic()
            self._record_progress("turn_finished", status=self.status, text=self.error or "")
        return self.evidence_pack

    def to_view(self) -> ResearchRunView:
        events = [
            ResearchStepView(
                seq=e.seq,
                kind=e.kind,
                stage=e.stage,
                actor=e.actor,
                text=e.text,
                detail=e.detail,
                success=e.success,
                occurred_at=e.occurred_at,
            )
            for e in self.retained_events()
        ]
        return ResearchRunView(
            run_id=self.id,
            topic=self.topic,
            status=self.status,
            duration_seconds=self.duration_seconds,
            evidence_pack=self.evidence_pack,
            events=events,
            error=self.error,
        )


def _ready(request: Request) -> None:
    if not getattr(request.app.state, "accepting", False):
        raise HTTPException(503, "Service is not ready or is shutting down")


def _find_run(request: Request, run_id: str) -> ResearchRun:
    _ready(request)
    run = request.app.state.research_runs.get(run_id)
    if run is None:
        raise HTTPException(404, "Research run not found or no longer retained")
    return run


@router.post("/runs", response_model=StartedResearchRun, status_code=202)
async def start_research_run(body: StartResearchRequest, request: Request):
    _ready(request)
    state = request.app.state
    provider = getattr(state, "provider", None) or getattr(
        getattr(getattr(state, "runtime", None), "agent", None), "provider", None
    )
    if provider is None:
        raise HTTPException(503, "LLM provider is not configured")

    cfg: Config | None = getattr(state, "config", None)
    rcfg = cfg.tools.research if cfg is not None else ResearchConfig()
    default_model = cfg.agents.defaults.model if cfg is not None else None

    search_tool = None
    fetch_tool = None
    if cfg is not None:
        search_cfg = cfg.tools.web.search
        if search_cfg.text_provider:
            search_tool = WebSearchTool(settings=search_cfg)
        agent_tools = getattr(getattr(state.runtime, "agent", None), "tools", None)
        fetch_tool = agent_tools.get("web_fetch") if agent_tools is not None else None

    agent = DeepSearchAgent(
        provider,
        search_tool=search_tool,
        fetch_tool=fetch_tool,
        planner_model=rcfg.planner_model or default_model,
        worker_model=rcfg.worker_model or default_model,
        max_iterations=body.max_iterations or rcfg.max_iterations,
        max_concurrent_units=body.max_concurrent_units or rcfg.max_concurrent_units,
        max_researcher_iterations=body.max_researcher_iterations or rcfg.max_researcher_iterations,
        timeout_seconds=body.timeout_seconds or rcfg.timeout_seconds,
        worker_timeout_seconds=body.worker_timeout_seconds or rcfg.worker_timeout_seconds,
    )

    async with state.control_lock:
        _ready(request)
        runs = state.research_runs
        if sum(not run.done for run in runs.values()) >= state.max_active_research_runs:
            raise HTTPException(429, "Too many active research runs")
        if len(runs) >= state.max_retained_turns:
            finished = next((key for key, run in runs.items() if run.done), None)
            if finished is None:
                raise HTTPException(429, "All research slots are busy")
            del runs[finished]
        run = ResearchRun(agent, body.topic, research_on=body.research_on)
        state.research_runs[run.id] = run

    return StartedResearchRun(
        run_id=run.id,
        topic=run.topic,
        status=run.status,
        events_url=f"/research/runs/{run.id}/events",
        result_url=f"/research/runs/{run.id}",
        cancel_url=f"/research/runs/{run.id}/cancel",
    )


@router.get("/runs", response_model=list[ResearchRunView])
async def list_research_runs(request: Request):
    _ready(request)
    return [run.to_view() for run in request.app.state.research_runs.values()]


@router.get("/runs/{run_id}", response_model=ResearchRunView)
async def get_research_run(run_id: str, request: Request):
    return _find_run(request, run_id).to_view()


@router.post("/runs/{run_id}/cancel", response_model=CancelledResearchRun)
async def cancel_research_run(run_id: str, request: Request):
    run = _find_run(request, run_id)
    async with request.app.state.control_lock:
        cancelled = await run.cancel()
    return CancelledResearchRun(cancelled=cancelled, run=run.to_view())


@router.get("/runs/{run_id}/events", responses={200: {"content": {"text/event-stream": {}}}})
async def research_run_events(run_id: str, request: Request, after: int = Query(default=-1, ge=-1)):
    run = _find_run(request, run_id)
    return event_response(request, run, after)

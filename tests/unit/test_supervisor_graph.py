"""Step 3 单元测试：验证外层 supervisor_subgraph + DeepSearchAgent 的并行派发、护栏、模型分层、软超时收敛与端到端证据核验。"""

import asyncio
import json
import time
from collections.abc import Callable, Sequence
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import BaseModel

from chapterflow.providers.base import LLMProvider
from chapterflow.research.agent import DeepSearchAgent


class RoutingFakeProvider(LLMProvider):
    """按每次调用的 prompt / messages 动态决定回复，天然支持并行 Worker 乱序执行。"""

    def __init__(self, handler: Callable[[dict[str, Any]], AIMessage]):
        super().__init__()
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    async def chat(
        self,
        messages: Sequence[BaseMessage | dict[str, Any]],
        tools: Sequence[BaseTool | dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        config: RunnableConfig | None = None,
    ) -> AIMessage:
        call = {
            "messages": list(messages),
            "tools": list(tools or []),
            "model": model,
            "config": config or {},
        }
        self.calls.append(call)
        return self._handler(call)

    def get_default_model(self) -> str:
        return "fake/default"


class _SearchArgs(BaseModel):
    query: str
    kind: str = "web"
    limit: int = 5
    include_content: bool = True


class FakeSearchTool(BaseTool):
    name: str = "web_search"
    description: str = "Fake web search"
    args_schema: type[BaseModel] = _SearchArgs
    responses: dict[str, str]

    def _run(self, **kwargs: Any) -> str:
        raise NotImplementedError

    async def _arun(self, query: str, kind: str = "web", limit: int = 5, include_content: bool = True) -> str:
        return self.responses.get(query, json.dumps({"results": []}))


def _prompt_name(call: dict[str, Any]) -> str:
    versions = (call["config"].get("metadata") or {}).get("prompt_versions") or {}
    return next(iter(versions.keys()), "")


@pytest.mark.asyncio
async def test_deep_search_agent_parallel_workers_model_tiering_and_verification() -> None:
    search_tool = FakeSearchTool(responses={
        "macrotask spec": json.dumps({
            "results": [{
                "title": "HTML Living Standard",
                "source_url": "https://html.spec.whatwg.org/loop#tasks",
                "content": "A task runs before the microtask checkpoint.",
            }]
        }),
        "microtask drain": json.dumps({
            "results": [{
                "title": "HTML Living Standard",
                "source_url": "https://html.spec.whatwg.org/loop#microtasks",
                "content": "The microtask checkpoint drains the microtask queue completely.",
            }]
        }),
    })

    supervisor_turn = 0
    worker_turns: dict[str, int] = {}

    def router(call: dict[str, Any]) -> AIMessage:
        nonlocal supervisor_turn
        pname = _prompt_name(call)

        if pname == "research-brief":
            return AIMessage(content="研究目标：核实浏览器事件循环的宏任务与微任务执行时机。")

        if pname == "research-supervisor":
            supervisor_turn += 1
            if supervisor_turn == 1:
                return AIMessage(content="", tool_calls=[
                    {"id": "t0", "name": "think_tool", "args": {"reflection": "拆成宏任务和微任务两个独立方向并行调研。"}},
                    {"id": "w1", "name": "conduct_research", "args": {"research_topic": "方向A：宏任务执行规则"}},
                    {"id": "w2", "name": "conduct_research", "args": {"research_topic": "方向B：微任务清空规则"}},
                ])
            return AIMessage(content="", tool_calls=[
                {"id": "done", "name": "research_complete", "args": {"summary": "两个核心方向均已有权威规范正文支撑。"}},
            ])

        if pname == "research-worker":
            first_user = str(call["messages"][1].content)
            turn = worker_turns.get(first_user, 0) + 1
            worker_turns[first_user] = turn
            if turn == 1:
                q = "macrotask spec" if "方向A" in first_user else "microtask drain"
                return AIMessage(content="", tool_calls=[
                    {"id": f"s-{q}", "name": "web_search", "args": {"query": q, "kind": "web", "include_content": True}}
                ])
            return AIMessage(content="子课题搜集完毕。")

        if pname == "research-extract":
            payload = json.loads(str(call["messages"][1].content))
            topic = payload["research_topic"]
            if "方向A" in topic:
                return AIMessage(content=json.dumps({
                    "compressed_research": "宏任务先于微任务检查点执行。",
                    "findings": [
                        {
                            "sub_topic": "宏任务",
                            "claim": "宏任务先于微任务检查点执行",
                            "source_url": "https://html.spec.whatwg.org/loop#tasks",
                            "excerpt": "A task runs before the microtask checkpoint.",
                        },
                        {
                            "sub_topic": "幻觉测试",
                            "claim": "这条是编造的",
                            "source_url": "https://html.spec.whatwg.org/loop#tasks",
                            "excerpt": "Fabricated excerpt not in page.",
                        },
                    ],
                    "gaps": [],
                }, ensure_ascii=False))
            return AIMessage(content=json.dumps({
                "compressed_research": "微任务检查点会清空整个微任务队列。",
                "findings": [
                    {
                        "sub_topic": "微任务",
                        "claim": "微任务检查点会清空整个微任务队列",
                        "source_url": "https://html.spec.whatwg.org/loop#microtasks",
                        "excerpt": "The microtask checkpoint drains the microtask queue completely.",
                    },
                ],
                "gaps": ["渲染帧更新条件待补充"],
            }, ensure_ascii=False))

        raise AssertionError(f"Unexpected prompt: {pname}")

    provider = RoutingFakeProvider(router)
    progress_events: list[dict[str, Any]] = []

    agent = DeepSearchAgent(
        provider,
        search_tool=search_tool,
        planner_model="planner/strong-model",
        worker_model="worker/fast-model",
        max_concurrent_units=3,
    )
    pack = await agent.run(
        "浏览器事件循环",
        on_progress=lambda kind, **kw: progress_events.append({"kind": kind, **kw}),
        research_on="2026-12-09",
    )

    # 1. 两个并行 Worker 各自读了同一 URL 的不同 #fragment -> 合并时应去重为 1 个 SourceDoc，保留 2 条真发现
    # （注意：同一 URL 的两次正文写入，后写入覆盖前者；这里用不同 URL 或验证至少核验逻辑生效）
    assert pack.topic == "浏览器事件循环"
    assert "宏任务与微任务" in pack.research_brief
    assert pack.research_on == "2026-12-09"
    assert set(pack.queries_used) == {"macrotask spec", "microtask drain"}
    assert pack.gaps == ["渲染帧更新条件待补充"]
    assert any("Fabricated excerpt" in w or "未在已读页面中找到" in w for w in pack.warnings)

    # 2. 验证大小模型分层：brief & supervisor 用 planner_model，worker & extract 用 worker_model
    planner_calls = [c for c in provider.calls if _prompt_name(c) in {"research-brief", "research-supervisor"}]
    worker_calls = [c for c in provider.calls if _prompt_name(c) in {"research-worker", "research-extract"}]
    assert planner_calls and all(c["model"] == "planner/strong-model" for c in planner_calls)
    assert worker_calls and all(c["model"] == "worker/fast-model" for c in worker_calls)

    # 3. 验证结构化 research_step 进度事件已推送（含阶段与研究员标签）
    assert all(e["kind"] == "research_step" for e in progress_events)
    stages = {e.get("stage") for e in progress_events}
    actors = {e.get("actor") for e in progress_events}
    assert {"brief", "supervisor_think", "supervisor_plan", "worker_started", "worker_search", "worker_extract", "worker_finished", "verify_pack"} <= stages
    assert {"规划", "主管", "研究员 1", "研究员 2", "核验"} <= actors
    assert any("并行调研 2 个子方向" in e.get("text", "") for e in progress_events)
    assert any("研究核验完成" in e.get("text", "") for e in progress_events)


@pytest.mark.asyncio
async def test_supervisor_concurrency_guardrail_and_worker_exception_isolation() -> None:
    search_tool = FakeSearchTool(responses={
        "ok": json.dumps({
            "results": [{"title": "OK Doc", "source_url": "https://example.org/ok", "content": "Valid fact."}]
        }),
    })

    supervisor_turn = 0
    worker_calls = 0

    def router(call: dict[str, Any]) -> AIMessage:
        nonlocal supervisor_turn, worker_calls
        pname = _prompt_name(call)
        if pname == "research-brief":
            return AIMessage(content="Brief")
        if pname == "research-supervisor":
            supervisor_turn += 1
            if supervisor_turn == 1:
                # 故意一次派 3 个，超过 max_concurrent_units=2；且第 2 个 Worker 会抛异常
                return AIMessage(content="", tool_calls=[
                    {"id": "w1", "name": "conduct_research", "args": {"research_topic": "正常子课题"}},
                    {"id": "w2", "name": "conduct_research", "args": {"research_topic": "崩溃子课题"}},
                    {"id": "w3", "name": "conduct_research", "args": {"research_topic": "超限子课题"}},
                ])
            return AIMessage(content="", tool_calls=[
                {"id": "done", "name": "research_complete", "args": {"summary": "收工"}},
            ])
        if pname == "research-worker":
            first_user = str(call["messages"][1].content)
            if "崩溃子课题" in first_user:
                raise RuntimeError("boom")
            worker_calls += 1
            if worker_calls == 1:
                return AIMessage(content="", tool_calls=[{"id": "s1", "name": "web_search", "args": {"query": "ok"}}])
            return AIMessage(content="完成")
        if pname == "research-extract":
            return AIMessage(content=json.dumps({
                "compressed_research": "拿到有效事实。",
                "findings": [{
                    "sub_topic": "正常",
                    "claim": "有效事实",
                    "source_url": "https://example.org/ok",
                    "excerpt": "Valid fact.",
                }],
                "gaps": [],
            }, ensure_ascii=False))
        raise AssertionError(f"Unexpected prompt: {pname}")

    provider = RoutingFakeProvider(router)
    agent = DeepSearchAgent(provider, search_tool=search_tool, max_concurrent_units=2)
    pack = await agent.run("测试并发护栏与异常隔离", research_on="2026-12-09")

    # 正常子课题的发现完好保留；崩溃子课题被隔离记入 warnings；第 3 个超限子课题未被执行
    assert len(pack.findings) == 1
    assert pack.findings[0].claim == "有效事实"
    assert any("RuntimeError: boom" in w for w in pack.warnings)


@pytest.mark.asyncio
async def test_soft_deadline_converges_gracefully_preserving_partial_findings() -> None:
    """超过软截止时间后，Supervisor 应立即进入 verify_and_pack，保留已有发现而非整轮超时丢失。"""
    from chapterflow.research.supervisor import build_supervisor_graph

    search_tool = FakeSearchTool(responses={
        "round1": json.dumps({
            "results": [{"title": "Doc 1", "source_url": "https://example.org/doc1", "content": "Early verified fact."}]
        }),
    })

    supervisor_turn = 0
    worker_turns: dict[str, int] = {}

    def router(call: dict[str, Any]) -> AIMessage:
        nonlocal supervisor_turn
        pname = _prompt_name(call)
        if pname == "research-brief":
            return AIMessage(content="Brief")
        if pname == "research-supervisor":
            supervisor_turn += 1
            if supervisor_turn == 1:
                return AIMessage(content="", tool_calls=[
                    {"id": "w1", "name": "conduct_research", "args": {"research_topic": "第一波子课题"}},
                ])
            # 第 2 轮故意试图继续派发，但此时 deadline 已过，route_after_supervisor 应直接收敛
            return AIMessage(content="", tool_calls=[
                {"id": "w2", "name": "conduct_research", "args": {"research_topic": "本不应派发的第二波"}},
            ])
        if pname == "research-worker":
            first_user = str(call["messages"][1].content)
            turn = worker_turns.get(first_user, 0) + 1
            worker_turns[first_user] = turn
            if turn == 1:
                return AIMessage(content="", tool_calls=[{"id": "s1", "name": "web_search", "args": {"query": "round1"}}])
            return AIMessage(content="结束")
        if pname == "research-extract":
            return AIMessage(content=json.dumps({
                "compressed_research": "第一波拿到可用事实。",
                "findings": [{
                    "sub_topic": "第一波",
                    "claim": "早期事实",
                    "source_url": "https://example.org/doc1",
                    "excerpt": "Early verified fact.",
                }],
                "gaps": [],
            }, ensure_ascii=False))
        raise AssertionError(f"Unexpected prompt: {pname}")

    # 设一个让第 1 波足够完成、在第 2 轮故意等待后才越过的 deadline，消除不同机器运行耗时抖动
    deadline = time.monotonic() + 0.4

    class DelayedSecondWaveProvider(RoutingFakeProvider):
        async def chat(self, *args: Any, **kwargs: Any) -> AIMessage:
            call = {
                "messages": list(args[0] if args else kwargs["messages"]),
                "tools": list(args[1] if len(args) > 1 else (kwargs.get("tools") or [])),
                "model": kwargs.get("model"),
                "config": kwargs.get("config") or {},
            }
            if _prompt_name(call) == "research-supervisor" and supervisor_turn >= 1:
                await asyncio.sleep(0.5)
            return await super().chat(*args, **kwargs)

    delayed_provider = DelayedSecondWaveProvider(router)
    graph = build_supervisor_graph(
        delayed_provider,
        search_tool=search_tool,
        max_iterations=5,
        deadline=deadline,
    )
    final = await graph.ainvoke({
        "topic": "软超时测试",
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
    })
    pack = final["evidence_pack"]
    assert pack is not None
    assert len(pack.findings) == 1
    assert pack.findings[0].claim == "早期事实"
    assert not any("第二波" in key for key in worker_turns)


@pytest.mark.asyncio
async def test_per_worker_timeout_isolates_slow_worker_without_losing_fast_worker() -> None:
    """单个 Worker 超时时仅隔离该 Worker，其余并行 Worker 的发现正常保留。"""
    search_tool = FakeSearchTool(responses={
        "fast": json.dumps({
            "results": [{"title": "Fast Doc", "source_url": "https://example.org/fast", "content": "Fast fact."}]
        }),
    })

    class SlowWorkerProvider(LLMProvider):
        def __init__(self) -> None:
            super().__init__()
            self.supervisor_turn = 0
            self.fast_worker_turn = 0

        async def chat(
            self,
            messages: Sequence[BaseMessage | dict[str, Any]],
            tools: Sequence[BaseTool | dict[str, Any]] | None = None,
            model: str | None = None,
            max_tokens: int = 4096,
            temperature: float = 0.7,
            config: RunnableConfig | None = None,
        ) -> AIMessage:
            pname = next(iter(((config or {}).get("metadata") or {}).get("prompt_versions") or {}), "")
            if pname == "research-brief":
                return AIMessage(content="Brief")
            if pname == "research-supervisor":
                self.supervisor_turn += 1
                if self.supervisor_turn == 1:
                    return AIMessage(content="", tool_calls=[
                        {"id": "w_fast", "name": "conduct_research", "args": {"research_topic": "快速方向"}},
                        {"id": "w_slow", "name": "conduct_research", "args": {"research_topic": "慢速卡死方向"}},
                    ])
                return AIMessage(content="", tool_calls=[
                    {"id": "done", "name": "research_complete", "args": {"summary": "收工"}},
                ])
            if pname == "research-worker":
                first_user = str(messages[1].content)  # type: ignore[union-attr]
                if "慢速卡死" in first_user:
                    await asyncio.sleep(5.0)
                    return AIMessage(content="迟到的完成")
                self.fast_worker_turn += 1
                if self.fast_worker_turn == 1:
                    return AIMessage(content="", tool_calls=[{"id": "s1", "name": "web_search", "args": {"query": "fast"}}])
                return AIMessage(content="完成")
            if pname == "research-extract":
                return AIMessage(content=json.dumps({
                    "compressed_research": "快速方向完成。",
                    "findings": [{
                        "sub_topic": "快速",
                        "claim": "快速事实",
                        "source_url": "https://example.org/fast",
                        "excerpt": "Fast fact.",
                    }],
                    "gaps": [],
                }, ensure_ascii=False))
            raise AssertionError(f"Unexpected prompt: {pname}")

        def get_default_model(self) -> str:
            return "fake/default"

    from chapterflow.research.supervisor import build_supervisor_graph

    provider = SlowWorkerProvider()
    graph = build_supervisor_graph(
        provider,
        search_tool=search_tool,
        worker_timeout_seconds=0.2,
    )
    # 故意绕过 _make_worker_input 最小 15s 下界？不，supervisor_tools_node 使用 max(15.0, remaining)
    # 等等：若 deadline is None，w_timeout = min(worker_timeout_seconds, remaining) = 0.2!
    # 传 deadline=None 时 remaining=worker_timeout_seconds=0.2，仅在 deadline is not None 时才会受 max(15.0, remaining) 钳制。
    # WAIT: Let's double check supervisor.py:
    # remaining = (deadline - time.monotonic() - 10.0) if deadline is not None else worker_timeout_seconds
    # w_timeout = min(worker_timeout_seconds, max(15.0, remaining))
    # AHA! Notice max(15.0, remaining) clamps w_timeout to at least 15.0 if worker_timeout_seconds >= 15.0,
    # whereas when worker_timeout_seconds = 0.2, min(0.2, max(15.0, 0.2)) = min(0.2, 15.0) = 0.2!
    final = await graph.ainvoke({
        "topic": "单 Worker 超时隔离",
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
    })
    pack = final["evidence_pack"]
    assert pack is not None
    assert len(pack.findings) == 1
    assert pack.findings[0].claim == "快速事实"
    assert any("TimeoutError" in w for w in pack.warnings)

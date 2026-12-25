# ChapterFlow Workflow + Multi-Agent Book Authoring Implementation Plan

> 历史设计。ChapterFlow 现以逐章生成高质量教程为目标。本文涉及选择题、掌握度和自适应续章的设计属于早期方案。以[现行产品方向](../../chapterflow-overview.md)为准。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build ChapterFlow's five-stage closed-loop book authoring Workflow and Stage-0 Course Lead on top of the refactored `create_agent` + `AgentMiddleware` + LangGraph `StateGraph` architecture, delivering deep progressive chapters with dual-mode (`simulator` / `scenario`) interactions and dual-critic blind review.

**Architecture:** Each specialized stage role (Course Lead, 4-track Researchers + Synthesizer, Pedagogical Architect, Lead Author, Interactive & Visual Specialist, Editorial Layout Specialist, Simulated Reader Critic, Visual Layout Critic) is assembled via `build_stage_agent(...)` using `langchain.agents.create_agent` with tailored tools and reused middleware from `chapterflow/agent/middleware/`. A deterministic `langgraph.graph.StateGraph` (backed by `AsyncSqliteSaver` and chapter artifact files under `.chapterflow/books/<book_id>/authoring/`) orchestrates the stages, parallel fan-outs, Playwright visual self-check loops, and bounded (max 2) targeted revision routing.

**Tech Stack:** Python 3.12, `langchain.agents.create_agent`, `langchain.agents.middleware`, `langgraph` (`StateGraph`, `AsyncSqliteSaver`), Pydantic v2, FastAPI, OpenSandbox, Playwright (Chromium/Edge), React/TypeScript (`ui/src/chapter/`), `pytest` + `FakeChatModel`.

**Spec:** `docs/superpowers/specs/2026-12-17-workflow-multi-agent-book-authoring-design.md`

---

## Global Constraints

- **Stage Agent Pattern:** Every stage agent MUST be constructed via `langchain.agents.create_agent` with role-specific tools and reused middleware from `chapterflow/agent/middleware/` (`ProgressMiddleware`, `InvalidToolCallMiddleware`, `ModelCallLimitMiddleware`, `ToolErrorMiddleware`, and conditionally `SandboxMiddleware`, `WebResultMiddleware`, `InspectImageMiddleware`, `ToolFoldingMiddleware`, `AskUserMiddleware`).
- **Workflow Orchestration:** Stage transitions, parallel branches, revision caps (max 2 rounds), and publication gates MUST be deterministic LangGraph `StateGraph` edges—never agent self-routing.
- **Prompt Caching (per `AGENTS.md`):** Freeze `turn_started_at`, environment snapshot, and request attachments once at turn/stage entry; keep tool lists, order, and schemas static across adjacent calls; stream live progress exclusively via `RunContext.on_progress` (never inject clocks, counters, or progress into message prefixes); report `input_tokens`, `cache_read`, `cache_miss`, and latency separately.
- **Clean Cutover:** Retire legacy single-agent authoring loop (`chapterflow/livingbook/agent.py` + `BookCompletionMiddleware` loop) in favor of the new Workflow; upgrade `chapter-package` & `learning-event` schemas cleanly without maintaining dual v1/v2 authoring runtimes.
- **Single-Book Lock & Trigger Rules:** While a chapter Workflow runs (2–5 min), the book is locked (progress viewing + cancel only; no concurrent goal edits/chat). Next chapter starts ONLY on explicit user trigger ("生成下一章" or user confirmation)—no background pre-generation.
- **Blueprint Re-confirmation Gate:** Stage 0 updates `BookBlueprint` silently for single-chapter focus/difficulty adjustments, but MUST pause via `AskUserMiddleware` for explicit user re-confirmation whenever unwritten chapters are added, removed, or reordered.
- **Dual-Critic Blind Gate & Tiered Fallback:** Stage 5 uses ONLY two isolated critics (Simulated Target Reader + Full-Chapter Visual Layout Critic)—no separate fact-checker critic agent. Max 2 repair rounds (stage 3B self-check max 2 rounds; stage 5 full-chapter repair max 2 rounds). If blockers remain after 2 rounds: halt unpublished on pedagogical/migration blockers; degrade failing non-critical interactive widgets to static fallback + warning before publishing.
- **Chapter Size & Interactive Density Defaults:** 3–5 progressive sections per chapter; 1–2 high-craft interactive components (`scenario` via declarative DSL + trusted React component; `simulator` via network-isolated sandboxed iframe + schema-validated `postMessage` telemetry bridge).

## Review Focus

1. **Partial research failure resilience (Task 3):** When 1 of the 4 parallel research tracks returns empty results or times out, Stage 1 must still synthesize the remaining 3 tracks and explicitly record the missing topic under `ResearchBrief.evidence_gaps` without failing the Workflow or fabricating sources.
2. **Mid-section crash/cancel recovery & cache prefix freeze (Task 9):** Canceling Stage 3A during Section 2/4 and resuming must resume from Section 2 without re-running Stage 1, Stage 2, or Section 1, and must preserve the exact frozen `turn_started_at` from the original run.
3. **Priority of pedagogical blockers over widget degradation at cap (Task 8):** If round-2 Stage 5 review returns BOTH a pedagogical skip/migration failure AND a `simulator` render failure, the gate must halt publication (`status="halted"`) rather than degrading and publishing.
4. **Blueprint structural vs. minor edit gating (Task 10):** Adding/removing/reordering unwritten chapters in Stage 0 triggers an `AskUserMiddleware` interrupt requiring confirmation, whereas updating an unwritten chapter's `focus` or `prerequisites` note proceeds without interrupting.
5. **Untrusted `postMessage` bridge isolation (Task 10):** Malformed, oversized (>8 KiB), wrong-type, or unknown-`interaction_id` `postMessage` payloads from a `simulator` iframe must be silently dropped by the UI bridge without emitting `LearningEvent` records or throwing runtime errors.

---

## File Structure

### New Modules (`chapterflow/authoring/`)
- `chapterflow/authoring/__init__.py` — Public package exports (`AuthoringWorkflow`, `CourseLeadAgent`).
- `chapterflow/authoring/models.py` — Pydantic v2 schemas for `BookBlueprint`, `ResearchBrief`, `ChapterScript`, `SectionDraft`, `InteractiveArtifact`, `ReviewReport`, and `AuthoringState` (`TypedDict` for LangGraph).
- `chapterflow/authoring/artifacts.py` — `ArtifactStore` persisting stage artifacts & section checkpoints atomically under `.chapterflow/books/<book_id>/authoring/` with selective downstream invalidation.
- `chapterflow/authoring/stage_agent.py` — `StageAgentSpec` & `build_stage_agent(...)` compiling `create_agent` + reused `chapterflow/agent/middleware/` stack with stage/actor progress tagging and frozen environment context.
- `chapterflow/authoring/render_worker.py` — `PlaywrightRenderWorker` launching isolated local `ui/` chapter preview + headless browser capture (light/dark screenshots, console/pageerror capture, interactive click/input smoke actions).
- `chapterflow/authoring/stages/__init__.py` — Exports the 5 stage node factories.
- `chapterflow/authoring/stages/research.py` — Stage 1: 4-track parallel `create_agent` researchers + `ResearchBrief` synthesizer node.
- `chapterflow/authoring/stages/architect.py` — Stage 2: `PedagogicalArchitect` `create_agent` producing `ChapterScript` (3–5 sections, running example, `simulator`/`scenario` specs, hidden transfer task).
- `chapterflow/authoring/stages/author.py` — Stage 3A: serial section-by-section `LeadAuthor` `create_agent` + end-of-chapter synthesis assessment + targeted single-section repair.
- `chapterflow/authoring/stages/interactive.py` — Stage 3B: `InteractiveSpecialist` `create_agent` authoring `scenario` DSL / `simulator` HTML+JS + images, running max-2-round `PlaywrightRenderWorker` multimodal self-repair.
- `chapterflow/authoring/stages/editorial.py` — Stage 4: `EditorialLayout` `create_agent` merging drafts + artifacts, highlighting mental models, pitfall callouts, comparison tables, and takeaway checklist, and compiling `CandidateChapter`.
- `chapterflow/authoring/stages/review.py` — Stage 5: parallel `SimulatedReader` + `VisualLayoutCritic` `create_agent` nodes, `ReviewReport` aggregator, and deterministic `route_after_review` / `finalize_publication` gate.
- `chapterflow/authoring/workflow.py` — `AuthoringWorkflow` building & compiling the outer LangGraph `StateGraph` with `AsyncSqliteSaver` and exposing `run_chapter` / `resume_chapter` / `cancel`.
- `chapterflow/authoring/course_lead.py` — Stage 0: `CourseLeadAgent` (`create_agent` + `AskUserMiddleware` + `BookBlueprint` tools + feedback ingestion + structural change detector).

### Modified Files
- `chapterflow/runtime/events.py` — Add stage/artifact event kinds (`stage_started`, `stage_finished`, `review_round`, `publication_halted`, `publication_degraded`).
- `chapterflow/livingbook/service.py` — Wire `CourseLeadAgent` and `AuthoringWorkflow`, enforce single-book generation lock, and enforce explicit user trigger for next chapter.
- `chapterflow/livingbook/chapter_contract.py` & `contracts/` — Extend chapter contract for `ScenarioSandbox` DSL props, `SimulatorBridge` telemetry spec, and optional degraded widget notice.
- `chapterflow/api/app.py` & `chapterflow/api/book_routes.py` — Route book chat/generation turns through `CourseLeadAgent` + `AuthoringWorkflow` and expose stage progress & halted-review status.
- `ui/src/chapter/` (`ScenarioSandbox.tsx`, `InteractiveDemo.tsx`, `registry.tsx`, `LearningRuntime.tsx`) — Render trusted `ScenarioSandbox` DSL and add schema-validated `postMessage` bridge for `simulator` iframes.

---

### Task 1: Intermediate Artifact Schemas & Stage Checkpoint Store

**Files:**
- Create: `chapterflow/authoring/__init__.py`
- Create: `chapterflow/authoring/models.py`
- Create: `chapterflow/authoring/artifacts.py`
- Test: `tests/unit/authoring/test_models_and_artifacts.py`

**Interfaces:**
- Consumes: `pydantic.BaseModel`, `typing.TypedDict`
- Produces:
  - `BookBlueprint`, `BlueprintChapter`, `ResearchBrief`, `ResearchFinding`, `ChapterScript`, `SectionSpec`, `InteractiveSpec`, `SectionDraft`, `InteractiveArtifact`, `ReviewFinding`, `ReviewReport`, `AuthoringState` in `chapterflow/authoring/models.py`
  - `ArtifactStore(root: Path, book_id: str, chapter_key: str)` with `save_json(name: str, model: BaseModel) -> Path`, `load_json(name: str, cls: type[T]) -> T | None`, `invalidate_from(stage: Literal["research", "architect", "author", "interactive", "editorial", "review"], *, section_ids: set[str] | None = None, component_ids: set[str] | None = None) -> list[str]` in `chapterflow/authoring/artifacts.py`

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from chapterflow.authoring.artifacts import ArtifactStore
from chapterflow.authoring.models import (
    BlueprintChapter,
    BookBlueprint,
    ChapterScript,
    InteractiveSpec,
    SectionDraft,
    SectionSpec,
)

def test_blueprint_and_script_validation_rejects_out_of_range_sections():
    bp = BookBlueprint(
        book_id="b1",
        title="Async Python",
        goal="Master asyncio",
        learner_profile="Knows sync Python",
        chapters=[BlueprintChapter(chapter_key="01", title="Event Loop", intent="Understand loop", status="pending")],
    )
    assert bp.chapters[0].chapter_key == "01"
    # ChapterScript must require 3..5 sections by default and valid interaction kind.
    import pytest
    with pytest.raises(ValueError):
        ChapterScript(
            chapter_key="01",
            title="Event Loop",
            running_example="HTTP scraper",
            glossary={},
            sections=[SectionSpec(section_id="s1", title="Only one", entry_state="a", conflict="b", target_leap="c", hook="d")],
            interactions=[InteractiveSpec(component_id="sim1", section_id="s1", kind="simulator", placement="before_explain", title="Loop", prompt_goal="See ticks", initial_state={}, controls=[], expected_insight="x", telemetry_fields=["step"])],
            hidden_transfer_task={"scenario": "s", "criteria": ["c1"]},
        )

def test_artifact_store_persists_and_selectively_invalidates(tmp_path: Path):
    store = ArtifactStore(tmp_path, "b1", "01")
    d1 = SectionDraft(section_id="s1", title="S1", markdown="body1", summary_for_next="sum1", interaction_anchors=[])
    d2 = SectionDraft(section_id="s2", title="S2", markdown="body2", summary_for_next="sum2", interaction_anchors=[])
    store.save_json("sections/s1.json", d1)
    store.save_json("sections/s2.json", d2)
    removed = store.invalidate_from("author", section_ids={"s2"})
    assert "sections/s2.json" in removed
    assert store.load_json("sections/s1.json", SectionDraft) is not None
    assert store.load_json("sections/s2.json", SectionDraft) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_models_and_artifacts.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring'`

- [ ] **Step 3: Implement models and `ArtifactStore`**

- Define all 6 Pydantic v2 contract models and `AuthoringState(TypedDict)` in `chapterflow/authoring/models.py`, enforcing `3 <= len(sections) <= 5` on `ChapterScript`, `1 <= len(interactions) <= 2`, and `kind: Literal["simulator", "scenario"]` on `InteractiveSpec`.
- Implement `ArtifactStore` in `chapterflow/authoring/artifacts.py` using atomic temp-file write + replace under `<root>/books/<book_id>/authoring/<chapter_key>/` and stage-ordered `invalidate_from` supporting targeted `section_ids` / `component_ids` cleanup.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_models_and_artifacts.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/__init__.py chapterflow/authoring/models.py chapterflow/authoring/artifacts.py tests/unit/authoring/test_models_and_artifacts.py
git commit -m "feat(authoring): add workflow artifact schemas and selective artifact store"
```

---

### Task 2: Reusable `build_stage_agent` Factory (`create_agent` + Existing Middleware Stack)

**Files:**
- Create: `chapterflow/authoring/stage_agent.py`
- Modify: `chapterflow/runtime/events.py` (add `stage_started`, `stage_finished`, `review_round`, `publication_halted`, `publication_degraded` to `EventKind`)
- Test: `tests/unit/authoring/test_stage_agent.py`

**Interfaces:**
- Consumes: `langchain.agents.create_agent`, `chapterflow.agent.middleware.*`, `chapterflow.agent.state.ChapterFlowAgentState`, `chapterflow.agent.state.RunContext`, `chapterflow.providers.chat_model.make_chat_model`
- Produces:
  - `StageAgentSpec` dataclass (`stage: str`, `actor: str`, `system_prompt: str`, `tools: Sequence[BaseTool]`, `max_iterations: int = 12`, `use_sandbox: bool = False`, `use_web_results: bool = False`, `use_inspect_image: bool = False`, `use_tool_folding: bool = False`, `response_format: type[BaseModel] | None = None`, `model_override: str | None = None`)
  - `build_stage_agent(spec: StageAgentSpec, *, chat_model: BaseChatModel, sandbox: SandboxManager | None = None, tool_folding: ToolFoldingConfig | None = None, inspect_tool: InspectImageTool | None = None, checkpointer: BaseCheckpointSaver | None = None)`
  - `run_stage_agent(agent, prompt: str, *, stage: str, actor: str, thread_id: str, frozen_env: str, on_progress: ProgressCallback | None = None, sandbox_binding: dict | None = None) -> dict[str, Any]`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel
from chapterflow.authoring.stage_agent import StageAgentSpec, build_stage_agent, run_stage_agent
from tests.fakes.chat_model import FakeChatModel

class _Out(BaseModel):
    title: str

@pytest.mark.asyncio
async def test_build_and_run_stage_agent_tags_progress_and_freezes_env():
    events = []
    model = FakeChatModel(replies=[AIMessage(content='{"title": "Loop"}')])
    spec = StageAgentSpec(
        stage="architect",
        actor="PedagogicalArchitect",
        system_prompt="Design a chapter script.",
        tools=[],
        max_iterations=4,
    )
    agent = build_stage_agent(spec, chat_model=model)
    result = await run_stage_agent(
        agent,
        "Build script",
        stage="architect",
        actor="PedagogicalArchitect",
        thread_id="book1:01:architect",
        frozen_env="<env turn_started_at='2026-12-18T10:00:00Z'/>",
        on_progress=lambda kind, **kw: events.append((kind, kw)),
    )
    assert result["output_text"] == '{"title": "Loop"}'
    assert any(k == "stage_started" and kw["stage"] == "architect" and kw["actor"] == "PedagogicalArchitect" for k, kw in events)
    assert any(k == "model_started" and kw["stage"] == "architect" and kw["actor"] == "PedagogicalArchitect" for k, kw in events)
    # Re-running with same frozen_env keeps identical system+human prefix in FakeChatModel.calls.
    assert "2026-12-18T10:00:00Z" in str(model.calls[0]["messages"][1].content)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_agent.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring.stage_agent'`

- [ ] **Step 3: Implement `stage_agent.py` and extend `EventKind`**

- Add the 5 workflow event kinds to `EventKind` in `chapterflow/runtime/events.py`.
- In `chapterflow/authoring/stage_agent.py`, implement `build_stage_agent` wrapping `langchain.agents.create_agent(...)` with `InvalidToolCallMiddleware()`, `ProgressMiddleware()`, `ModelCallLimitMiddleware(run_limit=spec.max_iterations, exit_behavior="end")`, conditional `WebResultMiddleware` / `ToolFoldingMiddleware` / `InspectImageMiddleware` / `SandboxMiddleware`, and `ToolErrorMiddleware`.
- Wrap `on_progress` inside `run_stage_agent` so every emitted `ProgressMiddleware` event automatically carries `stage=stage, actor=actor` unless already provided, and prepend `frozen_env` deterministically without reading wall-clock time during the run.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_agent.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/runtime/events.py chapterflow/authoring/stage_agent.py tests/unit/authoring/test_stage_agent.py
git commit -m "feat(authoring): add create_agent-based stage agent builder reusing middleware"
```

---

### Task 3: Stage 1 — 4-Track Parallel Research & `ResearchBrief` Synthesizer

**Files:**
- Create: `chapterflow/authoring/stages/__init__.py`
- Create: `chapterflow/authoring/stages/research.py`
- Test: `tests/unit/authoring/test_stage_research.py`

**Interfaces:**
- Consumes: `StageAgentSpec`, `build_stage_agent`, `run_stage_agent`, `WebSearchTool`, `WebFetchTool`, `ArtifactStore`, `AuthoringState`
- Produces: `make_research_node(chat_model: BaseChatModel, search_tool: BaseTool | None, fetch_tool: BaseTool | None, artifact_root: Path) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]` returning `{"research_brief": ResearchBrief, "current_stage": "architect"}`

- [ ] **Step 1: Write the failing test**

```python
import json, pytest
from langchain_core.messages import AIMessage
from chapterflow.authoring.models import BlueprintChapter, BookBlueprint, ResearchBrief
from chapterflow.authoring.stages.research import make_research_node
from tests.fakes.chat_model import FakeChatModel

@pytest.mark.asyncio
async def test_research_node_synthesizes_four_tracks_and_records_partial_gap(tmp_path):
    # 4 track replies (3 succeed, track 4 raises RuntimeError or returns empty) + 1 synthesizer reply.
    brief_json = ResearchBrief(
        chapter_key="01",
        findings=[{"track": "primary_docs", "claim": "Event loop runs one callback at a time", "quote": "runs one", "url": "https://docs.python.org/3/", "applicability": "Single thread"}],
        analogies=["Single-lane kitchen pass"],
        case_studies=["Async HTTP crawler"],
        misconceptions=["await creates a thread"],
        evidence_gaps=["Track misconceptions timed out; verify common async/await myths locally"],
    ).model_dump_json()
    calls = {"n": 0}
    def reply_fn(messages, **_):
        calls["n"] += 1
        sys_text = str(messages[0].content)
        if "Track: misconceptions" in sys_text:
            raise TimeoutError("search backend timeout")
        if "Synthesize" in sys_text:
            return AIMessage(content=brief_json)
        return AIMessage(content=json.dumps({"notes": ["verified note"], "sources": ["https://docs.python.org/3/"]}))
    model = FakeChatModel(replies=[reply_fn] * 6)
    node = make_research_node(model, search_tool=None, fetch_tool=None, artifact_root=tmp_path)
    state = {
        "book_id": "b1", "chapter_key": "01", "frozen_env": "<env/>",
        "blueprint": BookBlueprint(book_id="b1", title="T", goal="G", learner_profile="P", chapters=[BlueprintChapter(chapter_key="01", title="Loop", intent="Understand", status="pending")]),
    }
    out = await node(state, {"configurable": {"thread_id": "b1:01"}})
    assert len(out["research_brief"].findings) == 1
    assert any("misconceptions" in gap for gap in out["research_brief"].evidence_gaps)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_research.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring.stages'`

- [ ] **Step 3: Implement `chapterflow/authoring/stages/research.py`**

- Spawn 4 parallel `build_stage_agent` track workers (`primary_docs`, `pedagogy`, `real_cases`, `misconceptions`) via `asyncio.gather(..., return_exceptions=True)` equipped with `web_search` + `web_fetch` (if available) + `WebResultMiddleware`.
- Collect successful track outputs and convert any failed/timed-out track into an explicit gap entry rather than crashing the node (covers **Review Focus #1**).
- Run a 5th `ResearchSynthesizer` `create_agent` call to assemble and validate `ResearchBrief`, persist `research_brief.json` via `ArtifactStore`, and return state update. Also support targeted `supplemental_queries` from `state.get("pending_repair")` on revision rounds.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_research.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/stages/__init__.py chapterflow/authoring/stages/research.py tests/unit/authoring/test_stage_research.py
git commit -m "feat(authoring): implement Stage 1 4-track parallel research and synthesis node"
```

---

### Task 4: Stage 2 — Pedagogical Architect (`ChapterScript`) Node

**Files:**
- Create: `chapterflow/authoring/stages/architect.py`
- Test: `tests/unit/authoring/test_stage_architect.py`

**Interfaces:**
- Consumes: `build_stage_agent`, `run_stage_agent`, `ArtifactStore`, `AuthoringState` (`blueprint`, `research_brief`, optional `pending_repair`)
- Produces: `make_architect_node(chat_model: BaseChatModel, artifact_root: Path) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]` returning `{"chapter_script": ChapterScript, "current_stage": "produce"}`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from langchain_core.messages import AIMessage
from chapterflow.authoring.models import ChapterScript, InteractiveSpec, ResearchBrief, SectionSpec
from chapterflow.authoring.stages.architect import make_architect_node
from tests.fakes.chat_model import FakeChatModel

@pytest.mark.asyncio
async def test_architect_node_outputs_validated_script_and_auto_selects_interaction(tmp_path):
    script = ChapterScript(
        chapter_key="01",
        title="Event Loop",
        running_example="Single-threaded web fetcher",
        glossary={"coro": "Coroutine object"},
        sections=[
            SectionSpec(section_id="s1", title="Why blocking hurts", entry_state="knows sync", conflict="UI freezes", target_leap="Need non-blocking wait", hook="What schedules tasks?"),
            SectionSpec(section_id="s2", title="Tick by tick", entry_state="knows wait", conflict="Order of callbacks", target_leap="Trace ready queue", hook="How to debug stalls?"),
            SectionSpec(section_id="s3", title="Diagnose a stall", entry_state="traces queue", conflict="CPU work inside async", target_leap="Spot loop blockers", hook="Apply to new code"),
        ],
        interactions=[
            InteractiveSpec(component_id="sim_loop", section_id="s2", kind="simulator", placement="before_explain", title="Loop Stepper", prompt_goal="Step ready queue", initial_state={"queue": []}, controls=["step"], expected_insight="Single active task", telemetry_fields=["steps_taken"]),
            InteractiveSpec(component_id="sc_stall", section_id="s3", kind="scenario", placement="after_explain", title="Prod Freeze Triage", prompt_goal="Pick fix", initial_state={"latency_ms": 900}, controls=["choose_fix"], expected_insight="Offload CPU", telemetry_fields=["decisions"]),
        ],
        hidden_transfer_task={"scenario": "Fix an async bot freezing on CSV parse", "criteria": ["Identify CPU block", "Offload to executor"]},
    )
    model = FakeChatModel(replies=[AIMessage(content=script.model_dump_json())])
    node = make_architect_node(model, artifact_root=tmp_path)
    out = await node(
        {"book_id": "b1", "chapter_key": "01", "frozen_env": "<env/>", "research_brief": ResearchBrief(chapter_key="01", findings=[], analogies=[], case_studies=[], misconceptions=[], evidence_gaps=[])},
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert len(out["chapter_script"].sections) == 3
    assert {i.kind for i in out["chapter_script"].interactions} == {"simulator", "scenario"}
    assert (tmp_path / "books" / "b1" / "authoring" / "01" / "chapter_script.json").exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_architect.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring.stages.architect'`

- [ ] **Step 3: Implement `chapterflow/authoring/stages/architect.py`**

- Build a `PedagogicalArchitect` agent via `build_stage_agent` whose prompt forbids writing chapter prose and instructs designing 3–5 progressive sections, a single `running_example` + `glossary`, key takeaway anchors, 1–2 auto-selected `simulator`/`scenario` `InteractiveSpec`s, and a non-leaked `hidden_transfer_task`.
- Validate the JSON output against `ChapterScript` (with 1 bounded schema-repair retry via the same `create_agent` thread if invalid JSON/constraints), persist `chapter_script.json`, and return `{"chapter_script": script}`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_architect.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/stages/architect.py tests/unit/authoring/test_stage_architect.py
git commit -m "feat(authoring): implement Stage 2 pedagogical architect node"
```

---

### Task 5: Stage 3A — Serial Section-by-Section `LeadAuthor` Node

**Files:**
- Create: `chapterflow/authoring/stages/author.py`
- Test: `tests/unit/authoring/test_stage_author.py`

**Interfaces:**
- Consumes: `build_stage_agent`, `run_stage_agent`, `ArtifactStore`, `AuthoringState` (`chapter_script`, `research_brief`, `section_drafts`, `pending_repair`)
- Produces: `make_author_node(chat_model: BaseChatModel, artifact_root: Path) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]` returning `{"section_drafts": dict[str, SectionDraft], "assessment": dict[str, Any]}`

- [ ] **Step 1: Write the failing test**

```python
import json, pytest
from langchain_core.messages import AIMessage
from chapterflow.authoring.models import ChapterScript, InteractiveSpec, ResearchBrief, SectionDraft, SectionSpec
from chapterflow.authoring.stages.author import make_author_node
from tests.fakes.chat_model import FakeChatModel

@pytest.mark.asyncio
async def test_author_node_writes_sections_serially_and_only_rewrites_targeted_section_on_repair(tmp_path):
    script = ChapterScript(
        chapter_key="01", title="Loop", running_example="Scraper", glossary={},
        sections=[
            SectionSpec(section_id="s1", title="S1", entry_state="e1", conflict="c1", target_leap="l1", hook="h1"),
            SectionSpec(section_id="s2", title="S2", entry_state="e2", conflict="c2", target_leap="l2", hook="h2"),
            SectionSpec(section_id="s3", title="S3", entry_state="e3", conflict="c3", target_leap="l3", hook="h3"),
        ],
        interactions=[InteractiveSpec(component_id="sim1", section_id="s2", kind="simulator", placement="before_explain", title="Sim", prompt_goal="g", initial_state={}, controls=[], expected_insight="i", telemetry_fields=[])],
        hidden_transfer_task={"scenario": "x", "criteria": ["y"]},
    )
    replies = [
        AIMessage(content=SectionDraft(section_id="s1", title="S1", markdown="Draft 1", summary_for_next="Covered S1", interaction_anchors=[]).model_dump_json()),
        AIMessage(content=SectionDraft(section_id="s2", title="S2", markdown="Draft 2 with {{interaction:sim1}}", summary_for_next="Covered S2", interaction_anchors=["sim1"]).model_dump_json()),
        AIMessage(content=SectionDraft(section_id="s3", title="S3", markdown="Draft 3", summary_for_next="Done", interaction_anchors=[]).model_dump_json()),
        AIMessage(content=json.dumps({"questions": [{"id": "q1", "prompt": "Apply to new case", "rubric": "Check"}]})),
    ]
    model = FakeChatModel(replies=replies)
    node = make_author_node(model, artifact_root=tmp_path)
    out = await node({"book_id": "b1", "chapter_key": "01", "frozen_env": "<env/>", "chapter_script": script, "research_brief": ResearchBrief(chapter_key="01", findings=[], analogies=[], case_studies=[], misconceptions=[], evidence_gaps=[])}, {"configurable": {"thread_id": "b1:01"}})
    assert list(out["section_drafts"].keys()) == ["s1", "s2", "s3"]
    # Verify Section 2 received Section 1's summary_for_next.
    assert "Covered S1" in str(model.calls[1]["messages"][-1].content)
    # Targeted repair for s2 must only invoke model once (for s2), keeping s1 and s3 intact.
    repair_model = FakeChatModel(replies=[AIMessage(content=SectionDraft(section_id="s2", title="S2", markdown="Fixed Draft 2", summary_for_next="Covered S2", interaction_anchors=["sim1"]).model_dump_json())])
    repair_node = make_author_node(repair_model, artifact_root=tmp_path)
    repaired = await repair_node(
        {"book_id": "b1", "chapter_key": "01", "frozen_env": "<env/>", "chapter_script": script, "research_brief": ResearchBrief(chapter_key="01", findings=[], analogies=[], case_studies=[], misconceptions=[], evidence_gaps=[]), "section_drafts": out["section_drafts"], "pending_repair": {"section_ids": ["s2"], "feedback": "Explain queue order"}},
        {"configurable": {"thread_id": "b1:01"}},
    )
    assert len(repair_model.calls) == 1
    assert repaired["section_drafts"]["s1"].markdown == "Draft 1"
    assert repaired["section_drafts"]["s2"].markdown == "Fixed Draft 2"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_author.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring.stages.author'`

- [ ] **Step 3: Implement `chapterflow/authoring/stages/author.py`**

- Loop serially over `chapter_script.sections`: skip sections already persisted on disk in `ArtifactStore` (supports crash/cancel resume without re-running completed sections) unless listed in `pending_repair["section_ids"]`.
- For each section, pass ONLY `running_example` + `glossary`, accumulated `summary_for_next` chain from preceding sections, relevant `ResearchBrief` slice, and that section's `InteractiveSpec` placeholder anchor—never asking `LeadAuthor` to write frontend JS/HTML.
- After all sections complete (or when `pending_repair` targets assessment), run one final `LeadAuthor` call to generate end-of-chapter high-transfer practice questions + diagnostic explanations, saving `assessment_draft.json`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_author.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/stages/author.py tests/unit/authoring/test_stage_author.py
git commit -m "feat(authoring): implement Stage 3A serial LeadAuthor with targeted section repair"
```

---

### Task 6: Stage 3B — Playwright Render Worker & `InteractiveSpecialist` (Max 2 Self-Repair Rounds)

**Files:**
- Create: `chapterflow/authoring/render_worker.py`
- Create: `chapterflow/authoring/stages/interactive.py`
- Test: `tests/unit/authoring/test_stage_interactive.py`

**Interfaces:**
- Consumes: `build_stage_agent`, `run_stage_agent`, `ImageSearchTool`, `InspectImageTool`, `InspectImageMiddleware`, `ArtifactStore`
- Produces:
  - `RenderResult` dataclass (`light_png: Path`, `dark_png: Path`, `console_errors: list[str]`, `page_errors: list[str]`, `interaction_events: list[dict]`) and `PlaywrightRenderWorker` (`render_interactive(artifact: InteractiveArtifact, out_dir: Path) -> RenderResult`, `render_chapter(chapter_package: dict, out_dir: Path) -> RenderResult`) in `chapterflow/authoring/render_worker.py`
  - `make_interactive_node(chat_model: BaseChatModel, render_worker: PlaywrightRenderWorker, artifact_root: Path, image_search_tool: BaseTool | None = None, inspect_tool: InspectImageTool | None = None) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]` returning `{"interactive_artifacts": dict[str, InteractiveArtifact]}`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from pathlib import Path
from langchain_core.messages import AIMessage
from chapterflow.authoring.models import ChapterScript, InteractiveArtifact, InteractiveSpec, SectionSpec
from chapterflow.authoring.render_worker import RenderResult
from chapterflow.authoring.stages.interactive import make_interactive_node
from tests.fakes.chat_model import FakeChatModel

class _FakeRenderWorker:
    def __init__(self, outcomes: list[RenderResult]):
        self._outcomes = list(outcomes)
        self.calls = 0
    async def render_interactive(self, artifact, out_dir: Path) -> RenderResult:
        res = self._outcomes[min(self.calls, len(self._outcomes) - 1)]
        self.calls += 1
        return res

@pytest.mark.asyncio
async def test_interactive_node_self_repairs_simulator_up_to_two_rounds_and_builds_scenario_dsl(tmp_path):
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")
    script = ChapterScript(
        chapter_key="01", title="Loop", running_example="Scraper", glossary={},
        sections=[SectionSpec(section_id=f"s{i}", title=f"S{i}", entry_state="a", conflict="b", target_leap="c", hook="d") for i in (1, 2, 3)],
        interactions=[
            InteractiveSpec(component_id="sim1", section_id="s2", kind="simulator", placement="before_explain", title="Sim", prompt_goal="g", initial_state={}, controls=["step"], expected_insight="i", telemetry_fields=["step"]),
            InteractiveSpec(component_id="sc1", section_id="s3", kind="scenario", placement="after_explain", title="Scen", prompt_goal="g", initial_state={}, controls=["choose"], expected_insight="i", telemetry_fields=["choice"]),
        ],
        hidden_transfer_task={"scenario": "x", "criteria": ["y"]},
    )
    sim_bad = InteractiveArtifact(component_id="sim1", kind="simulator", html="<div>bad</div>", scenario_dsl=None, telemetry_schema={"fields": ["step"]}, verification_passed=False, issues=[])
    sim_ok = InteractiveArtifact(component_id="sim1", kind="simulator", html="<div>ok</div>", scenario_dsl=None, telemetry_schema={"fields": ["step"]}, verification_passed=True, issues=[])
    sc_ok = InteractiveArtifact(component_id="sc1", kind="scenario", html=None, scenario_dsl={"steps": [{"id": "step1", "prompt": "Choose", "options": [{"id": "a", "label": "Fix", "next_state": {}, "feedback": "Good"}]}]}, telemetry_schema={"fields": ["choice"]}, verification_passed=True, issues=[])
    model = FakeChatModel(replies=[
        AIMessage(content=sim_bad.model_dump_json()),
        AIMessage(content=sim_ok.model_dump_json()),
        AIMessage(content=sc_ok.model_dump_json()),
    ])
    worker = _FakeRenderWorker([
        RenderResult(light_png=img, dark_png=img, console_errors=["ReferenceError: x"], page_errors=[], interaction_events=[]),
        RenderResult(light_png=img, dark_png=img, console_errors=[], page_errors=[], interaction_events=[{"step": 1}]),
        RenderResult(light_png=img, dark_png=img, console_errors=[], page_errors=[], interaction_events=[{"choice": "a"}]),
    ])
    node = make_interactive_node(model, render_worker=worker, artifact_root=tmp_path)
    out = await node({"book_id": "b1", "chapter_key": "01", "frozen_env": "<env/>", "chapter_script": script}, {"configurable": {"thread_id": "b1:01"}})
    assert out["interactive_artifacts"]["sim1"].verification_passed is True
    assert out["interactive_artifacts"]["sc1"].scenario_dsl is not None
    assert worker.calls == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_interactive.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring.render_worker'`

- [ ] **Step 3: Implement `render_worker.py` and `interactive.py`**

- In `chapterflow/authoring/render_worker.py`, implement `PlaywrightRenderWorker` wrapping Chromium/Edge (`EVAL_BROWSER` pattern from `checks/book_eval/`) to load the built `ui/` harness over local loop without relaxing external `connect-src 'none'` iframe isolation, capturing `light.png`, `dark.png`, console/page errors, and dispatching synthetic clicks/inputs to verify `postMessage` / scenario telemetry emission.
- In `chapterflow/authoring/stages/interactive.py`, build `InteractiveSpecialist` via `build_stage_agent(..., use_inspect_image=True)` to emit `scenario` DSL JSON or `simulator` self-contained HTML/CSS/JS, run the `PlaywrightRenderWorker` self-check micro-loop up to **2 repair rounds** per component, mark `verification_passed=False` with recorded `issues` if still failing after 2 rounds, and persist to `ArtifactStore`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_interactive.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/render_worker.py chapterflow/authoring/stages/interactive.py tests/unit/authoring/test_stage_interactive.py
git commit -m "feat(authoring): implement Stage 3B Playwright render worker and interactive specialist"
```

---

### Task 7: Stage 4 — Editorial & Layout Specialist Node

**Files:**
- Create: `chapterflow/authoring/stages/editorial.py`
- Test: `tests/unit/authoring/test_stage_editorial.py`

**Interfaces:**
- Consumes: `build_stage_agent`, `run_stage_agent`, `ArtifactStore`, `AuthoringState` (`chapter_script`, `section_drafts`, `interactive_artifacts`, `assessment`)
- Produces: `make_editorial_node(chat_model: BaseChatModel, artifact_root: Path) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]` returning `{"candidate_chapter": dict[str, Any]}`

- [ ] **Step 1: Write the failing test**

```python
import json, pytest
from langchain_core.messages import AIMessage
from chapterflow.authoring.models import ChapterScript, InteractiveArtifact, SectionDraft, SectionSpec
from chapterflow.authoring.stages.editorial import make_editorial_node
from tests.fakes.chat_model import FakeChatModel

@pytest.mark.asyncio
async def test_editorial_node_merges_sections_interactions_and_adds_takeaway_hierarchy(tmp_path):
    script = ChapterScript(
        chapter_key="01", title="Event Loop", running_example="Scraper", glossary={},
        sections=[SectionSpec(section_id=f"s{i}", title=f"S{i}", entry_state="a", conflict="b", target_leap="c", hook="d") for i in (1, 2, 3)],
        interactions=[], hidden_transfer_task={"scenario": "x", "criteria": ["y"]},
    )
    drafts = {f"s{i}": SectionDraft(section_id=f"s{i}", title=f"S{i}", markdown=f"Body {i}", summary_for_next="n", interaction_anchors=["sim1"] if i == 2 else []) for i in (1, 2, 3)}
    artifacts = {"sim1": InteractiveArtifact(component_id="sim1", kind="simulator", html="<div>sim</div>", scenario_dsl=None, telemetry_schema={"fields": ["step"]}, verification_passed=True, issues=[])}
    editorial_payload = {
        "schema_version": "chapter-package-v2",
        "title": "Event Loop",
        "sections": [
            {"section_id": "s1", "lead_question": "Why freeze?", "mental_model": "One thread", "blocks": [{"type": "RichText", "content": "Body 1"}]},
            {"section_id": "s2", "lead_question": "How scheduled?", "mental_model": "Ready queue", "blocks": [{"type": "InteractiveSimulator", "component_id": "sim1"}]},
            {"section_id": "s3", "lead_question": "How to debug?", "mental_model": "Keep tasks short", "blocks": [{"type": "PitfallBox", "content": "Avoid sync IO"}]},
        ],
        "takeaway_checklist": ["Never block the loop"],
    }
    model = FakeChatModel(replies=[AIMessage(content=json.dumps(editorial_payload))])
    node = make_editorial_node(model, artifact_root=tmp_path)
    out = await node({"book_id": "b1", "chapter_key": "01", "frozen_env": "<env/>", "chapter_script": script, "section_drafts": drafts, "interactive_artifacts": artifacts, "assessment": {"questions": []}}, {"configurable": {"thread_id": "b1:01"}})
    assert out["candidate_chapter"]["takeaway_checklist"] == ["Never block the loop"]
    assert any(b["type"] == "InteractiveSimulator" for s in out["candidate_chapter"]["sections"] for b in s["blocks"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_editorial.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring.stages.editorial'`

- [ ] **Step 3: Implement `chapterflow/authoring/stages/editorial.py`**

- Build `EditorialLayout` via `build_stage_agent` to merge `section_drafts`, `interactive_artifacts`, and `assessment` into a unified `candidate_chapter` payload while injecting per-section `lead_question`, `mental_model`, `PitfallBox` / comparison tables, and chapter-level `takeaway_checklist` without altering technical facts or `running_example`.
- Deterministically verify every `InteractiveArtifact` referenced in `chapter_script` is linked in `candidate_chapter` (and attach verified `html` / `scenario_dsl` props), saving `candidate_chapter.json` to `ArtifactStore`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_editorial.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/stages/editorial.py tests/unit/authoring/test_stage_editorial.py
git commit -m "feat(authoring): implement Stage 4 editorial layout and takeaway hierarchy node"
```

---

### Task 8: Stage 5 — Dual-Critic Blind Gate, Targeted Routing & Tiered Cap Fallback

**Files:**
- Create: `chapterflow/authoring/stages/review.py`
- Test: `tests/unit/authoring/test_stage_review.py`

**Interfaces:**
- Consumes: `build_stage_agent`, `run_stage_agent`, `PlaywrightRenderWorker`, `InspectImageMiddleware`, `ArtifactStore`, `AuthoringState`
- Produces:
  - `make_review_node(reader_model: BaseChatModel, visual_model: BaseChatModel, render_worker: PlaywrightRenderWorker, artifact_root: Path) -> Callable[[AuthoringState, RunnableConfig], Awaitable[dict[str, Any]]]` returning `{"review_report": ReviewReport, "revision_round": int, "pending_repair": dict | None, "publication_decision": Literal["publish", "degrade_and_publish", "halt", "revise"]}`
  - `route_after_review(state: AuthoringState) -> Literal["research", "architect", "author", "interactive", "editorial", "publish", "halt"]`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from pathlib import Path
from langchain_core.messages import AIMessage
from chapterflow.authoring.models import BlueprintChapter, BookBlueprint, ChapterScript, InteractiveArtifact, ReviewFinding, SectionSpec
from chapterflow.authoring.render_worker import RenderResult
from chapterflow.authoring.stages.review import make_review_node, route_after_review
from tests.fakes.chat_model import FakeChatModel

class _StubRenderWorker:
    def __init__(self, png: Path):
        self._png = png
    async def render_chapter(self, chapter_package, out_dir: Path) -> RenderResult:
        return RenderResult(light_png=self._png, dark_png=self._png, console_errors=[], page_errors=[], interaction_events=[])

@pytest.mark.asyncio
async def test_review_gate_halts_at_cap_when_pedagogical_blocker_coexists_with_widget_blocker(tmp_path):
    png = tmp_path / "full.png"
    png.write_bytes(b"png")
    reader_reply = AIMessage(content='{"findings": [{"critic": "reader", "severity": "blocker", "target_stage": "author", "target_id": "s2", "message": "Skipped step before ready queue; failed hidden transfer task"}], "transfer_passed": false}')
    visual_reply = AIMessage(content='{"findings": [{"critic": "visual", "severity": "blocker", "target_stage": "interactive", "target_id": "sim1", "message": "Simulator canvas clipped on mobile"}]}')
    node = make_review_node(FakeChatModel(replies=[reader_reply]), FakeChatModel(replies=[visual_reply]), render_worker=_StubRenderWorker(png), artifact_root=tmp_path)
    state = {
        "book_id": "b1", "chapter_key": "01", "frozen_env": "<env/>", "revision_round": 2,
        "blueprint": BookBlueprint(book_id="b1", title="T", goal="G", learner_profile="Beginner", chapters=[BlueprintChapter(chapter_key="01", title="Loop", intent="I", status="pending")]),
        "chapter_script": ChapterScript(chapter_key="01", title="Loop", running_example="R", glossary={}, sections=[SectionSpec(section_id=f"s{i}", title=f"S{i}", entry_state="a", conflict="b", target_leap="c", hook="d") for i in (1, 2, 3)], interactions=[], hidden_transfer_task={"scenario": "x", "criteria": ["y"]}),
        "candidate_chapter": {"title": "Loop", "sections": []},
        "interactive_artifacts": {"sim1": InteractiveArtifact(component_id="sim1", kind="simulator", html="<div></div>", scenario_dsl=None, telemetry_schema={}, verification_passed=False, issues=["clipped"])},
    }
    out = await node(state, {"configurable": {"thread_id": "b1:01"}})
    # Review Focus #3: pedagogical blocker overrides widget degradation at max round (2) -> halt!
    assert out["publication_decision"] == "halt"
    assert route_after_review({**state, **out}) == "halt"

@pytest.mark.asyncio
async def test_review_gate_degrades_only_widget_failure_at_cap_and_routes_targeted_repair_under_cap(tmp_path):
    png = tmp_path / "full.png"
    png.write_bytes(b"png")
    reader_pass = AIMessage(content='{"findings": [], "transfer_passed": true}')
    visual_widget_fail = AIMessage(content='{"findings": [{"critic": "visual", "severity": "blocker", "target_stage": "interactive", "target_id": "sim1", "message": "Simulator broken"}]}')
    node = make_review_node(FakeChatModel(replies=[reader_pass, reader_pass]), FakeChatModel(replies=[visual_widget_fail, visual_widget_fail]), render_worker=_StubRenderWorker(png), artifact_root=tmp_path)
    base_state = {
        "book_id": "b1", "chapter_key": "01", "frozen_env": "<env/>",
        "blueprint": BookBlueprint(book_id="b1", title="T", goal="G", learner_profile="Beginner", chapters=[BlueprintChapter(chapter_key="01", title="Loop", intent="I", status="pending")]),
        "chapter_script": ChapterScript(chapter_key="01", title="Loop", running_example="R", glossary={}, sections=[SectionSpec(section_id=f"s{i}", title=f"S{i}", entry_state="a", conflict="b", target_leap="c", hook="d") for i in (1, 2, 3)], interactions=[], hidden_transfer_task={"scenario": "x", "criteria": ["y"]}),
        "candidate_chapter": {"title": "Loop", "sections": []},
        "interactive_artifacts": {"sim1": InteractiveArtifact(component_id="sim1", kind="simulator", html="<div></div>", scenario_dsl=None, telemetry_schema={}, verification_passed=False, issues=["broken"])},
    }
    under_cap = await node({**base_state, "revision_round": 0}, {"configurable": {"thread_id": "b1:01"}})
    assert under_cap["publication_decision"] == "revise"
    assert route_after_review({**base_state, **under_cap}) == "interactive"
    at_cap = await node({**base_state, "revision_round": 2}, {"configurable": {"thread_id": "b1:01"}})
    assert at_cap["publication_decision"] == "degrade_and_publish"
    assert route_after_review({**base_state, **at_cap}) == "publish"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_review.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring.stages.review'`

- [ ] **Step 3: Implement `chapterflow/authoring/stages/review.py`**

- Run `SimulatedReaderCritic` (`learner_profile` + `candidate_chapter` + `hidden_transfer_task`, with answers/hints stripped) and `VisualLayoutCritic` (on `PlaywrightRenderWorker.render_chapter` light/dark full-page screenshots via `InspectImageMiddleware`) in parallel using `asyncio.gather` in fresh `thread_id` contexts with NO research/authoring history.
- Implement deterministic `ReviewReport` aggregation and `route_after_review`:
  - Under `revision_round < 2` with blockers: pick highest-upstream root cause (`research` -> `architect` -> `author`/`interactive` -> `editorial`), call `ArtifactStore.invalidate_from(...)` for affected items only, increment `revision_round`, and return `"revise"`.
  - At `revision_round >= 2` with blockers: if any blocker targets `research`/`architect`/`author` (or `transfer_passed is False`), return `publication_decision="halt"` (**Review Focus #3**); if blockers are exclusively `interactive` widget faults, strip/replace failing widgets with static fallback text + warning notice and return `publication_decision="degrade_and_publish"`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/authoring/test_stage_review.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/stages/review.py tests/unit/authoring/test_stage_review.py
git commit -m "feat(authoring): implement Stage 5 dual-critic blind gate and tiered fallback routing"
```

---

### Task 9: Outer LangGraph `StateGraph` Workflow, Resume & Prompt Cache Regression

**Files:**
- Create: `chapterflow/authoring/workflow.py`
- Test: `tests/integration/test_authoring_workflow.py`

**Interfaces:**
- Consumes: `langgraph.graph.StateGraph`, `open_checkpointer`, `make_research_node`, `make_architect_node`, `make_author_node`, `make_interactive_node`, `make_editorial_node`, `make_review_node`, `route_after_review`, `LibraryStore`
- Produces: `AuthoringWorkflow(config, chat_model, checkpointer, store, render_worker)` with `async run_chapter(book_id: str, chapter_key: str, blueprint: BookBlueprint, *, on_progress: ProgressCallback | None = None, feedback_summary: str | None = None) -> AuthoringOutcome` and `async resume_chapter(book_id: str, chapter_key: str, *, on_progress: ProgressCallback | None = None) -> AuthoringOutcome`

- [ ] **Step 1: Write the failing test**

```python
import asyncio, pytest
from pathlib import Path
from chapterflow.authoring.workflow import AuthoringWorkflow
from chapterflow.session.checkpoint import open_checkpointer

@pytest.mark.asyncio
async def test_workflow_resumes_from_mid_section_cancellation_with_frozen_env_and_publishes(tmp_path: Path):
    # Script FakeChatModel to cancel during Stage 3A Section 2 on first run,
    # then resume with AsyncSqliteSaver checkpointer and verify:
    # 1) Stage 1, Stage 2, and Section 1 are NOT re-executed on resume (Review Focus #2);
    # 2) Frozen turn_started_at in Section 2's prompt matches the first run (Prompt Cache rule);
    # 3) Final status is "published" in LibraryStore and stage events fired in order.
    async with open_checkpointer(tmp_path / "cp.sqlite") as saver:
        ...
        assert resumed.status == "published"
        assert stage1_call_count == 1
        assert section1_call_count == 1
        assert first_run_frozen_ts == resumed_run_frozen_ts
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/integration/test_authoring_workflow.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.authoring.workflow'`

- [ ] **Step 3: Implement `chapterflow/authoring/workflow.py`**

- Wire the LangGraph `StateGraph(AuthoringState)`: `START -> research -> architect -> [author || interactive] -> editorial -> review -> conditional(route_after_review)` + `publish` (deterministic validation + `LibraryStore.save_book`) and `halt` (persists diagnostic report without publishing).
- Freeze `frozen_env` once inside `run_chapter` before invoking the graph so `resume_chapter` (with `None` input on the same `thread_id=f"authoring:{book_id}:{chapter_key}"`) replays checkpointed state and skips completed stages/sections.
- Propagate `asyncio.CancelledError` cleanly after checkpoint flush so cancellations mid-section resume cleanly from the uncompleted section.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/integration/test_authoring_workflow.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/workflow.py tests/integration/test_authoring_workflow.py
git commit -m "feat(authoring): assemble LangGraph chapter workflow with checkpoint resume"
```

---

### Task 10: Stage 0 Course Lead, Lock/Blueprint Gates, Service Integration & UI Dual-Mode Interactions

**Files:**
- Create: `chapterflow/authoring/course_lead.py`
- Modify: `chapterflow/livingbook/service.py`
- Modify: `chapterflow/api/app.py`
- Modify: `chapterflow/api/book_routes.py`
- Modify: `chapterflow/livingbook/chapter_contract.py` & `contracts/chapter-package.schema.json`
- Create: `ui/src/chapter/ScenarioSandbox.tsx`
- Modify: `ui/src/chapter/InteractiveDemo.tsx`, `ui/src/chapter/registry.tsx`, `ui/src/chapter/LearningRuntime.tsx`
- Test: `tests/integration/test_course_lead_and_lock.py`
- Test: `ui/src/chapter/ScenarioAndBridge.test.tsx`

**Interfaces:**
- Consumes: `build_stage_agent`, `AskUserMiddleware`, `AuthoringWorkflow`, `BookWorkspace`, `LibraryStore`, `build_learning_feedback`
- Produces:
  - `CourseLeadAgent` (`create_agent` + `AskUserMiddleware` + `UpdateBlueprintTool`) enforcing structural blueprint re-confirmation whenever unwritten chapters are added/removed/reordered
  - Updated `BookService` enforcing single-book `authoring_locked` state during active Workflow runs and explicit user-triggered `append_one`
  - `ScenarioSandbox` React component and `parseSimulatorBridgeMessage(event: MessageEvent, expectedId: string, allowedFields: set[str]) -> dict | None` in `ui/src/chapter/`

- [ ] **Step 1: Write the failing backend and frontend tests**

```python
# tests/integration/test_course_lead_and_lock.py
@pytest.mark.asyncio
async def test_blueprint_structural_edit_triggers_ask_user_while_focus_tweak_updates_silently(tmp_path):
    # Review Focus #4: reordering unwritten chapters pauses via AskUserMiddleware;
    # tweaking chapter 02's focus updates BookBlueprint without interrupting.
    ...

@pytest.mark.asyncio
async def test_book_service_locks_concurrent_chat_and_goal_edits_during_workflow_run(tmp_path):
    # Attempting chat or PATCH /goal while AuthoringWorkflow is running raises LibraryError("session_busy").
    ...
```

```tsx
// ui/src/chapter/ScenarioAndBridge.test.tsx
// Review Focus #5: malformed/oversized/unknown-id postMessage is dropped without emitting LearningEvent.
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.\.conda\python.exe -m pytest tests/integration/test_course_lead_and_lock.py -v; npm --prefix ui run test:run -- ScenarioAndBridge`
Expected: FAIL (`CourseLeadAgent` and `ScenarioSandbox` not defined)

- [ ] **Step 3: Implement Stage 0 `CourseLeadAgent`, wire `BookService`/API, and implement UI `ScenarioSandbox` + `Simulator` `postMessage` bridge**

- In `chapterflow/authoring/course_lead.py`, assemble `CourseLeadAgent` with `create_agent` + `AskUserMiddleware` + blueprint management tools; inspect diffs on unwritten `chapters` and raise `ask_user` confirmation whenever chapters are added, deleted, or reordered, while applying focus/difficulty tweaks silently.
- Update `chapterflow/livingbook/service.py`, `chapterflow/api/app.py`, and `chapterflow/api/book_routes.py` for clean cutover: remove legacy `make_livingbook_agent` loop dependency, enforce single-book lock while `AuthoringWorkflow` runs, and only trigger `AuthoringWorkflow.run_chapter` on explicit user confirmation / "生成下一章".
- Extend `chapter-package` schema & `ui/src/chapter/` to register `ScenarioSandbox` (declarative multi-step DSL emitting step/completion `LearningEvent`s) and add `parseSimulatorBridgeMessage` inside `InteractiveDemo.tsx` enforcing origin (`null`/sandbox), payload byte cap (`<= 8192`), `interaction_id` match, and whitelisted `telemetry_fields` before forwarding to `LearningRuntime`.

- [ ] **Step 4: Run backend, frontend, typecheck, and lint verification**

Run:
`.\.conda\python.exe -m pytest -q --ignore=tests/integration/persistence`
`.\.conda\python.exe -m ruff check chapterflow tests`
`.\.conda\python.exe -m pyright`
`npm --prefix ui run test:run`
`npm --prefix ui run build`
Expected: All unit/integration tests pass, ruff & pyright report 0 errors, UI tests & Vite build succeed.

- [ ] **Step 5: Commit**

```bash
git add chapterflow/authoring/course_lead.py chapterflow/livingbook/ chapterflow/api/ contracts/ ui/src/chapter/ tests/integration/test_course_lead_and_lock.py ui/src/chapter/ScenarioAndBridge.test.tsx
git commit -m "feat(authoring): integrate CourseLeadAgent, book locks, and dual-mode UI interactions"
```

---

## Plan Self-Review Summary

1. **Spec coverage:** Every stage (0–5), dual-mode interaction (`simulator` + `scenario`), 4-track research, serial `LeadAuthor`, `PlaywrightRenderWorker`, dual-critic blind review (without fact-checker critic), max-2 repair routing, tiered cap fallback, single-book lock, explicit next-chapter trigger, and Prompt Caching rules map 1:1 to Tasks 1–10.
2. **Code style & reuse alignment:** Every agent uses `langchain.agents.create_agent` + existing `chapterflow/agent/middleware/` via `build_stage_agent`; outer orchestration uses `LangGraph StateGraph` + `AsyncSqliteSaver`; tests reuse `FakeChatModel`.
3. **Review Focus coverage:** All 5 high-risk scenarios are explicitly pinned to tests in Tasks 3, 8, 9, and 10.

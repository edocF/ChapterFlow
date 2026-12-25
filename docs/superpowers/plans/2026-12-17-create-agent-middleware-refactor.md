# Agent Architecture Refactor (`create_agent` + `AgentMiddleware` + CLI Removal) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the CLI entirely and refactor ChapterFlow's Agent core and sub-agent execution onto LangChain 1.5's `create_agent`, standard `BaseChatModel` (`BaseChatOpenAI`), and an onion-layered `AgentMiddleware` stack while preserving Prompt Caching invariants, HTTP API behavior, and Livingbook delivery guarantees.

**Architecture:** Replace `LLMProvider`/`OpenAICompatProvider` with a single `make_chat_model(...) -> BaseChatOpenAI` factory, extract custom cross-cutting harness behaviors into composable `AgentMiddleware` classes alongside LangChain built-ins (`ModelCallLimitMiddleware`, `TodoListMiddleware`, `ToolErrorMiddleware`), and slim `AgentLoop` into a thin Facade compiling one reusable `create_agent` graph. Simultaneously delete `chapterflow/cli/`, `chapterflow/__main__.py`, CLI dependencies (`typer`, `rich`), and CLI-only tests/checks so FastAPI is the single application entry point.

**Tech Stack:** Python 3.12 (`.conda\python.exe`), `langchain>=1.5.2`, `langchain-core>=1.8.5`, `langchain-openai`, `langgraph>=1.2.0`, FastAPI, Pydantic v2, React 18 / TypeScript / Vitest.

**Spec:** [2026-12-17-create-agent-middleware-refactor-design.md](../specs/2026-12-17-create-agent-middleware-refactor-design.md)

## Global Constraints

- **Prompt Caching (`AGENTS.md`)**: Adjacent requests must preserve identical static prefixes (`system` → environment → history → tools). Freeze `turn_environment` on entry, never inject live clocks/counters/progress into the prefix, keep tool order and schema stable, use stateful batch tool folding (`folded_results`), and update `tests/integration/test_prompt_cache.py` plus report first diff location, reason, and expected cache impact at completion.
- **DeepSeek Compatibility**: Always construct `BaseChatOpenAI` (never `ChatOpenAI`, which renames `max_tokens` to `max_completion_tokens`). Bind `extra_body={"thinking": {"type": "disabled"}}` only for `api.deepseek.com` vision turns.
- **Forbidden Built-in Substitution**: Do NOT use LangChain's `ContextEditingMiddleware` / `ClearToolUsesEdit` (stateless per-turn shift destroys Prompt Caching); keep stateful `ToolFoldingMiddleware` wrapping `chapterflow/agent/folding.py`.
- **`ToolErrorMiddleware` Contract**: Always pass `aon_error=...` / `on_error=...` (omitting both raises `ValueError`).
- **Environment**: Windows PowerShell 5.1 (use `;` instead of `&&` and invoke Python via `.\.conda\python.exe`). Keep `AgentRuntime` (`chapterflow/runtime/runner.py`) for FastAPI background turns, SSE replay, and cancellation.

## Review Focus

1. **Malformed `invalid_tool_calls` when `tool_calls` is empty**: `create_agent` ends the graph on empty `tool_calls`; `InvalidToolCallMiddleware.aafter_model` must normalize `invalid_tool_calls`, append error `ToolMessage` receipts, and return `jump_to="model"` so the model self-repairs (Pinned in Tasks 4 & 6).
2. **`ask_user` interrupt & resume node boundaries in `UserInput`**: Under `create_agent`, `ask_user` executes inside `"tools"` and the next node after tools is `ModelCallLimitMiddleware.before_model`. Concurrent tool batches containing `ask_user` or uncollected sub-agents must be rejected in `AskUserMiddleware.aafter_model` before sibling tools execute (Pinned in Tasks 5 & 6).
3. **Terminal node on cancellation & sandbox reset**: Calling `graph.aupdate_state(..., as_node="model")` leaves `snapshot.next` non-empty; `_close_cancelled_turn`, `reset_sandbox`, and `UserInput.cancel` must update state with `as_node=agent._terminal_node` so `snapshot.next == ()` (Pinned in Task 6).
4. **DeepSeek vision fallback**: On `api.deepseek.com`, `InspectImageMiddleware.awrap_model_call` must bind `extra_body={"thinking": {"type": "disabled"}}`; if the multimodal model invocation fails, it must mark image receipts as failed via `InspectImageTool.mark_delivery_failed` and retry once with text-only fallback (Pinned in Task 4).
5. **Historical `todo_write` replay vs `write_todos`**: `BookService.execution()` and UI `ExecutionProgress.tsx` must read `state["todos"]` / `write_todos` while still recognizing legacy `todo_write` and `update_todos` events/checkpoints (Pinned in Tasks 3 & 7).

---

## File Structure Overview

- **Deleted (CLI & Legacy Core)**:
  - `chapterflow/cli/` (`__init__.py`, `commands.py`, `context_preview.py`, `context_preview.html`, `runtime_console.py`), `chapterflow/__main__.py`
  - `tests/unit/test_book_cli.py`, `checks/check_context_preview.py`, `checks/check_fastapi_live.py`, `checks/check_lesson7.py`
  - `chapterflow/providers/base.py`, `chapterflow/providers/openai_compat_provider.py`
  - `chapterflow/agent/graph.py`
- **Created**:
  - `chapterflow/providers/chat_model.py` — `make_chat_model(...) -> BaseChatOpenAI` + endpoint/model-name resolution
  - `chapterflow/agent/messages.py` — `normalize_invalid_tool_calls`, `invalid_tool_receipts`, `repair_invalid_tool_history`, `cancel_tool_call`
  - `chapterflow/agent/state.py` — `ChapterFlowAgentState(AgentState)`, `RunContext`
  - `chapterflow/agent/middleware/__init__.py` — exports public middleware classes
  - `chapterflow/agent/middleware/model_context.py` — `ContextPromptMiddleware`, `ToolFoldingMiddleware`, `WebResultMiddleware`, `InspectImageMiddleware`, `InvalidToolCallMiddleware`
  - `chapterflow/agent/middleware/lifecycle.py` — `ProgressMiddleware`, `SandboxMiddleware`, `AskUserMiddleware`, `SubagentMiddleware`, `BookCompletionMiddleware`
  - `tests/fakes/chat_model.py` — `FakeChatModel(BaseChatModel)` test helper with call recording
  - Unit tests: `tests/unit/test_chat_model_factory.py`, `tests/unit/test_agent_messages_and_todos.py`, `tests/unit/test_model_middlewares.py`, `tests/unit/test_lifecycle_middlewares.py`
- **Modified**:
  - `pyproject.toml`, `chapterflow/providers/__init__.py`, `chapterflow/agent/factory.py`
  - `chapterflow/agent/tools/web.py`, `chapterflow/agent/tools/image_search.py`, `chapterflow/agent/tools/todos.py`, `chapterflow/agent/tools/subagent.py`
  - `chapterflow/agent/subagent.py`, `chapterflow/agent/loop.py`, `chapterflow/agent/user_input.py`
  - `chapterflow/livingbook/agent.py`, `chapterflow/livingbook/service.py`, `chapterflow/api/app.py`
  - `ui/src/components/reading/ExecutionProgress.tsx`, `ui/src/components/reading/ExecutionProgress.test.tsx`
  - `tests/architecture/test_package_structure.py`, `tests/unit/test_agent_identity.py`, `tests/unit/test_tool_progress.py`, `tests/unit/livingbook/test_mounts.py`
  - Integration tests & `checks/` scripts referencing `make_provider`, `LLMProvider`, `todo_write`, or hardcoded graph node names

---

### Task 1: Remove CLI Package, Entry Points & Dependencies

**Files:**
- Delete: `chapterflow/cli/__init__.py`, `chapterflow/cli/commands.py`, `chapterflow/cli/context_preview.py`, `chapterflow/cli/context_preview.html`, `chapterflow/cli/runtime_console.py`, `chapterflow/__main__.py`, `tests/unit/test_book_cli.py`, `checks/check_context_preview.py`, `checks/check_fastapi_live.py`, `checks/check_lesson7.py`
- Modify: `pyproject.toml`, `tests/unit/test_agent_identity.py`, `tests/architecture/test_package_structure.py`

**Interfaces:**
- Consumes: `ContextBuilder.build_system_prompt()`, `ContextBuilder.prompt_metadata()`, `ContextBuilder.build_system_prompt_sections()`
- Produces: Pure HTTP/FastAPI repository free of `chapterflow.cli`, `typer`, and `rich`

- [ ] **Step 1: Update architecture guard test (`tests/architecture/test_package_structure.py`) to forbid `chapterflow.cli`**

Add `"chapterflow.cli"` to `LEGACY_MODULES` in `tests/architecture/test_package_structure.py` and rewrite `tests/unit/test_agent_identity.py` so it asserts identity isolation directly against `agent.context.build_system_prompt()` and `agent.context.prompt_metadata()` without importing `chapterflow.cli.context_preview`.

```python
# In tests/architecture/test_package_structure.py
LEGACY_MODULES = {
    "chapterflow.cli",
    "chapterflow.contracts",
    "chapterflow.learning_model",
    "chapterflow.persistence",
    "chapterflow.tools",
    "chapterflow.gateway",
}
```

```python
# In tests/unit/test_agent_identity.py (replace build_snapshot assertions)
actual = providers[index].chat.call_args.kwargs["messages"][0].content
assert agent.context.build_system_prompt() == actual
assert "/skills" in actual and "/memory" in actual
...
assert "reviewer-identity" not in agents[0].context.prompt_metadata()["prompt_versions"]
assert "livingbook-identity" not in agents[1].context.prompt_metadata()["prompt_versions"]
```

- [ ] **Step 2: Run the updated architecture test to verify it fails while `chapterflow/cli` still exists**

Run: `.\.conda\python.exe -m pytest tests/architecture/test_package_structure.py -v`
Expected: FAIL with `Legacy packages still exist: ['chapterflow.cli']`

- [ ] **Step 3: Delete CLI files, CLI-only tests/checks, and clean `pyproject.toml`**

Remove `chapterflow/cli/`, `chapterflow/__main__.py`, `tests/unit/test_book_cli.py`, `checks/check_context_preview.py`, `checks/check_fastapi_live.py`, and `checks/check_lesson7.py`. In `pyproject.toml`, remove `"typer>=0.9.0"`, `"rich>=13.0.0"`, the `[project.scripts]` table (`chapterflow = "chapterflow.cli.commands:app"`), and `"cli/*.html"` from `[tool.setuptools.package-data]`.

- [ ] **Step 4: Run tests and lint to verify Task 1 passes**

Run: `.\.conda\python.exe -m pytest tests/architecture tests/unit/test_agent_identity.py -v; if ($LASTEXITCODE -eq 0) { .\.conda\python.exe -m ruff check chapterflow tests }`
Expected: PASS and `All checks passed!`

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "chore: remove CLI package, entry points, and typer/rich dependencies"
```

---

### Task 2: Standard `BaseChatModel` Factory, `FakeChatModel` & Tool Migration

**Files:**
- Create: `chapterflow/providers/chat_model.py`, `tests/fakes/chat_model.py`, `tests/unit/test_chat_model_factory.py`
- Modify: `chapterflow/providers/__init__.py`, `chapterflow/agent/factory.py`, `chapterflow/agent/tools/web.py`, `chapterflow/agent/tools/image_search.py`
- Delete: `chapterflow/providers/base.py`, `chapterflow/providers/openai_compat_provider.py`

**Interfaces:**
- Produces:
  - `is_openrouter_endpoint(api_key: str | None, api_base: str | None) -> bool`
  - `is_deepseek_endpoint(api_base: str | None) -> bool`
  - `resolve_model_name(model: str, *, openrouter: bool) -> str`
  - `make_chat_model(config: Config, *, model: str | None = None, max_tokens: int | None = None, temperature: float | None = None, max_retries: int | None = None) -> BaseChatOpenAI`
  - `FakeChatModel(BaseChatModel)` with `calls: list[dict[str, Any]]` (records `messages`, `tools`, `bound_kwargs`, `config`), `bind_tools`, and `bind`

- [ ] **Step 1: Write the failing factory & fake-model test (`tests/unit/test_chat_model_factory.py`)**

```python
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openai.chat_models.base import BaseChatOpenAI
from chapterflow.config.schema import Config
from chapterflow.errors import UserFacingValueError
from chapterflow.providers.chat_model import make_chat_model, resolve_model_name
from tests.fakes.chat_model import FakeChatModel


def test_resolve_model_name_handles_deepseek_and_openrouter():
    assert resolve_model_name("deepseek/deepseek-flash", openrouter=False) == "deepseek-flash"
    assert resolve_model_name("deepseek/deepseek-flash", openrouter=True) == "deepseek/deepseek-flash"
    assert resolve_model_name("openrouter/anthropic/claude-sonnet-4.5", openrouter=True) == "anthropic/claude-sonnet-4.5"


def test_make_chat_model_returns_base_chat_openai_with_max_tokens(tmp_path):
    cfg = Config(
        storage={"root": str(tmp_path)},
        providers={"deepseek": {"api_key": "ds-test", "api_base": "https://api.deepseek.com"}},
        agents={"defaults": {"model": "deepseek/deepseek-flash", "max_tokens": 2048, "temperature": 0.3}},
        _env_file=None,
    )
    model = make_chat_model(cfg, max_retries=0)
    assert isinstance(model, BaseChatOpenAI)
    assert model.model_name == "deepseek-flash"
    assert model.max_tokens == 2048
    assert model.max_retries == 0


def test_make_chat_model_requires_api_key(tmp_path):
    cfg = Config(storage={"root": str(tmp_path)}, _env_file=None)
    with pytest.raises(UserFacingValueError, match="API key"):
        make_chat_model(cfg)


@pytest.mark.asyncio
async def test_fake_chat_model_records_bound_tools_and_kwargs():
    fake = FakeChatModel(replies=[AIMessage(content="ok")])
    bound = fake.bind_tools([], tool_choice="auto").bind(extra_body={"thinking": {"type": "disabled"}})
    reply = await bound.ainvoke([HumanMessage(content="hi")], config={"metadata": {"tag": "v1"}})
    assert reply.content == "ok"
    assert fake.calls[0]["bound_kwargs"]["extra_body"] == {"thinking": {"type": "disabled"}}
    assert fake.calls[0]["config"]["metadata"]["tag"] == "v1"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/test_chat_model_factory.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.providers.chat_model'`

- [ ] **Step 3: Implement `chapterflow/providers/chat_model.py`, `tests/fakes/chat_model.py`, migrate `WebFetchTool` / `ImageSearchTool` / `factory.py`, and remove `base.py` / `openai_compat_provider.py`**

- In `chapterflow/providers/chat_model.py`: implement `is_openrouter_endpoint`, `is_deepseek_endpoint`, `resolve_model_name`, and `make_chat_model(...) -> BaseChatOpenAI` (passing `model=resolve_model_name(...)`, `api_key=SecretStr(api_key)`, `base_url=api_base`, `max_tokens`, `temperature`, `max_retries` directly to `BaseChatOpenAI`).
- In `tests/fakes/chat_model.py`: implement `FakeChatModel(BaseChatModel)` returning a lightweight `_BoundFakeChatModel` runnable on `bind_tools` / `bind` so every invocation appends `{"messages", "tools", "bound_kwargs", "config"}` into `self.calls` and supports callable replies (including `async def` callbacks taking a call dict) as well as static `AIMessage` or exception instances.
- In `chapterflow/providers/__init__.py`: export `make_chat_model`, `is_deepseek_endpoint`, `resolve_model_name`. Delete `chapterflow/providers/base.py` and `chapterflow/providers/openai_compat_provider.py`.
- In `chapterflow/agent/tools/web.py`: replace `provider: Any` + `model: str | None` on `WebFetchTool` with `chat_model: BaseChatModel | None = Field(default=None, exclude=True, repr=False)`. Update `markdown_layout(text, chat_model, config, timeout)` (or method helper) to bind `max_tokens=min(..., 4096)` / `temperature=0` via `chat_model.bind(...)` and call `await runnable.ainvoke(..., config=...)`, degrading cleanly on error.
- In `chapterflow/agent/tools/image_search.py`: replace `_provider` + `_model` on `ImageSearchTool` with `_chat_model: BaseChatModel | None`, bind `response_format={"type": "json_object"}`, `temperature=0`, `max_tokens=512` (when `self._chat_model is not None`), and call `await runnable.ainvoke(..., config=...)`.
- In `chapterflow/agent/factory.py`: replace `make_provider` with `make_chat_model` (re-exporting from `chapterflow.providers.chat_model`) and update `make_agent(config, chat_model, checkpointer, *, identity_prompt=None, sandbox=None, completion=None, user_input=False)` signature to pass `chat_model` (keeping `AgentLoop` call compatible when Task 6 updates `AgentLoop.__init__`; until Task 6, pass `chat_model` cleanly or update `AgentLoop` in Task 6 alongside `factory.py`—verify `test_chat_model_factory.py` imports cleanly here).

- [ ] **Step 4: Run Task 2 unit test + affected tool unit tests**

Run: `.\.conda\python.exe -m pytest tests/unit/test_chat_model_factory.py tests/unit/test_web_fetch_pagination.py tests/unit/test_web_search.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "refactor: replace LLMProvider with BaseChatOpenAI factory and FakeChatModel"
```

---

### Task 3: Shared Message Helpers, `ChapterFlowAgentState`, `RunContext` & Todo/Subagent Tool Updates

**Files:**
- Create: `chapterflow/agent/messages.py`, `chapterflow/agent/state.py`, `tests/unit/test_agent_messages_and_todos.py`
- Modify: `chapterflow/agent/tools/todos.py`, `chapterflow/agent/tools/subagent.py`

**Interfaces:**
- Produces:
  - `chapterflow/agent/messages.py`: `normalize_invalid_tool_calls`, `invalid_tool_receipts`, `repair_invalid_tool_history`, `cancel_tool_call` (exact signatures from existing `graph.py`)
  - `chapterflow/agent/state.py`: `ChapterFlowAgentState(AgentState)` with `sandbox`, `folded_results`, `required_output`, `completion_base_revision`, `completion_status`, `completion_result`; and `@dataclass(frozen=True) class RunContext` with `on_progress: ProgressCallback | None = None`, `subagents: Any = None`, `session_key: str = ""`, `user_input_enabled: bool = False`, `tools_for_vision: list[Any] | None = None`
  - `chapterflow/agent/tools/todos.py`: `_written`, `latest_plan`, `due_reminder`, `render_reminder` accepting built-in `write_todos` (`AIMessage` / `ToolMessage` / `"todos"` state) as well as legacy `todo_write` / `update_todos`; remove `TodoWriteTool` and `execute_todo`
  - `chapterflow/agent/tools/subagent.py`: `SpawnSubagentTool` & `WaitSubagentTool` obtain the active `SubagentGroup` from `config["configurable"]["subagents"]` (no bound per-run `group` attribute required on tool instances)

- [ ] **Step 1: Write the failing unit test (`tests/unit/test_agent_messages_and_todos.py`)**

Test:
1. `due_reminder` counts steps since the last `write_todos` `ToolMessage` (and legacy `todo_write` `ToolMessage`) and renders a reminder referencing `write_todos` when open items remain after `interval_steps`.
2. `latest_plan` reads `write_todos` `AIMessage` args (`AIMessage(tool_calls=[{"name": "write_todos", "args": {"todos": ...}}])` or `ToolMessage(name="write_todos", content=...)`) as well as legacy `todo_write` artifacts.
3. `repair_invalid_tool_history` pairs unexecuted `invalid_tool_calls` in history cleanly.
4. `SpawnSubagentTool` and `WaitSubagentTool` delegate through `config["configurable"]["subagents"]` without needing a tool instance per turn.

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/test_agent_messages_and_todos.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.agent.messages'`

- [ ] **Step 3: Implement `messages.py`, `state.py`, and update `todos.py` & `subagent.py` tools**

- Extract `normalize_invalid_tool_calls`, `invalid_tool_receipts`, `repair_invalid_tool_history`, `cancel_tool_call` verbatim from `chapterflow/agent/graph.py` into `chapterflow/agent/messages.py`.
- Create `chapterflow/agent/state.py` defining `ChapterFlowAgentState(AgentState)` and `RunContext`.
- In `chapterflow/agent/tools/todos.py`: delete `TodoWriteTool`, `Todo`, `Plan`, and `execute_todo`. Update `_PREFIX` from ``Invoke `todo_write` `` to ``Invoke `write_todos` ``, update `_written` / `latest_plan` / `due_reminder` so they extract todos from built-in `write_todos` (`AIMessage` `tool_calls` where `name == "write_todos"`, or `ToolMessage(name="write_todos")` parsing `Updated todo list to [...]` or JSON payload) in addition to legacy `todo_write` artifacts and `update_todos` messages. Add `extract_todos_from_tool_call(call_args)` helper for `ProgressMiddleware` and `BookService`.
- In `chapterflow/agent/tools/subagent.py`: remove `group: Any = Field(...)`; in `_arun(..., config: RunnableConfig)`, read `group = config.get("configurable", {}).get("subagents")`, raising `RuntimeError("Subagent group unavailable for this turn")` if missing.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/test_agent_messages_and_todos.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "refactor: extract message helpers, ChapterFlowAgentState, RunContext, and stateless subagent tools"
```

---

### Task 4: Model-Path Middlewares (`chapterflow/agent/middleware/model_context.py`)

**Files:**
- Create: `chapterflow/agent/middleware/__init__.py`, `chapterflow/agent/middleware/model_context.py`, `tests/unit/test_model_middlewares.py`

**Interfaces:**
- Consumes: `ContextBuilder`, `fold_history`, `prepare_web_results`, `web_model_message`, `InspectImageTool`, `due_reminder`, `normalize_invalid_tool_calls`, `invalid_tool_receipts`, `ChapterFlowAgentState`, `RunContext`
- Produces:
  - `ContextPromptMiddleware(context: ContextBuilder, *, todo_reminder: TodoReminderConfig | None = None)` — `awrap_model_call`: prepends `SystemMessage` (preserving any `request.system_message` appendix from `TodoListMiddleware` via static join), freezes/reuses `turn_environment` from `HumanMessage.additional_kwargs`, injects `required_output` instruction block, injects `due_reminder` if due (without mutating persisted history unless appended), and attaches `prompt_metadata()` + `chapterflow_vision_turn` metadata.
  - `ToolFoldingMiddleware(policy: ToolFoldingConfig, *, enabled: bool = True)` — `awrap_model_call`: runs `fold_history(messages, state.get("folded_results", []), policy)` so the model sees folded batches without mutating historical `ToolMessage`s; tracks newly pinned batch IDs so `aafter_model` persists `folded_results` into `ChapterFlowAgentState`.
  - `WebResultMiddleware(sandbox: SandboxManager)` — `awrap_model_call`: projects `web_model_message` onto messages before model call; `awrap_tool_call`: runs tool, and if tool is in `WEB_RESULT_TOOLS` and oversized, runs `prepare_web_results` and returns `Command(update={"sandbox": binding, "messages": [receipt]})` when `binding` changed (or plain `receipt`).
  - `InspectImageMiddleware(inspect_tool: InspectImageTool | None)` — `awrap_model_call`: calls `inspect_tool.model_messages(messages)`, injects multimodal receipts into `state` / request, binds `extra_body={"thinking": {"type": "disabled"}}` when `is_deepseek_endpoint(api_base)` and `has_images`, catches model exceptions when `has_images` and retries once calling `InspectImageTool.mark_delivery_failed(receipts)` + text-only fallback; persists updated receipts cleanly.
  - `InvalidToolCallMiddleware()` — `aafter_model` (`@hook_config(can_jump_to=["model"])`): if last `AIMessage` has `invalid_tool_calls`, normalizes them; if `not last.tool_calls` (only invalid calls exist), emits error `ToolMessage` receipts, notifies `on_progress("tool_finished", ..., success=False)`, and returns `{"messages": [...], "jump_to": "model"}`. (Also handles `invalid_tool_calls` alongside valid `tool_calls` via `awrap_tool_call` or appends invalid receipts before tools run).

- [ ] **Step 1: Write the failing unit test (`tests/unit/test_model_middlewares.py`)**

Test:
1. `ContextPromptMiddleware`: builds identical static prefix across adjacent calls in the same turn, preserves `TodoListMiddleware` system addendum, merges `prompt_versions` metadata.
2. `ToolFoldingMiddleware`: runs `fold_history`, hides folded tool outputs in model request without touching `state["messages"]`, and records new IDs into `state["folded_results"]` in `aafter_model`.
3. `WebResultMiddleware`: saves oversized `web_search` / `web_fetch` output to research files via `prepare_web_results` and sends compact preview to subsequent `awrap_model_call` while keeping full `ToolMessage` in checkpoint state.
4. `InspectImageMiddleware`: detects `api.deepseek.com` on `request.model` (`openai_api_base`), binds `extra_body={"thinking": {"type": "disabled"}}` on vision turns, and on multimodal error invokes `mark_delivery_failed` and retries once with text fallback (Review Focus #4).
5. `InvalidToolCallMiddleware`: intercepts `AIMessage(content="", invalid_tool_calls=[...])` (empty `tool_calls`), creates error `ToolMessage` receipts, and loops back to `"model"` so the next model call succeeds without terminating early (Review Focus #1).

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/test_model_middlewares.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.agent.middleware'`

- [ ] **Step 3: Implement `chapterflow/agent/middleware/__init__.py` and `chapterflow/agent/middleware/model_context.py`**

Implement all 5 classes with typed `ChapterFlowAgentState` / `RunContext` hooks matching the exact contracts tested in Step 1. Keep functions single-purpose and avoid mutating `request.state` or shared lists in place.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/test_model_middlewares.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "feat: add model-path AgentMiddleware modules for prompt, folding, web, vision, and invalid calls"
```

---

### Task 5: Lifecycle & Tool Middlewares (`chapterflow/agent/middleware/lifecycle.py`)

**Files:**
- Create: `chapterflow/agent/middleware/lifecycle.py`, `tests/unit/test_lifecycle_middlewares.py`

**Interfaces:**
- Consumes: `SubagentRunner`, `SubagentGroup`, `SandboxManager`, `BookCompletion`, `AskUserTool`, `AnswerInput`, `UserInput`, `canonical`, `answer_hash`, `extract_todos_from_tool_call`, `SANDBOX_TOOLS`
- Produces:
  - `ProgressMiddleware()` — `awrap_model_call` (`on_progress("model_started")`); `aafter_model` (if `AIMessage` has `tool_calls` and non-empty string `content`, emits `on_progress("message", text=...)`); `awrap_tool_call` (emits `tool_started` with path/summary `detail`, executes `handler(request)`, emits `todo/write` if `tool_name == "write_todos"` succeeded, and emits `tool_finished`).
  - `SandboxMiddleware(sandbox: SandboxManager)` — `awrap_tool_call`: if `tool_name in SANDBOX_TOOLS` and not `sandbox.is_prepared(state.get("sandbox"))`, requires `thread_id`, emits `sandbox_preparing`, prepares `binding = await sandbox.prepare(key, ...)`, injects `binding` & `on_progress` into `request.runtime.config["configurable"]`, runs `handler(request)`, and updates `state["sandbox"]` via `Command(update={"sandbox": binding, "messages": ...})` (when `handler` returns `ToolMessage`, convert/wrap update cleanly). Always ensure `on_progress` and `sandbox` are present in `configurable` for downstream tool handlers.
  - `AskUserMiddleware(user_input: UserInput | None)` — `awrap_model_call`: filters `ask_user` from `request.tools` unless `user_input` is enabled for `thread_id`; `aafter_model` (`@hook_config(can_jump_to=["model"])`): if any call in `last.tool_calls` is `ask_user` and (disabled, `len(calls) != 1`, `invalid_tool_calls`, or `group.uncollected_ids`), rejects the entire batch with `Error: ...` `ToolMessage`s and `jump_to="model"` so sibling tools never run; `awrap_tool_call`: intercepts `ask_user`, calls `AskUserTool.pause(...)` (`interrupt`), validates answer with `AnswerInput`, and returns `ToolMessage` with `additional_kwargs={"user_input": {"request_id": ..., "status": "answered", "answer_hash": ...}}`.
  - `SubagentMiddleware(runner_factory: Callable[[], SubagentRunner])` — `abefore_agent`: starts a `SubagentGroup` and stores it per active run (keyed by run/session or injected via `config["configurable"]["subagents"]`); `aafter_model` (`@hook_config(can_jump_to=["tools"])`): if model tries to stop (`not (last.tool_calls or last.invalid_tool_calls)`) while `group.uncollected_ids` is non-empty, appends `wait_subagent` `tool_calls` onto the `AIMessage` and jumps to `"tools"`; `aafter_agent`: guarantees `await group.close()`.
  - `BookCompletionMiddleware(completion: BookCompletion, *, max_iterations: int)` — `aafter_model` (`@hook_config(can_jump_to=["model", "end"])`): when `state.get("required_output")` is set and model returns no executable tool calls (`not last.tool_calls and not last.invalid_tool_calls`), calls `completion.finish(state, config, on_progress=...)`; if `"repair"`, checks `state.get("run_model_call_count", 0) >= max_iterations` → sets `"failed"` + budget message and `jump_to="end"`, otherwise appends validation feedback and `jump_to="model"`; if `"complete"`, strips `chapterflow_internal` marker and updates `completion_status="complete"`. `aafter_agent`: if `state.get("required_output")` and `state.get("completion_status") != "complete"`, sets `completion_status="failed"`.

- [ ] **Step 1: Write the failing unit test (`tests/unit/test_lifecycle_middlewares.py`)**

Test:
1. `ProgressMiddleware`: emits `model_started`, pre-tool `message`, `tool_started`, `todo/write` on `write_todos`, and `tool_finished`.
2. `SandboxMiddleware`: prepares sandbox lazily on first `SANDBOX_TOOLS` call and persists `binding` in `state["sandbox"]`.
3. `AskUserMiddleware`: strips `ask_user` from tools when disabled; rejects `[ask_user, read_file]` batch in `aafter_model` without executing `read_file`; pauses with `interrupt` when valid and resumes with `answer_hash` metadata (Review Focus #2).
4. `SubagentMiddleware`: converts premature final `AIMessage` into `wait_subagent` calls when `uncollected_ids` exist and closes group in `aafter_agent` even on exception.
5. `BookCompletionMiddleware`: triggers `repair` loop (`jump_to="model"`) and marks `completion_status="failed"` when `run_model_call_count >= max_iterations` or when `ModelCallLimitMiddleware` exits early (`aafter_agent`).

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.conda\python.exe -m pytest tests/unit/test_lifecycle_middlewares.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'chapterflow.agent.middleware.lifecycle'`

- [ ] **Step 3: Implement `chapterflow/agent/middleware/lifecycle.py` and export from `__init__.py`**

Implement all 5 classes, paying exact attention to node/middleware ordering guarantees verified on `langchain 1.5.2`:
- `ModelCallLimitMiddleware` runs *before* `InvalidToolCallMiddleware`, `AskUserMiddleware`, `SubagentMiddleware`, and `BookCompletionMiddleware` in `aafter_model` (i.e., `ModelCallLimitMiddleware` is listed *after* them in `middleware=[...]` if using its `run_model_call_count` inside `aafter_model`, OR keep `ModelCallLimitMiddleware` first for `abefore_model` and have `BookCompletionMiddleware` check `state.get("run_model_call_count", 0) + 1 >= max_iterations` — choose the explicit invariant that `ModelCallLimitMiddleware` is placed **innermost** among the `after_model` decision middlewares `[BookCompletionMiddleware, SubagentMiddleware, AskUserMiddleware, InvalidToolCallMiddleware, ProgressMiddleware, ContextPromptMiddleware, ToolFoldingMiddleware, WebResultMiddleware, InspectImageMiddleware, SandboxMiddleware, TodoListMiddleware, ModelCallLimitMiddleware, ToolErrorMiddleware]` OR validate with `create_agent` graph inspection test that `__start__ -> ModelCallLimitMiddleware.before_model` still holds!).

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.conda\python.exe -m pytest tests/unit/test_lifecycle_middlewares.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "feat: add lifecycle AgentMiddleware modules for progress, sandbox, ask_user, subagents, and book completion"
```

---

### Task 6: Refactor `SubagentRunner`, `AgentLoop`, `UserInput`, `make_livingbook_agent`, `app.py` & Delete `graph.py`

**Files:**
- Modify: `chapterflow/agent/subagent.py`, `chapterflow/agent/loop.py`, `chapterflow/agent/user_input.py`, `chapterflow/agent/factory.py`, `chapterflow/livingbook/agent.py`, `chapterflow/api/app.py`
- Delete: `chapterflow/agent/graph.py`

**Interfaces:**
- Consumes: `make_chat_model`, `ChapterFlowAgentState`, `RunContext`, middlewares from Tasks 4–5, built-in `ModelCallLimitMiddleware`, `TodoListMiddleware`, `ToolErrorMiddleware`
- Produces:
  - `SubagentRunner(chat_model: BaseChatModel | None, sandbox: SandboxManager, model_name: str | None = None, ...)` compiled with `create_agent(..., middleware=[ModelCallLimitMiddleware(run_limit=max_iterations, exit_behavior="end"), InvalidToolCallMiddleware(), ToolErrorMiddleware(aon_error=...)], checkpointer=False)`
  - `AgentLoop(chat_model: BaseChatModel | None, workspace: Path, model: str | None = None, ..., extra_tools: Sequence[BaseTool] = ())` as a thin Facade preserving `process_direct`, `resume_direct`, `inspect_state`, `reset_sandbox`, `close`, plus `_model_entry_node = "ModelCallLimitMiddleware.before_model"` and `_terminal_node: str` (derived from compiled graph node exiting to `__end__` / `"BookCompletionMiddleware.after_model"` or `"ModelCallLimitMiddleware.after_model"`)
  - `make_livingbook_agent(config, chat_model, checkpointer, store, *, identity_prompt=None, sandbox=None, user_input=False)` passing `[WriteFileTool(files), EditFileTool(files), PublishBookTool(sandbox, store), ...]` into `make_agent(..., extra_tools=...)` so the graph compiles once with all Livingbook tools registered

- [ ] **Step 1: Verify interrupt/terminal node test cases fail before migration**

Add targeted assertions in `tests/unit/test_lifecycle_middlewares.py` or run existing `tests/integration/test_ask_user.py` / `tests/integration/test_invalid_tool_calls.py` once `graph.py` is touched, OR start by writing a focused unit test in `tests/unit/test_agent_loop_facade.py` checking:
1. `AgentLoop` compiles once with `create_agent` (`_model_entry_node`, `_terminal_node` leave `snapshot.next == ()` after `_close_cancelled_turn` and `reset_sandbox` — Review Focus #3).
2. `AgentLoop` constructor rejects `chat_model=None` only at execution time (allowing inspection-only instances).
3. `SubagentRunner` runs with `FakeChatModel` and stops cleanly on `ModelCallLimitMiddleware`.

Run: `.\.conda\python.exe -m pytest tests/unit/test_agent_loop_facade.py -v`
Expected: FAIL (new constructor signature `extra_tools` / `_model_entry_node` not implemented yet)

- [ ] **Step 2: Refactor `SubagentRunner` (`chapterflow/agent/subagent.py`) onto `create_agent`**

Replace `build_agent_graph` and `self.provider.chat` with `create_agent(model=bound_model, tools=self.tools.get_definitions(), system_prompt=SUBAGENT_PROMPT, middleware=[ModelCallLimitMiddleware(run_limit=max_iterations, exit_behavior="end"), InvalidToolCallMiddleware(), ToolErrorMiddleware(aon_error=...)], checkpointer=False)` (lazily validating `self.chat_model is not None` at `run()` time). Map `ModelCallLimitMiddleware`'s limit message to `MODEL_LIMIT_RESULT` when the model call budget is hit.

- [ ] **Step 3: Refactor `AgentLoop` (`chapterflow/agent/loop.py`), `UserInput` (`chapterflow/agent/user_input.py`), `factory.py`, `livingbook/agent.py`, `api/app.py`, and delete `graph.py`**

- Update `AgentLoop` to a thin Facade (~150–200 lines): register default tools + `extra_tools` (`make_livingbook_agent` passes book tools + `InspectImageTool` cleanly before graph compilation!), build the middleware stack once in `_build_graph()` using `create_agent(model=..., tools=..., middleware=..., state_schema=ChapterFlowAgentState, context_schema=RunContext, checkpointer=self.checkpointer)`.
- Expose `self._model_entry_node` (e.g. `"ModelCallLimitMiddleware.before_model"`) and `self._terminal_node` (last `after_model` node whose outgoing edge reaches `"__end__"` or `"ModelCallLimitMiddleware.after_model"`).
- Update `_close_cancelled_turn` and `reset_sandbox` to call `aupdate_state(..., as_node=self._terminal_node)` and stop referencing `iterations: 0`.
- Update `UserInput` (`chapterflow/agent/user_input.py`) to inspect `"tools"` tasks (instead of `"ask_user"`), use `interrupt_after=["tools"], interrupt_before=[self.agent._model_entry_node]` in `save` / `stabilize`, check `next == (self.agent._model_entry_node,)` (instead of `("agent",)`), and pass `as_node=self.agent._terminal_node` in `cancel` (Review Focus #2 & #3).
- Update `chapterflow/agent/factory.py` (`make_agent` accepts `chat_model` and `extra_tools`), `chapterflow/livingbook/agent.py` (`make_livingbook_agent` passes `extra_tools`), and `chapterflow/api/app.py` (`make_chat_model`, `app.state.chat_model`).
- Delete `chapterflow/agent/graph.py`.

- [ ] **Step 4: Run `test_agent_loop_facade.py` + architecture + unit tests**

Run: `.\.conda\python.exe -m pytest tests/unit/test_agent_loop_facade.py tests/architecture -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "refactor: rebuild AgentLoop, SubagentRunner, and UserInput on create_agent"
```

---

### Task 7: Align `BookService`, Frontend `ExecutionProgress`, Tests & Remaining `checks/`

**Files:**
- Modify: `chapterflow/livingbook/service.py`
- Modify: `ui/src/components/reading/ExecutionProgress.tsx`, `ui/src/components/reading/ExecutionProgress.test.tsx`
- Modify: `tests/unit/test_agent_identity.py`, `tests/unit/test_tool_progress.py`, `tests/unit/livingbook/test_mounts.py`, `tests/integration/test_local_startup.py`, `tests/integration/test_book_completion.py`, `tests/integration/test_ask_user.py`, `tests/integration/test_ask_user_http.py`, `tests/integration/test_book_http.py`, `tests/integration/test_invalid_tool_calls.py`, `tests/integration/test_inspect_image.py`, `tests/integration/test_livingbook_adaptive_loop.py`, `tests/integration/test_livingbook_authoring_quality.py`, `tests/integration/test_livingbook_loop_recovery.py`, `tests/integration/test_prompt_cache.py`, `tests/integration/test_publish_book_tool.py`, `tests/integration/test_web_search_agent.py`
- Modify: `checks/book_eval/author.py`, `checks/check_livingbook_loop_live.py`, `checks/eval_livingbook_delivery.py` (and `checks/check_lesson4.py`, `checks/check_lesson5.py` if retained)

**Interfaces:**
- Consumes: `FakeChatModel`, `make_chat_model`, `AgentLoop._terminal_node`, `TodoListMiddleware` (`write_todos` & `state["todos"]`)
- Produces:
  - `BookService.execution()`: resolves `"todos"` in order: active turn `own.todos` → `snapshot.values.get("todos")` → `latest_plan(messages)` (supporting legacy checkpoints — Review Focus #5)
  - `ExecutionProgress.tsx`: `tools` map includes both `write_todos: "更新计划"` and legacy `todo_write: "更新计划"`

- [ ] **Step 1: Update `BookService` & `ExecutionProgress` (+ unit test assertion for `write_todos`)**

- In `chapterflow/livingbook/service.py`: change `execution()` line 161 to check `own.todos` (when `own is not None`), else `info.snapshot.values.get("todos") or latest_plan(info.snapshot.values.get("messages", []))`.
- In `ui/src/components/reading/ExecutionProgress.tsx`: add `write_todos: "更新计划",` right above `todo_write: "更新计划",`. Add a test case in `ui/src/components/reading/ExecutionProgress.test.tsx` rendering `tool_name: "write_todos"` events.

- [ ] **Step 2: Run UI tests to verify `write_todos` rendering passes**

Run: `cd ui; npm run test:run -- ExecutionProgress.test.tsx`
Expected: PASS

- [ ] **Step 3: Migrate backend integration tests & `checks/` to `FakeChatModel` / `make_chat_model` / `write_todos` / `_terminal_node`**

Update all unit/integration tests listed above:
- Replace custom `Provider` fakes and `SimpleNamespace(... chat=...)` mocks (including in `tests/unit/test_agent_identity.py`) with `FakeChatModel` from `tests/fakes/chat_model.py`.
- Replace `todo_write` tool calls in fixtures with `write_todos` (while retaining explicit legacy `todo_write` backward-compatibility test assertions in `test_agent_messages_and_todos.py` / `test_prompt_cache.py`).
- Update `test_prompt_cache.py` to assert adjacent-request prefix stability with `create_agent`, `TodoListMiddleware`, `ToolFoldingMiddleware`, and `AskUserMiddleware` pause/resume.
- Update `test_local_startup.py` patch target from `chapterflow.agent.factory.make_provider` to `chapterflow.agent.factory.make_chat_model`.
- Update `as_node="finish_limit"` / `as_node="complete"` / `as_node="tools"` assertions in `test_mounts.py`, `test_book_http.py`, `test_invalid_tool_calls.py` to match the `create_agent` node names (`agent._terminal_node` / `"tools"`).
- Update `checks/book_eval/author.py`, `checks/check_livingbook_loop_live.py`, `checks/eval_livingbook_delivery.py` (and remove or update `ScriptedProvider` in `check_lesson4.py` / `check_lesson5.py`) to use `make_chat_model` / `BaseChatModel`.

- [ ] **Step 4: Run integration test suite**

Run: `.\.conda\python.exe -m pytest tests/integration -v`
Expected: PASS (with only environment-gated tests skipped if any)

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "refactor: align BookService, ExecutionProgress, tests, and checks with create_agent"
```

---

### Task 8: Full Verification & Prompt Caching Regression Report

**Files:**
- Inspect only (no planned code edits unless a check surfaces a defect)

- [ ] **Step 1: Run full backend test suite (`pytest`)**

Run: `.\.conda\python.exe -m pytest tests/unit tests/architecture tests/contract tests/integration/test_health.py tests/integration/test_local_startup.py tests/integration/test_book_http.py tests/integration/test_book_completion.py tests/integration/test_ask_user.py tests/integration/test_ask_user_http.py tests/integration/test_prompt_cache.py tests/integration/test_invalid_tool_calls.py tests/integration/test_inspect_image.py tests/integration/test_livingbook_adaptive_loop.py tests/integration/test_livingbook_authoring_quality.py tests/integration/test_livingbook_loop_recovery.py tests/integration/test_publish_book_tool.py tests/integration/test_web_search_agent.py tests/integration/test_book_quality_eval.py -v`
Expected: All executed tests PASS (zero unexpected failures)

- [ ] **Step 2: Run backend static checks (`ruff` and `pyright`)**

Run: `.\.conda\python.exe -m ruff check chapterflow tests checks; if ($LASTEXITCODE -eq 0) { .\.conda\python.exe -m pyright }`
Expected: `All checks passed!` and 0 Pyright errors

- [ ] **Step 3: Run frontend verification (`typecheck`, `test:run`, `build`)**

Run: `cd ui; npm run typecheck; if ($LASTEXITCODE -eq 0) { npm run test:run }; if ($LASTEXITCODE -eq 0) { npm run build }`
Expected: 0 TypeScript errors, all Vitest files pass, `ui/dist` builds cleanly

- [ ] **Step 4: Prepare `AGENTS.md` Prompt Caching Report**

Verify against `test_prompt_cache.py` results and document before final handoff:
1. First diff location across sessions (tool schema `todo_write` → `write_todos` + `TodoListMiddleware` system addendum at tail of static prompt).
2. Reason and scope of cache rebuild (one-time prefix rebuild only when resuming pre-refactor checkpoints; identical adjacent prefix within new/resumed turns).
3. Observed `test_prompt_cache.py` results (prefix equality across tool calls, subagent rewrite isolation, `ask_user` interrupt/resume, and `ToolFoldingMiddleware` batch stability).

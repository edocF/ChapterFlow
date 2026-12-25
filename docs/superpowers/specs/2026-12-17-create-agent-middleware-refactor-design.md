# Agent 架构重构设计：`create_agent` + `AgentMiddleware` + 标准 `BaseChatModel`

日期：2026-12-17  
基线：`36c0fc6`（已移除多 Agent 编辑部、章节生产 Workflow 及 DeepSearch Agent）  
选型：**方案 A — 迁移至 `langchain.agents.create_agent` + 标准 `BaseChatModel` + 「内置中间件优先、缓存与领域能力自定义 `AgentMiddleware`」**

---

## 1. 意图与背景（Intent & Why）

当前主 Agent（[loop.py](../../../chapterflow/agent/loop.py)）与子 Agent（[subagent.py](../../../chapterflow/agent/subagent.py)）仍采用早期的手写执行图 `build_agent_graph`（[graph.py](../../../chapterflow/agent/graph.py)）与自定义 `LLMProvider` 抽象（[providers/base.py](../../../chapterflow/providers/base.py)、[openai_compat_provider.py](../../../chapterflow/providers/openai_compat_provider.py)）。这种架构存在三个直接问题：

1. **巨型节点高度耦合**：`AgentLoop._agent_node` 与 `_tools_node` 同时内联了 10 余项横切职责——系统前缀拼接、网页摘要投影、持久化工具折叠、视觉看图与 DeepSeek 关闭 thinking 重试、Todo 提醒、模型调用进度、子代理自动回收、`ask_user` 中断、沙箱懒初始化、超大网页结果落盘、整书验收闭环，任何一处调整都要改动核心图逻辑。
2. **自定义 `LLMProvider` 与 LangChain 1.5 原生生态脱节**：`OpenAICompatProvider` 本质只是在 `BaseChatOpenAI` 外包了一层 `chat()` 方法，使项目无法直接接入 `langchain.agents.create_agent` 的标准 `BaseChatModel`、`ModelRequest` / `ToolCallRequest` 与 `AgentMiddleware` 体系。
3. **重复造轮子**：模型调用次数限制（`iterations` + `finish_limit`）、Todo 列表管理（`TodoWriteTool`）与工具异常捕获完全可以通过 `langchain 1.5.2` 已安装的内置中间件解决。

**重构核心意图**：以 **`create_agent` + 标准 `BaseChatModel` + 洋葱式 `AgentMiddleware` 栈** 彻底替换手写图与 `LLMProvider`；直接采用内置 `TodoListMiddleware`、`ModelCallLimitMiddleware`、`ToolErrorMiddleware` 砍掉可替代的自研代码；将缓存敏感及领域强绑定的能力拆为职责单一的自定义中间件，并在对外维持 `AgentLoop` / `AgentRuntime` / `BookService` / SQLite Checkpointer 的稳定边界。

---

## 2. 目标、非目标与反目标

### 目标（Goals）
1. **标准 Model / Provider 层**：删除 `LLMProvider` 与 `OpenAICompatProvider`，改为统一构造标准 LangChain `BaseChatModel`（实际使用 `BaseChatOpenAI`），同时保留 DeepSeek `max_tokens` 与 OpenRouter 路由兼容。
2. **原生 `create_agent` 执行内核**：主 Agent（`AgentLoop`）与只读子代理（`SubagentRunner`）统一通过 `langchain.agents.create_agent` 编译生成图。
3. **内置中间件最大化复用**：直接启用 `ModelCallLimitMiddleware`、`TodoListMiddleware` 与 `ToolErrorMiddleware`，删除自研 `build_agent_graph`、`TodoWriteTool` 与手工计数收尾节点。
4. **横切能力彻底中间件化**：将上下文构建、工具折叠、网页结果落盘、看图降级、`ask_user` 表单中断、沙箱懒启动、子代理生命周期、进度流与 `BookCompletion` 验收全部拆分为独立 `AgentMiddleware`。
5. **守住 Prompt Caching 与产品契约**：满足 [AGENTS.md](../../../AGENTS.md) 的前缀稳定性要求，保持前端交互书协议（`chapter-package-v1`）与断点恢复语义。
6. **移除 CLI 模块**：删除 `chapterflow/cli/`、`chapterflow/__main__.py`、`pyproject.toml` 中的 `typer`/`rich` 依赖与 `[project.scripts]` 入口，以及仅服务于 CLI 的测试与检查脚本，收敛为纯 Web/HTTP 应用入口（`uvicorn chapterflow.api.app:create_app --factory`）。

### 非目标（Non-Goals）
1. 不改动前端章节渲染契约（`chapter-package-v1`）、`library.sqlite` 数据模型与 `BookWorkspace` 文件结构。
2. 不重新引入 DeepSearch Agent、多 Agent 编辑部或独立 `build_chapter` Workflow。
3. 不改动前端与后端的 SSE 核心事件框架（仅按需适配 `write_todos` 工具名与标签）。

### 反目标（Anti-Goals）
1. **不保留旧 `LLMProvider` 做双层薄壳适配**：避免出现两套模型调用接口并存。
2. **不用无状态剪枝破坏 Prompt Caching**：禁止用内置 `ContextEditingMiddleware` 替代有状态的批量工具折叠。
3. **不把动态进度或实时钟注入系统前缀**：所有执行状态继续走 `on_progress` 事件流，入口冻结任务环境。

---

## 3. 备选方案与选型

基于对当前环境 `langchain 1.5.2` 内置中间件源码的实测核对，对比以下三条路径：

| 方案 | 核心形态 | 优点 | 缺点与取舍结论 |
|---|---|---|---|
| **方案 A（已选）** | `create_agent` + `BaseChatModel` + **内置（Todo / ModelCallLimit / ToolError）** + **自定义领域中间件（含持久化 `ToolFoldingMiddleware`）** | 彻底消除 `LLMProvider` 与手写图；最大化复用内置能力；守住 Prompt Caching 稳定性、回读折叠结果与 `ask_user` 多题表单体验 | 需自行维护约 8–9 个轻量化领域中间件，并微调前端 `Todo` 读取对 `write_todos` 的兼容 |
| **方案 B（舍弃）** | 在方案 A 基础上再删掉 `folding.py`，改用内置 `ContextEditingMiddleware(ClearToolUsesEdit)` | 代码量再少约 150 行 | 实测 `ClearToolUsesEdit` 是无状态 `deepcopy`：超过 `trigger` 后每新增一轮工具调用，`keep` 窗口前移 1 格，**导致长对话每轮都击穿 Prompt Cache 重算前缀**，且无 `read_folded_result` 回读能力 |
| **方案 C（舍弃）** | 保留 `LLMProvider` 包装成假 `BaseChatModel` | 测试夹具改动最少 | 仍保留自定义 Provider 抽象层，无法 cleanly 使用 `model_settings` / `bind_tools` 等原生能力，违背大重构目标 |

---

## 4. 目标架构与详细设计（方案 A）

### 4.1 Model / Provider 层重构

移除 `chapterflow/providers/base.py`（`LLMProvider`）和 `OpenAICompatProvider.chat()` 包装，改为直接向外部和 `create_agent` 提供标准 LangChain `BaseChatModel`：

- **工厂函数 `make_chat_model(config, *, model=None, max_tokens=..., temperature=..., max_retries=None) -> BaseChatOpenAI`**（放于 `chapterflow/providers/chat_model.py`，并由 [factory.py](../../../chapterflow/agent/factory.py) 导出/调用）：
  - **保留 `BaseChatOpenAI`（而非 `ChatOpenAI`）**：因为 `ChatOpenAI` 会把 `max_tokens` 改写为 `max_completion_tokens`，而 DeepSeek API 会静默忽略 `max_completion_tokens`。
  - **保留模型名解析与路由规则**：OpenRouter（`sk-or-` 前缀或 `openrouter` base URL）去除 `openrouter/` 前缀并保留 vendor；DeepSeek 官方接口去除 `deepseek/` 前缀。
  - **工具直连 `BaseChatModel`**：`WebFetchTool`（[web.py](../../../chapterflow/agent/tools/web.py)）、`ImageSearchTool`（[image_search.py](../../../chapterflow/agent/tools/image_search.py)）、`InspectImageTool`、`SubagentRunner` 与 `AgentLoop` 统一接收 `model: BaseChatModel | None`（不再持有 `provider` 属性）。
  - **配置参数切换**：若调用点需要不同 `temperature` 或 `max_tokens`（如 `SubagentRunner` 需要 `max_tokens <= 4096`），通过 `model.bind(max_tokens=..., temperature=...)` 或直接按参数实例化 `BaseChatOpenAI`；视觉请求关闭 DeepSeek thinking 时在中间件里通过 `request.override(model=...)` 绑定 `extra_body={"thinking": {"type": "disabled"}}`。

### 4.2 状态与运行时上下文（State & RunContext）

主 Agent 使用继承自 `langchain.agents.AgentState` 的 `ChapterFlowAgentState`：

```python
class ChapterFlowAgentState(AgentState):
    sandbox: NotRequired[dict[str, Any] | None]
    folded_results: NotRequired[list[dict[str, Any]]]
    required_output: NotRequired[str | None]
    completion_base_revision: NotRequired[int | None]
    completion_status: NotRequired[str | None]
    completion_result: NotRequired[dict[str, Any] | None]
```

- 内置 `TodoListMiddleware` 会自动通过其 `PlanningState` 合并 `todos` 字段到图状态；
- 内置 `ModelCallLimitMiddleware` 会自动通过其 `ModelCallLimitState` 合并 `thread_model_call_count` 与 `run_model_call_count` 到图状态。
- `RunContext` 继续作为 `context_schema` 传给 `create_agent`：
  - `on_progress: ProgressCallback | None`
  - `subagents: SubagentGroup | None`
  - `session_key: str`
  - `user_input_enabled: bool`

### 4.3 中间件执行栈与精确顺序（`chapterflow/agent/middleware/`）

`create_agent` 对 `middleware=[...]` 采用**洋葱模型**：列表中越靠前的中间件越先进入 `abefore_agent` / `abefore_model` / `awrap_model_call` / `awrap_tool_call`，也越晚处理返回方向（`aafter_model` / `aafter_agent` 为逆序）。

主 Agent 的完整中间件栈按从外到内排列如下：

| 顺序 | 中间件 | 类型 | 触发钩子 | 核心职责与替代关系 |
|---|---|---|---|---|
| **1** | `ModelCallLimitMiddleware` | **LangChain 内置** | `abefore_model`、`aafter_model` | 配置 `run_limit=max_iterations, exit_behavior="end"`。完全替代手写 `iterations` 计数与 `finish_limit` 节点（配合 `BookCompletionMiddleware` 在达上限且 `required_output` 未完成时补充 `"failed"` 状态与提示）。 |
| **2** | `TodoListMiddleware` | **LangChain 内置** | `awrap_model_call`、`aafter_model` | 注册内置 `write_todos` 工具并维护 `state["todos"]`，替代自研 `TodoWriteTool`（`todos.py` 中仅保留读取历史兼容与进度 diff 辅助，或简化为基于 `state["todos"]` 的同步）。 |
| **3** | `ProgressMiddleware` | 自定义 | `awrap_model_call`、`aafter_model`、`awrap_tool_call` | `awrap_model_call` 推送 `model_started`；`aafter_model` 当 `AIMessage` 含 `tool_calls` 且 `content` 非空时推送 `message`；`awrap_tool_call` 推送 `tool_started`/`tool_finished`（且当工具为 `write_todos` 成功时读取状态或参数推送 `todo/write` 事件）。 |
| **4** | `ContextPromptMiddleware` | 自定义 | `awrap_model_call` | 复用 [context.py](../../../chapterflow/agent/context.py) 的 `ContextBuilder` 构建静态 `SystemMessage`、冻结 `turn_environment` 与 `required_output` 指令，通过 `request.override(system_message=..., messages=...)` 提交，并写入 `prompt_versions` metadata 供 Langfuse 追踪。 |
| **5** | `ToolFoldingMiddleware` | 自定义 | `awrap_model_call`、`aafter_model` | 注册 `ReadFoldedResult` 工具；在 `awrap_model_call` 调用 [folding.py](../../../chapterflow/agent/folding.py) 执行阈值触发的持久化批量折叠，并将新折叠批次同步写入 state（保持公共前缀不抖动）。 |
| **6** | `WebResultMiddleware` | 自定义 | `awrap_model_call`、`awrap_tool_call` | `awrap_model_call` 执行 `web_model_message` 摘要投影；`awrap_tool_call` 在 `web_search` / `web_fetch` / `image_search` 返回超大文本时调用 [web_results.py](../../../chapterflow/agent/web_results.py) 的 `prepare_web_results` 将原文落盘到 `/workspace/work/research/`，并用返回回执替换模型可见正文。 |
| **7** | `InspectImageMiddleware` | 自定义 | `awrap_model_call` | 复用 [inspect_image.py](../../../chapterflow/agent/tools/inspect_image.py) 将本轮看图工具结果拼为多模态消息；命中 `api.deepseek.com` 时为 `request.model` 绑定 `extra_body={"thinking": {"type": "disabled"}}`；若多模态请求异常，自动调用 `mark_delivery_failed` 并以纯文本回退重试一次。 |
| **8** | `AskUserMiddleware` | 自定义 | `awrap_model_call`、`awrap_tool_call` | `awrap_model_call` 根据 `runtime.context.user_input_enabled` 决定是否暴露 `ask_user` 工具；`awrap_tool_call` 拦截 `ask_user`：校验未并发其他工具、未存在未回收子代理，校验通过后调用 LangGraph `interrupt(...)` 挂起并在恢复后验证/规范化 `AnswerInput` 与 `answer_hash` 返回 `ToolMessage`。 |
| **9** | `SandboxMiddleware` | 自定义 | `awrap_tool_call` | 当调用工具属于 `SANDBOX_TOOLS` 且 `state.get("sandbox")` 未准备时，推送 `sandbox_preparing` 并执行 `sandbox.prepare(...)`；将准备好的 `binding` 注入工具执行配置并通过 `Command(update={"sandbox": binding, "messages": [tool_msg]})` 写回 state。 |
| **10** | `SubagentMiddleware` | 自定义 | `abefore_agent`、`aafter_model`、`aafter_agent` | `abefore_agent` 创建本轮 `SubagentGroup`；`aafter_model` 当模型打算结束（无 `tool_calls`）但 `group.uncollected_ids` 非空时注入 `wait_subagent` 调用；`aafter_agent` 在异常/正常退出时保证 `await group.close()`。 |
| **11** | `BookCompletionMiddleware` | 自定义（可选） | `aafter_model`（`@hook_config(can_jump_to=["model", "end"])`） | 仅当注入 `BookCompletion`（Livingbook）时启用。当 `state.get("required_output")` 非空且模型准备结束（无 `tool_calls`）时：先调用 `BookCompletion.finish(...)`；若返回 `repair`，将校验反馈写入消息并返回 `Command(goto="model")` 打回修复；若已达调用上限或成功，更新 `completion_status` 并在成功时清理 `chapterflow_internal` 标记、推送 `book_saved`。 |
| **12** | `ToolErrorMiddleware` | **LangChain 内置** | `awrap_tool_call` | 使用自定义 `aon_error` 回调将未捕获工具异常格式化为 `Error: ...` `ToolMessage` 返回给模型，消除各处手写 `try/except`。 |

> **关于内置 `TodoListMiddleware` 与前端/服务的对齐说明**：
> - `TodoListMiddleware` 提供的工具名为 `write_todos`（现为 `todo_write`）。
> - [ExecutionProgress.tsx](../../../ui/src/components/reading/ExecutionProgress.tsx) 的 `tools` 映射表需同步增加 `write_todos: "更新计划"`（保留 `todo_write` 以兼容历史回放）。
> - [service.py](../../../chapterflow/livingbook/service.py) 的 `execution()` 改为优先读取 `snapshot.values.get("todos")`，若为空再兼容读取历史消息中的 `todo_write`/`write_todos`。
> - `TodoListMiddleware` 默认带有较长英文系统提示；为尽量减小对现有行为与 Token 的额外冲击，构造 `TodoListMiddleware(system_prompt=...)` 时可复用现有精简中文/英文约定或保持内置稳定静态前缀。

### 4.4 `SubagentRunner` 的同步改造

[subagent.py](../../../chapterflow/agent/subagent.py) 不再依赖 `build_agent_graph` 和 `LLMProvider`：
- 直接使用 `create_agent(model=subagent_model, tools=[list_dir, read_file, ...], system_prompt=SUBAGENT_PROMPT, middleware=[ModelCallLimitMiddleware(run_limit=max_iterations, exit_behavior="end"), ToolErrorMiddleware(...)], checkpointer=False)`；
- `SubagentMiddleware` 在每轮执行开始前生成只读子代理群组 `SubagentGroup`，并注册绑定该 `group` 的 `SpawnSubagentTool` 与 `WaitSubagentTool`（或通过 `ToolRuntime` 上下文访问 `runtime.context.subagents`，从而允许主图只编译一次并在多线程/多轮间复用同一个 `CompiledStateGraph`！）。

> **架构收益亮点**：因为 `create_agent` 支持 `context_schema=RunContext` 与中间件动态读取 `runtime.context`，`SpawnSubagentTool` / `WaitSubagentTool` 不再需要每轮重新拼装 `ToolRegistry`，`SubagentGroup` 的创建和关闭完全由 `SubagentMiddleware.abefore_agent` / `aafter_agent` 托管，`create_agent` 图在 `AgentLoop.__init__` 时**一次编译即可跨全生命周期复用**。

### 4.5 对外接口、Checkpoint、取消收尾与沙箱重置

保留 `AgentLoop`（[loop.py](../../../chapterflow/agent/loop.py)）作为薄门面（Facade）与 `AgentRuntime`（[runner.py](../../../chapterflow/runtime/runner.py)）、`BookService`（[service.py](../../../chapterflow/livingbook/service.py)）对接，确保上层 HTTP API 与 `BookService` 接口稳定（CLI 将在本次重构中一并移除）：
- **对外保留方法**：`process_direct`、`resume_direct`、`inspect_state`、`reset_sandbox`、`close`。
- **内部适配 `create_agent` 节点名**：
  - `create_agent` 编译图的主模型节点名为 `"model"`（工具节点名为 `"tools"`）。
  - `_close_cancelled_turn` 与 `reset_sandbox` 中原本写回 `as_node="finish_limit"` 的状态补丁，改为 `as_node="model"`（补齐未完成的取消 `ToolMessage` 与取消说明 `AIMessage`，确保 `snapshot.next` 清空且可恢复对话）。
- **`tool_folding` 持久化适配**：`ToolFoldingMiddleware` 不直接跨节点写 `folded_results` 造成前缀抖动时，采用 `abefore_model` / `aafter_model` 或 `Command` 方式把新折叠批次写入 `state["folded_results"]`，确保中断恢复与下一轮复用一致折叠记录（严格遵守 [AGENTS.md](../../../AGENTS.md)）。

### 4.6 Prompt Caching 工程约束核查（[AGENTS.md](../../../AGENTS.md)）

1. **首次差异位置与原因**：
   - `TodoListMiddleware` 会向模型请求注入一段静态 `write_todos` 说明（追加在系统提示词末尾），工具列表中 `todo_write` 替换为 `write_todos`；
   - `ContextPromptMiddleware` 保持与现有 `ContextBuilder` 完全一致的系统区块顺序（身份 → workspace 指令 → skills → memory）和入口冻结的 `turn_environment`（不写入实时钟、随机数、进度计数器）。
2. **预期缓存影响**：
   - **跨版本老会话恢复**：由于工具定义由 `todo_write` 变为 `write_todos` 且系统末尾增加了 Todo 说明，已有历史 checkpoint 在首次恢复时会在**工具/系统前缀处发生一次缓存失效并重建**；
   - **新会话与后续同轮次重试/恢复**：公共前缀在入口全部冻结，Tool 顺序固定，多轮工具调用与 `ToolFoldingMiddleware` 批量折叠均保持稳定前缀，后续相邻请求的缓存读取命中率与重构前保持同一水平。
3. **回归保障**：保留并更新 [test_prompt_cache.py](../../../tests/integration/test_prompt_cache.py)，验证重构后相邻请求公共前缀一致、`ask_user` 中断恢复复用同一静态前缀、`ToolFoldingMiddleware` 触发前后命中行为符合预期。

---

## 5. 留给实现阶段的细节（What's Left to the Builder）

以下工程实现细节留待 `writing-plans` 与编码阶段确定：
1. **中间件包拆分粒度**：在 `chapterflow/agent/middleware/` 下按关注点拆分文件（如 `context.py`、`folding.py`、`sandbox.py`、`web.py`、`vision.py`、`ask_user.py`、`subagents.py`、`completion.py`、`progress.py`）还是适度合并成 4–5 个内聚模块（建议合并相关性高的钩子，避免出现只有 15 行的碎文件）。
2. **测试 FakeChatModel 迁移**：现有测试（如 `test_ask_user.py`、`test_book_completion.py`、`test_prompt_cache.py`、`test_livingbook_adaptive_loop.py`、`test_invalid_tool_calls.py`）中基于旧 `LLMProvider` 的 Fake Provider 统一替换为继承 `BaseChatModel`（或轻量 `FakeChatModel` 测试工具类）以兼容 `create_agent`。
3. **`TodoListMiddleware` 与 `todo_reminder`**：确认是否通过轻量 `TodoReminderMiddleware` 或在 `TodoListMiddleware` 之后保留原来的 `todo.reminder` 间隔提醒配置（`TodoConfig.reminder`），并在配置关闭时保持零额外消息注入。
4. **`graph.py` 清理边界**：`normalize_invalid_tool_calls`、`invalid_tool_receipts`、`repair_invalid_tool_history` 等通用消息修复工具函数保留在 `chapterflow/agent/messages.py`（或保留在精简后的 `graph.py`），删除 `build_agent_graph` 图编排代码。

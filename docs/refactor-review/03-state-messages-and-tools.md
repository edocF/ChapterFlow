# 03. 图状态、消息修复与工具适配

## 1. 一句话定位与改动背景

这一组改动从原本混在手写大图 `chapterflow/agent/graph.py` 里的杂物堆，抽出了四个清晰干净的小模块：**持久化图状态与临时运行时上下文（`state.py`）**、**坏工具调用历史修复（`messages.py`）**、**Todo 兼容读取（`tools/todos.py`）** 以及 **无状态子代理工具（`tools/subagent.py`）**。

以前为了把所有东西塞进手写 `StateGraph`，`AgentLoop` 每跑一轮都要重新装配一次工具列表，坏消息修复函数和图编排逻辑也全粘在 `graph.py` 里。拆出来后，`graph.py` 可以整份删掉，主图只需要在启动时编译一次即可复用。

---

## 2. 功能链路串联

```
启动编译阶段:
  ChapterFlowAgentState (state.py) ──▶ 声明持久化字段 (sandbox / folded_results / completion_*)
  RunContext (state.py)            ──▶ 声明每轮临时依赖 (on_progress / session_key / user_input_enabled)
  SpawnSubagentTool / WaitSubagentTool (tools/subagent.py) ──▶ 不绑定具体 group，直接随主图编译一次

每轮执行 / 历史重建阶段:
  ContextBuilder (context.py) ──▶ 调用 messages.repair_invalid_tool_history() 兜底补全历史遗留的坏调用回执
  Tool 调用期间               ──▶ subagent.py 从 configurable["subagents"] 实时取出当轮 SubagentGroup
  模型输入/状态查看阶段       ──▶ todos.py 的 latest_plan 同时读取 write_todos 与旧 todo_write
```

---

## 3. 核心类与函数逐一说明

### 3.1 `chapterflow/agent/state.py`

1. **`MODEL_ENTRY_NODE = "ModelCallLimitMiddleware.before_model"`**
   - **人话作用**：常量，记录 `create_agent` 图里进入模型之前的标准前置节点名字，给 `UserInput` 和 `AgentLoop` 判断「当前是不是刚好卡在模型调用前等恢复」使用。
2. **`_replace_value(_old: Any, new: Any) -> Any`**
   - **人话作用**：`sandbox` 状态字段的自定义 LangGraph Reducer（后写覆盖）。
   - **为什么要有它**：当模型一轮并行调用多个需要沙箱的工具（比如同时 `write_file` 写 5 个章节组件）时，`ToolNode` 会并发触发 `SandboxMiddleware`。没有这个 Reducer，LangGraph 会在合并节点状态更新时直接炸 `InvalidUpdateError: Can receive only one value per step`。
3. **`ChapterFlowAgentState(AgentState[Any])`**
   - **人话作用**：主 Agent 存入 SQLite Checkpoint 的状态字段定义；自带 `messages`，再扩展 `sandbox`、`folded_results`、`required_output`、`completion_base_revision`、`completion_status`、`completion_result`（而 `todos` 与 `thread_model_call_count` / `run_model_call_count` 会被内置中间件自动合入）。
4. **`RunContext`**
   - **人话作用**：不可变 `dataclass`，装一次请求才有效、绝不落盘进数据库的临时依赖（`on_progress`、`subagents`、`session_key`、`user_input_enabled`），通过 `context_schema=RunContext` 注入给所有中间件钩子。

---

### 3.2 `chapterflow/agent/messages.py`

1. **`cancel_tool_call(tool_call: Mapping[str, Any]) -> ToolMessage`**
   - **人话作用**：为还没来得及执行就被打断的工具调用生成一个标准化「未执行回执」`ToolMessage`，防止下次发给 LLM 时因 `tool_call_id` 缺失回执而报协议 400 错误。
2. **`normalize_invalid_tool_calls(message: AIMessage) -> AIMessage`**
   - **人话作用**：如果模型返回了 JSON 解析失败的 `invalid_tool_calls` 且连 `id`/`name` 都不全，根据消息内容哈希生成稳定的确定性 ID（`invalid_...`）和兜底名称 `invalid_tool`。
3. **`invalid_tool_receipts(message: AIMessage) -> list[ToolMessage]`**
   - **人话作用**：针对每一条畸形调用生成一条 `Error: Invalid JSON tool arguments...` 回执并打上 `chapterflow_invalid_tool_call=True` 标记，引导模型拆分重写参数。
4. **`repair_invalid_tool_history(history: list[BaseMessage]) -> list[BaseMessage]`**
   - **人话作用**：给 `ContextBuilder.build_model_messages` 用的无副作用只读修补器：发给模型前扫描整段历史，只要发现以前落盘遗留下来的未配对 `invalid_tool_calls`，就临时在紧接着的位置补上错误回执（绝不修改存储中的原始对话记录）。

---

### 3.3 `chapterflow/agent/tools/todos.py`

移除了手写的 `TodoWriteTool`、`Todo`、`Plan`、`execute_todo` 以及旧的 `due_reminder` / `render_reminder` 周期提醒逻辑（全部改用原生 `TodoListMiddleware` 自带的 `write_todos`），只保留了向后兼容的读取辅助：

1. **`_coerce_todo_list(raw: Any) -> list[dict[str, str]] | None`**
   - **人话作用**：把不同来源（dict 参数、字符串解析、旧 JSON）统一规整为 `[{"content": ..., "status": ...}]`，不合格返回 `None`。
2. **`extract_todos_from_tool_call(args: Any) -> list[dict[str, str]] | None`**
   - **人话作用**：给 `ProgressMiddleware` 用的快速提取函数，直接从模型发出的 `write_todos` 调用参数 `{"todos": [...]}` 里提取待办列表。
3. **`_written(message: BaseMessage) -> list[dict[str, str]] | None`**
   - **人话作用**：从一条历史 `ToolMessage` 中识别当时写入的计划：
     - 优先认 LangChain 原生 `write_todos`（`content` 以 `"Updated todo list to "` 开头，用 `ast.literal_eval` 安全解析）；
     - 其次向下兼容重构前遗留的 `todo_write`（读取 `artifact["todos"]`）和更早期的 `update_todos`。
4. **`latest_plan(messages: list[BaseMessage]) -> list[dict[str, str]] | None`**
   - **人话作用**：倒序扫描本轮对话，在遇到当前真实用户消息之前返回最后一次更新的 Todo 列表；供断线恢复与历史视图回溯使用。

---

### 3.4 `chapterflow/agent/tools/subagent.py`

1. **`SpawnSubagentTool._arun(self, task: str, *, config: RunnableConfig) -> str`**
   - **人话作用**：不再在工具实例上绑死 `self.group`，而是每次执行时从 `config["configurable"]["subagents"]` 动态取当前回合的 `SubagentGroup`，调用 `group.start(task, config=config)` 立即返回 `{task_id, status: "running", next: ...}` JSON。
2. **`WaitSubagentTool._arun(self, task_id: str, *, config: RunnableConfig) -> str`**
   - **人话作用**：同样从 `config["configurable"]["subagents"]` 取出 `group`，`await group.wait(task_id)` 领取结果。

---

## 4. 编写过程中的小假设与工程决定

1. **`todos.py` 删除了单 `in_progress` 限制的本地校验逻辑（`allow_parallel_in_progress`）**：原本自己写的 `TodoWriteTool` 在 `allow_parallel_in_progress=False` 时会拒绝多条 `in_progress` 并报错。换用内置 `TodoListMiddleware` 的 `write_todos` 后，所有格式与状态由内置工具统一处理，少维护一套参数解析和错误文言；但如果你后续非常需要强制禁止并行 `in_progress`，可以在 `ProgressMiddleware` 或自定义包装中间件里补一个入参拦截。
2. **用 `ast.literal_eval` 解析 `write_todos` 的 `ToolMessage` 文本**：LangChain 内置 `write_todos` 固定返回 `f"Updated todo list to {todos}"`（即 Python `repr` 而不是标准 JSON），所以我们用只允许字面量、绝不执行代码的 `ast.literal_eval` 解析它。这也意味着如果未来升级 `langchain` 且它改动了这个返回前缀，需要同步更新 `todos.py` 的 `_written`。
3. **删除了 `AgentState.iterations` 与周期 `todo-reminder` 提醒**：模型调用次数改由内置 `ModelCallLimitMiddleware` 提供的 `thread_model_call_count` 与 `run_model_call_count` 承担；Todo 周期提醒逻辑（`TodoReminderConfig`、`due_reminder`、`render_reminder`）也已移除以保持 `ContextPromptMiddleware` 完全无状态（历史遗留的 `"todo-reminder"` 消息仍由 `BookService.messages()` 过滤隐藏）。

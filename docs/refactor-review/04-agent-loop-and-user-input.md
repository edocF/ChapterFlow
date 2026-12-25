# 04. `AgentLoop` 薄门面、`SubagentRunner`、`UserInput` 与应用装配

## 1. 一句话定位与改动背景

这一层把主 Agent（`AgentLoop`）、子代理（`SubagentRunner`）、提问断点管理（`UserInput`）、领域装配（`make_livingbook_agent`）和 FastAPI 生命周期（`app.py`）全部迁移到了 `create_agent` 范式上，同时彻底删掉了手写大图 `chapterflow/agent/graph.py`。

以前 `AgentLoop` 有近 600 行，既要当对外门面，又要亲自写节点循环；现在它被瘦身成一个不到 350 行的薄门面（其中一半还是标准参数保存、取消和沙箱重置兜底），图结构只在初始化时编译一次，所有模型/工具流转全由 13 层洋葱中间件驱动。

---

## 2. 功能链路串联

```
app.py lifespan 启动
   ├── make_chat_model(config) ──▶ 构造 BaseChatOpenAI (未配 Key 时传入 None)
   └── make_livingbook_agent(...)
         ├── 准备好 BookFiles 工具 (WriteFileTool / EditFileTool / PublishBookTool / InspectImageTool)
         └── make_agent(..., extra_tools=...)
               └── new AgentLoop(...)
                     ├── 注册默认工具 + extra_tools + ReadFoldedResult + AskUserTool + SubagentTools
                     └── _build_graph() ──▶ create_agent(13层中间件栈) 编译并缓存单一 graph

单次会话执行 (process_direct / resume_direct):
   SessionGuard 加会话锁 ─▶ 组装 RunContext ─▶ graph.ainvoke(...)
      ├── 若命中 ask_user interrupt ─▶ _final_content() 抛出 UserInputRequired ─▶ 等待 HTTP 调用 UserInput.save()
      │      └─▶ UserInput.save() 用 Command(resume=...) 推进 tools 节点并停在 ModelCallLimitMiddleware.before_model
      └── 若用户点击停止 (CancelledError) ─▶ _close_cancelled_turn() 补全未答工具回执并写到 _terminal_node，清空 next
```

---

## 3. 核心类与函数逐一说明

### 3.1 `chapterflow/agent/loop.py`（主 Agent 薄门面）

1. **`_UnconfiguredChatModel(BaseChatModel)` & `_tool_error_message(error, request)`**
   - **人话作用**：当本机还没配 API Key 启动后端（比如只浏览已生成书本或查看状态）时，`create_agent` 依然需要一个合法的 `BaseChatModel` 才能把图编译出来供 `aget_state` / `aupdate_state` 检查历史。这个占位模型允许图成功编译，只在真的被发请求时才报错。`_tool_error_message` 则是传给 `ToolErrorMiddleware(on_error=...)` 的二元回调，把工具异常格式化为 `Error executing <name>: <error>`。
2. **`AgentLoop.__init__(self, chat_model, workspace, ..., extra_tools=())`**
   - **人话作用**：收齐基础配置、预编译一次 `ContextBuilder` 系统提示让 Langfuse 元数据立即可见、注册全部工具（含调用方通过 `extra_tools` 塞进来的领域工具，同名覆盖默认沙箱工具），然后组装中间件栈调用 `_build_graph()`。
   - **重要属性**：
     - `_model_entry_node = "ModelCallLimitMiddleware.before_model"`
     - `_terminal_node`：自动从 `graph.get_graph().edges` 找出最终连向 `__end__` 的那个 `.after_agent` 节点（有验收时是 `BookCompletionMiddleware.after_agent`，否则是 `SubagentMiddleware.after_agent`）。
     - `tool_folding` property：允许测试或运行时动态修改 `agent.tool_folding` 并同步更新内部的 `ToolFoldingMiddleware.policy`。
3. **`_register_default_tools()` & `_make_subagent_runner()` & `_build_graph()`**
   - **人话作用**：分别负责装配默认文件/命令/搜索工具、按需实例化子代理（`max_tokens <= 4096`），以及按严格顺序（先验收、子代理、提问、坏调用修复、进度、预算、Todo、上下文、网页落盘、折叠、看图、沙箱、错误兜底）调用 `create_agent(...)`。
4. **`_run_config(session_key)` & `inspect_state(session_key)`**
   - **人话作用**：生成绑定同一个 `thread_id` 与 Langfuse `prompt_versions` 元数据的 `RunnableConfig`（已将 `recursion_limit` 放宽至 `max(25, max_iterations * 10 + 10)` 以容纳多层中间件节点步数）；`inspect_state` 只读不跑图。
5. **`process_direct(...)` & `_process_direct_locked(...)` & `_final_content(final)`**
   - **人话作用**：加 `SessionGuard` 锁后校验当前线程不能有未完成阻塞任务；在入口处把 `turn_environment` 和 `input_metadata` 冻结进新 `HumanMessage`；如果是 `required_output="book"`，先调 `BookCompletion.begin()` 锁定版本号并做乐观锁校验；跑图后，若遇到 `__interrupt__` 则抛出 `UserInputRequired`，若要求交书但 `completion_status != "complete"` 则抛错阻断，否则提取最后一条回复文本。
6. **`resume_direct(...)` & `_resume_direct_locked(...)`**
   - **人话作用**：恢复中断或崩溃后未完成的线程：先经 `UserInput.inspect` / `stabilize` 确认是否有待回答问题或未稳定落盘的回答；若线程已无下一步直接返回已有回复，否则同步一次最新 Todo 并用 `ainvoke(None)` 从断点继续。
7. **`_close_cancelled_turn(config)` & `reset_sandbox(session_key)`**
   - **人话作用**：任务被用户取消或重置环境时，把所有没来得及执行的 `tool_calls` 补全 `ToolMessage` 回执、附加说明型 `AIMessage`，然后调用 `aupdate_state(..., as_node=self._terminal_node)` 让 `snapshot.next` 干净清空为 `()`。

---

### 3.2 `chapterflow/agent/subagent.py`（只读子代理）

1. **`SubagentRunner.__init__(self, chat_model, sandbox, ...)`**
   - **人话作用**：给子代理注册只读工具（`list_dir`、`read_file` 以及父级传来的 `web_search`、`image_search`，绝不给写/执行权限）；若模型是 `BaseChatOpenAI`，通过 `.model_copy(update={"max_tokens": ..., "temperature": ...})` 限制子代理输出预算；再用 `create_agent` 配 `InvalidToolCallMiddleware`、`ModelCallLimitMiddleware`、`ToolErrorMiddleware` 编译出一张无 Checkpointer 的独立小图。
2. **`SubagentRunner.run(self, task: str, *, config: RunnableConfig) -> str`**
   - **输入**：明确的任务文本与继承了 `thread_id` 和 `sandbox` 的 `config`。
   - **输出**：带 `asyncio.timeout(self.timeout)` 限时，识别 `ModelCallLimitMiddleware` 返回的 `"Model call limits exceeded:..."` 并统一转为 `MODEL_LIMIT_RESULT`；正常结束则截断到 8000 字符以内并加上 `"Sub-agent result:\n"` 前缀。
3. **`SubagentGroup`（`start` / `wait` / `close` / `uncollected_ids`）**
   - **人话作用**：管理一个父回合内的最多 4 个并发异步 `asyncio.Task` 子任务；任务完成发进度提示；父回合异常或结束时 `close()` 统一 `cancel` 并回收。

---

### 3.3 `chapterflow/agent/user_input.py`（提问持久化边界）

因为 `create_agent` 里的工具都跑在 `"tools"` 节点，模型入口变成了 `"ModelCallLimitMiddleware.before_model"`（`MODEL_ENTRY_NODE`），所以 `UserInput` 对节点名做了如下精准映射：
- **`current_request(info)`**：识别 `info.snapshot.next == (MODEL_ENTRY_NODE,)` 作为「回答已落盘、正等显式恢复模型调用」的信号。
- **`inspect(session)`**：查找待决写操作时按 `t.name == "tools"` 过滤任务（原为 `"ask_user"`）。
- **`save(session, request_id, answers)` & `stabilize(session, info)`**：恢复 `Command(resume=...)` 时传入 `interrupt_after=["tools"], interrupt_before=[self.agent._model_entry_node]`，确保绝不越过模型边界触发真实大模型调用，并检查原始 SQLite checkpoint 确保回答真落盘。
- **`cancel(session, request_id)`**：把取消后的 `ToolMessage` 与终止 `AIMessage` 用 `as_node=self.agent._terminal_node` 写进状态，清空待执行节点。

---

### 3.4 `chapterflow/agent/factory.py`、`chapterflow/livingbook/agent.py` 与 `chapterflow/api/app.py`

- **`factory.py`**：导出 `make_chat_model` 和 `make_agent(..., chat_model, ..., user_input_prefix=None, extra_tools=())`。
- **`livingbook/agent.py`**：先造出 `WriteFileTool(files)`、`EditFileTool(files)`、`PublishBookTool(sandbox, store)` 和（如有）`InspectImageTool`，打包放进 `extra_tools` 一次传给 `make_agent`，等 `agent` 构造完再回填 `inspect_tool._inspect_state = agent.inspect_state`。
- **`api/app.py`**：在 FastAPI `lifespan` 中用 `make_chat_model` 初始化模型，挂到 `app.state.chat_model`。

---

## 4. 编写过程中的小假设与工程决定

1. **`SubagentRunner` 对非 `BaseChatOpenAI` 测试替身直接透传原模型对象**：生产环境使用 `BaseChatOpenAI.model_copy(...)` 设置子代理专用的 `max_tokens <= 4096` 与 `temperature`；测试用的 `FakeChatModel` 若用 `model_copy` 会拷贝 `PrivateAttr` 里的 `_calls` 列表导致父子调用记录分离，因此非 `BaseChatOpenAI` 直接传原对象，让 `FakeChatModel.calls` 能完整记录所有调用。
2. **用 `extra_tools` 在编译前注入 Livingbook 工具，而不是像以前一样先创建通用 `AgentLoop` 再事后 `agent.tools.register(...)`**：`create_agent` 会在构造时直接把工具注册死进 `ToolNode` 的 `tools_by_name`。因此我们在 `make_livingbook_agent` 里把文件重写、发布书本与看图工具前置收集好再一次编译。这也假设**测试代码也不应在 `make_agent` 返回后再动态往 `agent.tools` 加新工具**（若有需求，应通过 `extra_tools=[...]` 传入）。
3. **动态推算 `_terminal_node`**：直接读 `graph.get_graph().edges` 里连向 `"__end__"` 的 `.after_agent` 节点，而不是硬编码某个中间件名，这样以后即使在最外层增删拥有 `aafter_agent` 的中间件，取消和环境重置也不会留下卡死的 `snapshot.next`。
4. **把 `recursion_limit` 从 `max_iterations * 3 + 3` 调高为 `max(25, max_iterations * 10 + 10)`**：因为 `create_agent` 把多个拥有 `before_model` / `after_model` 钩子的中间件拆成了图上的独立节点，单轮模型+工具循环就会走过 ~7 个图节点；若沿用旧的 `* 3 + 3`（比如 `max_iterations=1` 时只有 6 步），还没走到 `BookCompletionMiddleware.after_model` 就会被 LangGraph 当成死循环强杀。

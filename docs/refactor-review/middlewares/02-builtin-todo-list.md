# 原生中间件 02：`TodoListMiddleware`

## 1. 一句话定位与改动背景

这是 LangChain 1.5 自带的**任务计划管理器**：自动给模型注入一个 `write_todos` 工具，并替我们在图状态里维护 `state["todos"]` 列表（每条含 `content` 和 `status`）。

它替代了我们原来在 `chapterflow/agent/tools/todos.py` 里自己写的 155 行 `TodoWriteTool`、`Todo`、`Plan` 和 `execute_todo`。

---

## 2. 功能链路串联

```
AgentLoop._build_graph()
   └── 注入 TodoListMiddleware(system_prompt="")
          │
          ├── 1. 自动注册工具 write_todos(todos: list[Todo]) 到 ToolNode
          ├── 2. awrap_model_call: 把 system_prompt 加进 request.system_message
          │      (随后内层的 ContextPromptMiddleware 会将其与主系统提示词压平为纯字符串)
          └── 3. 当模型调用 write_todos 时：
                 ├── Tool 返回 Command(update={"todos": todos, "messages": [ToolMessage("Updated todo list to ...")]})
                 ├── ProgressMiddleware.awrap_tool_call 识别到 write_todos 成功，发射 SSE todo/write 事件
                 └── 状态 snapshot.values["todos"] 持久更新，供 BookService.execution() 直接读取
```

---

## 3. 核心类与配置逐一说明

- **构造位置**：`AgentLoop._build_graph()`（`chapterflow/agent/loop.py`）。
- **使用配置**：
  ```python
  TodoListMiddleware(system_prompt="")
  ```
- **内置工具 `write_todos(todos, tool_call_id)`**：
  - **输入**：`todos: list[Todo]`（每个元素包含 `content: str` 与 `status: Literal["pending", "in_progress", "completed"]`），与前端 `TodoPanel` 数据结构 1:1 匹配。
  - **输出**：返回 LangGraph `Command(update={"todos": todos, "messages": [ToolMessage("Updated todo list to ...", ...)]})`。

---

## 4. 编写过程中的小假设与工程决定

1. **刻意传了 `system_prompt=""` 覆盖 LangChain 的默认英文长提示**：
   - LangChain `TodoListMiddleware` 默认会往每次模型调用的系统提示词末尾硬塞一段上千字符的英文 Todo 使用教程。然而我们的 `agent-instructions.md` 已经自带了精简约定，`write_todos` 工具自己的 `description` 也写得很清楚。如果保留那段默认长提示，不仅每轮白烧上千 Token，还会打破现有测试对精确系统提示词的校验。传 `system_prompt=""` 既用上了内置工具与状态管理，又零 Prompt 膨胀。
2. **注意它在 `awrap_model_call` 中会把 `SystemMessage.content` 转成块列表 `[{"type": "text", ...}]`**：
   - 就算传了 `system_prompt=""`，源码仍会把 `SystemMessage` 转成 `content_blocks` 列表。因此我们把 `ContextPromptMiddleware` 排在 `TodoListMiddleware` 的**内层**，由 `ContextPromptMiddleware` 把外层附录（若未来配了的话）压平回纯字符串 `SystemMessage`，保证 DeepSeek / OpenRouter 兼容性与 `test_agent_identity` 一致。
3. **放弃了原有 `TodoConfig.allow_parallel_in_progress=False` 的强校验**：
   - 原 `TodoWriteTool` 在配置禁止并行时会在工具内部报错拒绝两个 `in_progress`；内置 `write_todos` 不限制几个 `in_progress`（而实际上我们默认配置 `allow_parallel_in_progress` 本来就是 `True`）。如果未来必须强制单任务进行中，可以在自定义 `ProgressMiddleware` 前置加一道参数检查。

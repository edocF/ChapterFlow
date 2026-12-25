# 自定义中间件 04：`ContextPromptMiddleware`

## 1. 一句话定位与改动背景

这是每次调用大模型前的**纯无状态上下文总装车间**，负责把静态身份提示词、入口冻结的 `turn_environment`、附件上下文以及历史未配对坏工具补丁精准地装配到模型请求里，同时严格遵守 `AGENTS.md` 的 Prompt Caching 前缀稳定性。

以前这些逻辑塞在 `AgentLoop._agent_node` 的第 198 行（以及原本带 `todo-reminder` 的复杂状态提交）。现在把 `todo-reminder` 移除后，本中间件彻底变成**只投影、不改写任何持久化 Checkpoint** 的纯函数式拦截器（源码位于 `chapterflow/agent/middleware/model_context.py`）。

---

## 2. 功能链路串联

```
awrap_model_call(request, handler)
   │
   ├── 1. 调 self.context.build_model_messages(request.messages, required_output=...)
   │      ├── 生成静态 SystemMessage（身份 + workspace 指令 + skills + memory）
   │      ├── 倒序找最后一条真实 HumanMessage，把附加的 continuation_context / context_attachment 拼进去
   │      ├── 插入入口冻结的 turn_environment (HumanMessage)
   │      └── 调 repair_invalid_tool_history() 临时修复遗留未配对坏调用
   │
   ├── 2. 合并外层系统附录（如 TodoListMiddleware），压平为纯字符串 SystemMessage
   │
   └── 3. 直接转发给下一层：handler(request.override(system_message=system_msg, messages=history))
          (不向 state / checkpoint 写入任何额外消息，完全无状态)
```

---

## 3. 核心类与函数逐一说明

源码位置：`chapterflow/agent/middleware/model_context.py`

1. **`ContextPromptMiddleware.__init__(self, context: ContextBuilder)`**
   - **人话作用**：绑定上下文构造器实例。
   - **输入**：`ContextBuilder` 实例。
2. **`awrap_model_call(self, request: ModelRequest[RunContext], handler) -> ModelResponse | AIMessage`**
   - **输入**：来自上层的 `ModelRequest`（含外层可能设置的 `system_message`、原始对话 `messages`、图状态 `state["required_output"]`）。
   - **输出与核心动作**：
     - 永远不修改原始持久化历史数组；
     - 如有外层 `TodoListMiddleware` 的 `system_message` 文本，接在主 `SystemMessage` 之后并用换行分隔，再整体压平为纯 `str`；
     - 直接将拼接好环境快照与临时补丁的 `history` 交给下层 `handler`。

---

## 4. 编写过程中的小假设与工程决定

1. **刻意移除原 `todo-reminder` 周期提醒机制**：
   - 原提醒机制依赖在模型返回时强行插在 `AIMessage` 之前的持久消息写回逻辑来维持 Prompt Caching，对一个几乎不触发且非必需的提醒而言复杂度过高。移除后，`ContextPromptMiddleware` 变成 100% 无状态前缀拼装器，`BookService.messages()` 中保留了对 `"todo-reminder"` 标记的过滤以兼容老会话。
2. **排在 `TodoListMiddleware` 内层并压平 `system_message` 为 `str`**：
   - 避免 `TodoListMiddleware` 把 `SystemMessage.content` 强行变成 list 引发的下游差异，并确保任何时候 `messages[0].content` 都以主 `ContextBuilder` 的静态字符串前缀开头。

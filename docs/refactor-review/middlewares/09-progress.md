# 自定义中间件 09：`ProgressMiddleware`

## 1. 一句话定位与改动背景

这是整套系统向前端 SSE 推送「现在在干嘛」的**实时广播站**（源码位于 `chapterflow/agent/middleware/lifecycle.py`）。

它把以前零散插在 `_agent_node`（第 219、276 行）和 `execute_tool_calls`（`graph.py` 第 145–171 行）里的全部 `on_progress(...)` 打点集中到同一处，**绝不修改发给模型的消息或图状态，只做纯旁路事件投影**。

---

## 2. 功能链路串联

```
一轮正常模型 + 工具执行期间的广播顺序：
  1. awrap_model_call ──▶ 调大模型前先发 on_progress("model_started")
  2. aafter_model     ──▶ 模型打算调工具且附带了思考文字 ─▶ 发 on_progress("message", text=last.content)
  3. awrap_tool_call  ──▶
       ├── 执行前：提取安全摘要 detail（仅文件路径 / publish summary，绝不泄露原文）
       │          发 on_progress("tool_started", tool_name, tool_call_id, detail)
       │          把 on_progress 注入 request.runtime.config["configurable"]["on_progress"]
       ├── 执行中：await handler(request)
       │          (若发生 GraphInterrupt 如 ask_user 暂停，直接冒泡不误报 tool_finished)
       └── 执行后：若工具是 write_todos/todo_write 且未报错 ─▶ 解析并发送 on_progress("todo/write", todos=..., tool_call_id=...)
                  判断成功与否 ─▶ 发 on_progress("tool_finished", ..., success=True/False)
```

---

## 3. 核心类与函数逐一说明

1. **`_tool_detail(name: str, args: Any) -> str` & `_extract_tool_message(result) -> ToolMessage | None`**
   - **人话作用**：
     - `_tool_detail` 做脱敏摘要提取——`read_file`/`write_file`/`edit_file`/`list_dir` 只取 `path` 前 500 字，`publish_book` 只取 `summary` 前 160 字，其他工具（尤其 `exec` 命令本身与文件正文）一律返回空字符串，防止把敏感密钥或长文本推到前端。
     - `_extract_tool_message` 从工具直接返回的 `ToolMessage` 或内置工具返回的 `Command(update={"messages": [...]})` 里把实际 `ToolMessage` 掏出来检查内容和状态。
2. **`ProgressMiddleware.awrap_model_call(self, request, handler)`**
   - **作用**：通过 `request.runtime.context.on_progress` 发出 `"model_started"`。
3. **`ProgressMiddleware.aafter_model(self, state, runtime)`**
   - **作用**：仅当最新 `AIMessage` 同时带着工具调用且 `content` 非空（即“边思考边调工具的旁白”）时，发出 `"message"` 事件；如果已经是纯文本最终回答，则留给外层 `AgentRuntime` 在结束时作为最终结果交付，避免重复显示。
4. **`ProgressMiddleware.awrap_tool_call(self, request, handler)`**
   - **输入/输出**：透传下层 `handler(request)` 返回值；途中发 `"tool_started"`、按需发 `"todo/write"`、正常返回后发 `"tool_finished"`；向 `request.runtime.config["configurable"]` 原地注入 `on_progress`。

---

## 4. 编写过程中的小假设与工程决定

1. **必须原地修改 `request.runtime.config["configurable"]`，而不能只重新给 `runtime.config` 赋新字典**：
   - 在实测 LangGraph `ToolNode._arun_one` 源码时我们发现，LangGraph 在进入 `awrap_tool_call` 之前已经把 `tool_runtime.config` 引用捕获进了局部变量 `config`。直接修改 `configurable` 字典内容才能保证下游 `BaseTool._arun(config=...)` 收到最新的 `on_progress`。
2. **`GraphInterrupt` 时不发 `tool_finished`**：`ask_user` 暂停是通过 LangGraph 抛 `GraphInterrupt` 控制的，此时问题还没回答完、工具不算失败也不算完成，因此不加 `try/except` 拦截异常，让它直接上抛。
3. **兼容并行 `ToolNode` 的乱序完成事件**：`create_agent` 下的 `ToolNode` 使用 `asyncio.gather` 并发跑同一批多个 `tool_calls`，所以 `tool_started` 与 `tool_finished` 不再保证严格交替一对一顺序，而是靠 `tool_call_id` 配对（前端 `ExecutionProgress.tsx` 本身就是按 `tool_call_id` 查 Map 匹配的）。

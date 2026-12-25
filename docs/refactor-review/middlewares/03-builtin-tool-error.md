# 原生中间件 03：`ToolErrorMiddleware`

## 1. 一句话定位与改动背景

这是 LangChain 1.5 自带的**工具异常兜底网**：在最内层包住所有工具执行（`awrap_tool_call`），任何工具万一抛出了没被自己内部 `try/except` 接住的 Python 异常，统一把它转成 `ToolMessage(content="Error executing <name>: ...", status="error")` 喂回给大模型自己想办法修，而不是让整次对话直接崩溃。

它替代了原来 `ToolRegistry.execute`（`registry.py`）和各工具调用处的手动异常捕获（现在 `create_agent` 的 `ToolNode` 直接调工具 `_arun`，不再经过 `ToolRegistry.execute`）。

---

## 2. 功能链路串联

```
ToolNode 准备执行某个工具
   ▼ 经过外层 Progress / Sandbox / WebResult / AskUser / Subagent 中间件
   ▼ 进入最内层 ToolErrorMiddleware.awrap_tool_call
      │
      ├── 正常工具返回 ToolMessage / Command ─▶ 原样沿洋葱向外返回给 ProgressMiddleware 发 tool_finished
      ├── LangGraph 控制流异常 (GraphBubbleUp / GraphInterrupt，例如 ask_user 暂停) ─▶ 直接放行冒泡，绝不吞掉！
      └── 普通 Python Exception ─▶ 调用 on_error(exc, request) 生成错误文本
                                   包装成 ToolMessage(status="error") 返回给外层 ProgressMiddleware (发 tool_finished success=False) 与模型
```

---

## 3. 核心类与配置逐一说明

- **构造位置**：`AgentLoop._build_graph()`（`chapterflow/agent/loop.py`）和 `SubagentRunner.__init__()`（`chapterflow/agent/subagent.py`）。
- **使用配置**：
  ```python
  def _tool_error_message(error: Exception, request: ToolCallRequest) -> str:
      return f"Error executing {request.tool_call['name']}: {error}"

  ToolErrorMiddleware(on_error=_tool_error_message)
  ```
- **关键钩子：`awrap_tool_call(request, handler)`**：
  - **输入**：`request: ToolCallRequest`（包含 `tool_call` 字典、工具对象与状态），以及下一层 `handler`。
  - **输出**：正常工具返回值；或在普通异常时调用二元回调 `on_error(exc, request)` 生成错误 `ToolMessage`。

---

## 4. 编写过程中的小假设与工程决定

1. **必须放在所有自定义工具中间件的最内层（列表最后一个）**：
   - **原因**：这样一来，当工具真报错时，`ToolErrorMiddleware` 先把异常折成带 `status="error"` 的 `ToolMessage`，返回途中才能正常经过外层的 `ProgressMiddleware`，保证前端也能收到 `tool_finished(success=False)` 事件；同时 `AskUserMiddleware` 引发的 `GraphInterrupt` 属于 `GraphBubbleUp` 子类，原生源码已明确放行冒泡，不会误伤中断机制。
2. **使用同步二元回调 `on_error=(error, request)` 而不是 `aon_error`**：
   - 在 `langchain 1.5.2` 中，无论同步还是异步路径，`ToolErrorMiddleware` 都会把异常和 `ToolCallRequest` 两个参数传给回调（且 `aon_error` 要求必须是 `async def` 协程函数）。我们在前期开发一度只写了一个参数，是靠 `pyright` 类型检查及时扫出并修正为双参数同步 `on_error`（因为格式化错误字符串不需要任何 I/O，用同步纯函数最快也最安全）。
3. **不带参实例化 `ToolErrorMiddleware()` 会直接报 `ValueError`**：这是 LangChain 源码硬要求，因此即使报错格式很简单，也显式提供了 `_tool_error_message` 保持与原有 `"Error executing ..."` 前缀完全一致（`ProgressMiddleware` 会根据 `"Error"` 前缀与 `status="error"` 判定失败）。

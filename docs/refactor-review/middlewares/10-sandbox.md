# 自定义中间件 10：`SandboxMiddleware`

## 1. 一句话定位与改动背景

这是负责**沙箱容器按需懒启动 + 会话并发加锁 + 工具凭据透传**的工具包装中间件（源码位于 `chapterflow/agent/middleware/lifecycle.py`）。

以前在旧大图 `graph.py` 和 `loop.py` 里，不仅有一个专门的 `prepare_sandbox` 图节点，`_tools_node` 恢复时还得自己再判一遍 `is_prepared`。现在全部合并进这一个 `awrap_tool_call` 中间件：**只要会话只纯聊天或只联网搜资料，绝不浪费钱去连 OpenSandbox；只有真正撞上文件/命令/发布/子代理工具那一刻才懒初始化一次**。

---

## 2. 功能链路串联

```
ToolNode 准备执行工具 (request.tool_call["name"])
   ▼ SandboxMiddleware.awrap_tool_call(request, handler)
   │
   ├── 1. 若属于 SANDBOX_TOOLS {"exec", "read_file", "write_file", "edit_file", "list_dir", "spawn_subagent", "publish_book"}：
   │      ├── 获取 thread_id / session_key（缺失直接抛 ValueError）
   │      ├── 按会话加 asyncio.Lock 防止同一批并行 write_file 重复启动多个容器！
   │      └── 若当前 binding 尚未 prepared（查 state.get("sandbox") 与本轮缓存 self._bindings）：
   │             ├── 发 on_progress("sandbox_preparing")
   │             ├── 调 await self.sandbox.prepare(key, binding)
   │             └── 记录 prepared_new = True，缓存到 self._bindings[key]
   │
   ├── 2. 无论是不是 SANDBOX_TOOLS：
   │      原地向 request.runtime.config["configurable"] 写入 {"sandbox": binding, "on_progress": ..., "thread_id": ...}
   │
   └── 3. 执行 await handler(request)：
          ├── 若 prepared_new == False ─▶ 直接返回原结果
          └── 若 prepared_new == True  ─▶ 把 "sandbox": binding 合进 Command(update=...) 写回 Checkpoint
```

---

## 3. 核心类与函数逐一说明

1. **`SANDBOX_TOOLS` 常量集合**
   - **作用**：显式枚举 7 个依赖容器挂载或持久化沙箱标识的工具；像 `web_search`、`web_fetch`、`image_search`、`write_todos`、`ask_user` 不在其中，保证纯调研和沟通绝不触发沙箱启动。
2. **`SandboxMiddleware.__init__(self, sandbox: SandboxManager)`**
   - **属性**：`self._locks`（每个会话一把异步锁）、`self._bindings`（同一步多工具并发时在状态合并前共享新鲜建好的 binding）。
3. **`awrap_tool_call(self, request, handler) -> ToolMessage | Command`**
   - **输入**：`ToolCallRequest`（包含 `tool_call`、`state["sandbox"]` 与 `runtime.config`）。
   - **输出**：透传工具执行结果，或者在刚刚新准备好沙箱时返回包装了 `"sandbox": binding` 的 `Command`。

---

## 4. 编写过程中的小假设与工程决定

1. **为什么必须加 `self._locks[key]` + `ChapterFlowAgentState.sandbox` Reducer**：
   - **原因**：当模型一次生成 4 个并行 `write_file` 时，`ToolNode` 会同时启动 4 个 `SandboxMiddleware.awrap_tool_call` 协程。没有锁会连发 4 次 `sandbox.prepare()`；同时如果在合并 `Command` 时有多个分支都带了 `sandbox` 字段，需要 `state.py` 中的 `_replace_value` reducer 避免 `InvalidUpdateError`。
2. **仅当本回合确实执行过 `sandbox.prepare()` 才设 `prepared_new = True`**：避免已经准备好的沙箱每调一次工具都反复往状态写 `Command(update={"sandbox": ...})`。
3. **假设 `AgentLoop.reset_sandbox()` 销毁沙箱时，本机 `self._bindings` 里如果还留着旧引用也没关系，因为 `sandbox.is_prepared()` 会去校验真实状态，不过更稳妥的做法是下轮会首先从已清空的 `state.get("sandbox")`（`None`）和 `is_prepared` 校验**：由于 `sandbox.prepare()` 在遇到失效 binding 时会按窄恢复策略重建，且 `is_prepared` 会校验 `self._clients` / 挂载版本，不会拿已经销毁的旧沙箱充数（在 `tests/unit/livingbook/test_mounts.py` 已完整验证 `expired` 沙箱恢复）。

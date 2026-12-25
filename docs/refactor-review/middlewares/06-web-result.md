# 自定义中间件 06：`WebResultMiddleware`

## 1. 一句话定位与改动背景

这是专门治**网页搜索/抓网页结果动辄几万字爆破上下文**的双面中间件（源码位于 `chapterflow/agent/middleware/model_context.py`，核心逻辑复用 `chapterflow/agent/web_results.py`）。

以前在旧图里，`_tools_node` 执行完工具后要调一次 `prepare_web_results`，`_agent_node` 发请求前又要调一次 `web_model_message`。现在统一收拢到这一个中间件的「工具出口」和「模型入口」两侧：**落盘时保留完整结果进 Checkpoint，发给模型时只让它看 6KB 以内的紧凑导航预览**。

---

## 2. 功能链路串联

```
【工具返回侧 awrap_tool_call】
   web_search / image_search / web_fetch 执行完成 ─▶ 返回 ToolMessage
      ├── 长度 <= 6,000 或报错 ─▶ 原样放行
      └── 成功且 > 6,000 字符 ─▶ prepare_web_results()
             ├── 将完整原文落盘到 /workspace/work/research/{tool}/{slug}-{hash}.{json|txt}
             │   (Livingbook 会话直接写进书库工作区，普通会话走沙箱写文件)
             ├── 在 ToolMessage.artifact["web_preview"] 挂上 <= 6KB 的摘要（含 saved_paths / omitted_results）
             └── 若落盘过程中顺便懒准备了沙箱，则返回 Command(update={"sandbox": new_binding, "messages": [result]})

【模型输入侧 awrap_model_call】
   把消息列表里所有带 artifact["web_preview"] 的网页 ToolMessage
   ──▶ 临时投影成 content = artifact["web_preview"] 的轻量版本发给大模型
   (若大模型真的想读全文细节，可根据 saved_paths 去调 read_file 精读某几段)
```

---

## 3. 核心类与函数逐一说明

1. **`WebResultMiddleware.__init__(self, sandbox: SandboxManager)`**
   - **人话作用**：持有 `SandboxManager` 实例，用来判断和写入研究素材目录。
2. **`awrap_model_call(self, request, handler)`**
   - **输入**：`ModelRequest`。
   - **输出**：对所有消息过一遍 `web_model_message(m)`（纯投影 copy，不改原对象），然后调用下层 `handler`。
3. **`awrap_tool_call(self, request, handler) -> ToolMessage | Command`**
   - **输入**：`ToolCallRequest`。
   - **动作与输出**：
     - 先 `await handler(request)` 等内层工具跑完；
     - 若返回值是 `ToolMessage` 且工具名属于 `{"web_search", "image_search", "web_fetch"}`，从 `runtime.config["configurable"]` 抽出 `thread_id` 与当前 `state.get("sandbox")` 传给 `prepare_web_results`；
     - 若写文件导致 `sandbox` 绑定发生了变化，包装为 `Command(update={"sandbox": new_binding, "messages": [result]})` 同步更新状态；否则直接返回已被原地挂好 `artifact` 的 `result`。

---

## 4. 编写过程中的小假设与工程决定

1. **在 `awrap_tool_call` 里优先取 `runtime.context.session_key` 作为没有 `thread_id` 时的兜底会话名**：
   - 虽然线上总是有 `thread_id`，但在部分跳过 checkpointer 的隔离单测里 `configurable["thread_id"]` 可能没填，用 `session_key` 兜底可以让 Livingbook 落盘逻辑照样跑通。
2. **落盘异常时不阻断主流程**：沿用 `web_results.py` 原本策略——只要落盘过程失败（例如 `BookWorkspace` 没初始化好），打一条 `WARNING` 日志并原样保留完整 `ToolMessage` 给模型，绝不因为一个本地缓存失败而丢掉刚刚联网查回来的资料。
3. **`ToolMessage` 持久化依然存全文，只靠 `.artifact["web_preview"]` 触发投影**：这样将来无论你是打开 SQLite 排查模型到底拿到了什么搜索原数据，还是重放历史，都能拿到未经截断的原始结果。

# 自定义中间件 07：`InspectImageMiddleware`

## 1. 一句话定位与改动背景

这是专管**多模态看图交付、DeepSeek thinking 兼容性以及看图失败自动降级**的视觉适配中间件（源码位于 `chapterflow/agent/middleware/model_context.py`，核心图文加载复用 `chapterflow/agent/tools/inspect_image.py`）。

以前在旧图 `_agent_node`（第 210–251 行）里，它混在主模型节点中直接调用两遍 `provider.chat()`。现在把它抽出来后，普通文本模型压根不感知图片逻辑，而视觉轮次的特殊处理全关在这一层里。

---

## 2. 功能链路串联

```
awrap_model_call(request, handler)
   │
   ├── 0. 若 inspect_tool is None（例如未开搜图或非持久化）─▶ 直接放行 handler(request)
   │
   ├── 1. 调 self.inspect_tool.model_messages(list(request.messages))
   │      将本轮末尾的 inspect_image ToolMessage 展开成图文混合消息块（其余文本不变）
   │
   ├── 2. 判定是否为本轮视觉对话 (vision_turn = has_images or 本轮历史出现过 inspect_image)
   │      └── 若是，临时给 LangGraph var_child_runnable_config 挂载 metadata["chapterflow_vision_turn"] = True
   │      └── 若 has_images 且 endpoint 是 api.deepseek.com：
   │          往 request.model_settings 合并 extra_body={"thinking": {"type": "disabled"}}
   │
   ├── 3. 发起模型调用 handler(prepared, model_settings)
   │      ├── 成功且 finish_reason != "error" ─▶ 若生成过 receipts，用 ExtendedModelResponse 持久化最新图文状态
   │      └── 若抛了 (openai.APIError, httpx.HTTPError, ValueError) 或返回 finish_reason == "error"：
   │             ├── has_images == False ─▶ 抛 UserFacingError / 原异常退出
   │             └── has_images == True  ─▶ 调 InspectImageTool.mark_delivery_failed(receipts)
   │                                        替换成纯文本错误回执 fallback 再重试 handler 一次
   │                                        若重试成功，同样把不可用状态写入 receipts 持久化
```

---

## 3. 核心类与函数逐一说明

1. **`_with_metadata(extra: dict[str, Any]) -> Token`**
   - **人话作用**：把 `chapterflow_vision_turn: True` 安全写入 LangChain 当前异步上下文的 `var_child_runnable_config` 里（并用 `try ... finally: reset(token)` 保证退出即恢复）。
   - **为什么不用 `request.model.with_config(...)`**：因为在 `create_agent` 内核的 `_get_bound_model` 里，会对 `request.model` 直接调用 `.bind_tools(...)`；一旦用 `.with_config()` 或 `.bind()` 包装过，它会变成没有 `.bind_tools()` 方法的 `RunnableBinding`，会立刻报 `AttributeError`。所以走 `request.model_settings` + `var_child_runnable_config` 才是 LangChain 1.5 原生正解。
2. **`InspectImageMiddleware.__init__(self, inspect_tool: InspectImageTool | None)`**
   - **输入**：注册在主工具箱里的 `InspectImageTool` 实例（或 `None`）。
3. **`awrap_model_call(self, request, handler)`**
   - **输入**：上游处理完折叠与网页摘要后的 `ModelRequest`。
   - **输出**：模型最终响应；如有新准备或降级后的图片状态回执 `receipts`，打包在 `ExtendedModelResponse(..., command=Command(update={"messages": receipts}))` 中覆盖更新同 `id` 的 `ToolMessage`（记住：只把可重放的文本 URL 状态写进 Checkpoint，永远不把几 MB 的 base64 像素块存进数据库）。

---

## 4. 编写过程中的小假设与工程决定

1. **只针对 `(openai.APIError, httpx.HTTPError, ValueError)` 与 `finish_reason == "error"` 触发纯文本回退重试，绝不吞掉 `RuntimeError` 或取消异常**：
   - 早期写成 `except Exception:` 时，测试里用 `RuntimeError("interrupted before model response")` 模拟进程意外崩溃也会被当成“图片投递失败”吞掉重发一遍模型请求！收窄异常范围后，既能兜住真实 HTTP/SDK/校验报错，又能让模拟崩溃或取消原样上抛断在正确位置。
2. **用 `try/finally` 自动清理 `var_child_runnable_config` 上下文**：保证即使看图轮出错退出，也不会污染同一事件循环里后续其他无关请求。

# 02. ChatModel 工厂与工具直连模型

## 1. 一句话定位与改动背景

这个模块把原来自己包装的一层 `LLMProvider` / `OpenAICompatProvider` 拆掉，统一换成 LangChain 标准的 `BaseChatOpenAI`（`BaseChatModel`），所有需要调用小模型辅助干活的工具（网页排版、搜图重写）也全部改为直连 `BaseChatModel`。

旧架构里 `OpenAICompatProvider` 只是在 `BaseChatOpenAI` 外面套了一层 `async def chat(...)`，结果却把整个项目锁死在旧式手写节点里，没法直接交给 `langchain.agents.create_agent` 使用。删掉这层包装后，主模型、子代理模型、工具内嵌小模型以及测试替身 `FakeChatModel` 全部遵循同一套 LangChain `Runnable` 契约。

---

## 2. 功能链路串联

```
Config (providers.deepseek / openrouter / defaults)
   │
   ▼ make_chat_model(config, ...)
chapterflow/providers/chat_model.py
   ├── 判断端点路由 (is_openrouter_endpoint / is_deepseek_endpoint)
   ├── 解析模型名称 (resolve_model_name: 剥离 openrouter/ 或 deepseek/)
   └── 构造标准 BaseChatOpenAI (保留 max_tokens，不退化成 ChatOpenAI)
          │
          ├──▶ AgentLoop / SubagentRunner ──▶ create_agent(model=...)
          ├──▶ WebFetchTool._arun() ──▶ markdown_layout(..., chat_model, ...)
          └──▶ ImageSearchTool._alternatives() ──▶ chat_model.bind(temperature=0, response_format=...).ainvoke(...)
```

---

## 3. 核心类与函数逐一说明

### 3.1 模型工厂：`chapterflow/providers/chat_model.py`（及 `providers/__init__.py`、`agent/factory.py`）

1. **`is_openrouter_endpoint(api_key: str | None, api_base: str | None) -> bool`**
   - **人话作用**：判断当前配置是不是在走 OpenRouter 转发。
   - **输入**：API Key 字符串与自定义 `api_base` URL。
   - **输出**：`True`（key 以 `sk-or-` 开头或 URL 含 `openrouter`）或 `False`。

2. **`is_deepseek_endpoint(api_base: str | None) -> bool`**
   - **人话作用**：判断当前是不是直连 DeepSeek 官方接口（`api.deepseek.com`），主要提供给后续 `InspectImageMiddleware` 判断看图时是否必须关掉 `thinking`。
   - **输入**：`api_base` URL。
   - **输出**：`hostname == "api.deepseek.com"` 时返回 `True`。

3. **`resolve_model_name(model: str, *, openrouter: bool) -> str`**
   - **人话作用**：把配置文件里沿用已久的 `"provider/model"` 风格名字翻译成目标接口真正认识的名字。
   - **输入**：原始模型名 `model`，以及 `openrouter` 开关。
   - **输出**：走 OpenRouter 时去掉 `openrouter/`（保留后面的 vendor 如 `anthropic/claude-sonnet-4.5`）；直连 DeepSeek 时去掉 `deepseek/` 变成裸名如 `deepseek-flash`。

4. **`make_chat_model(config: Config, *, model=None, max_tokens=None, temperature=None, max_retries=None) -> BaseChatOpenAI`**
   - **人话作用**：全项目构造模型客户端的唯一入口（`chapterflow/agent/factory.py` 也直接重导出它）。
   - **输入**：全局 `Config` 与可选的覆盖参数（如评测脚本传入 `max_retries=0`）。
   - **输出**：配置好 `SecretStr(api_key)`、`base_url`、`max_tokens`、`temperature` 的标准 `BaseChatOpenAI` 实例；若未配 API Key，抛出对用户友好的 `UserFacingValueError`。

---

### 3.2 工具直连改造：`web.py`、`public_fetch.py`、`image_search.py`

1. **`WebFetchTool.chat_model`（`chapterflow/agent/tools/web.py`）与 `markdown_layout(...)`（`chapterflow/agent/tools/public_fetch.py`）**
   - **人话作用**：公网直读拿到纯文本网页后，如果还不是 Markdown，调一下模型让它只输出「行号 → Markdown 标题/列表前缀」的 JSON 映射表来帮忙排版（绝不让模型改写正文）。
   - **改动前 → 改动后**：以前 `WebFetchTool` 存 `provider` + `model` 调 `provider.chat(...)`；现在字段改成 `chat_model: BaseChatModel | None`，在 `markdown_layout(text, chat_model, config, timeout_seconds)` 里直接用 `chat_model.bind(temperature=0, max_tokens=1024).ainvoke(...)`，并继续带 `agent_role: "web_markdown"` 的 Langfuse 元数据。
   - **输入/输出**：输入网页原文和 `chat_model`；输出插入前缀后的文本（任何异常或 `chat_model is None` 都安全退回原文 `text`）。

2. **`ImageSearchTool._alternatives(self, query: str, category: str, config: RunnableConfig) -> list[str]`（`chapterflow/agent/tools/image_search.py`）**
   - **人话作用**：Openverse 图库按原词搜不到图时，叫模型换两个 1–3 个英文单词的检索词重搜。
   - **改动前 → 改动后**：删掉 `_provider` + `_model`，构造函数收 `chat_model: BaseChatModel | None`，内部通过 `self._chat_model.bind(temperature=0, max_tokens=512, response_format={"type": "json_object"}).ainvoke(...)` 调用，同样保留 `agent_role: "image_query_rewrite"`。
   - **输入/输出**：输入原搜索词、图库分类与 `RunnableConfig`；输出最多两条合规英文短语列表，异常时记日志并返回 `[]`。

---

### 3.3 标准测试替身：`tests/fakes/chat_model.py`

1. **`FakeChatModel(BaseChatModel)` 与 `_BoundFakeChatModel`**
   - **人话作用**：以前所有测试都自己写一个假 `Provider` 类配 `chat()` 方法；现在全部统一用继承真实 `BaseChatModel` 的 `FakeChatModel`。
   - **输入**：`replies` 列表（可以放 `AIMessage`、异常对象如 `ValueError`，或接收 `call` 字典并返回结果的 `async/sync` 函数）、可选 `model_name`、`openai_api_base`。
   - **输出与核心行为**：支持 `.bind(...)` 与 `.bind_tools(...)`，并把每次实际发出的 `messages`、`tools`、`bound_kwargs` 和 `config`（若未显式传入则自动捕获 LangGraph `ensure_config()`）按调用顺序记进 `fake.calls`，方便断言 Prompt 前缀、元数据与思考模式参数。

---

## 4. 编写过程中的小假设与工程决定

1. **为什么坚持用 `BaseChatOpenAI` 而不是看似更常用的 `ChatOpenAI`**：`langchain_openai.ChatOpenAI` 会把 `max_tokens` 自动改写成 OpenAI 推理模型才用的 `max_completion_tokens`，而 DeepSeek 官方接口会静默忽略这个新字段。继续用 `BaseChatOpenAI` 是保留 DeepSeek token 上限控制的关键前提。
2. **以前 `OpenAICompatProvider.chat()` 会吃掉模型异常返回一个 `finish_reason="error"` 的 `AIMessage`，现在交给 `BaseChatOpenAI` 正常抛出异常**：因为只有把异常抛出来，LangChain 的自动重试、`InspectImageMiddleware` 的看图降级回退和前端任务失败态才能拿到真实错误类型；同时我们在 `InspectImageMiddleware` 里也额外兼容了测试里手动返回的 `finish_reason="error"`。
3. **评测脚本里原有的预算包装类改为 LangChain `AsyncCallbackHandler`**：`checks/book_eval/author.py`（`Budget`）、`checks/check_livingbook_loop_live.py`（`BudgetedModel`）、`checks/eval_livingbook_delivery.py`（`CallRecorder`）以前也包了一层 `.chat()`。本次改为挂载在 `make_chat_model(...).model_copy(update={"callbacks": [...]})` 上，既能不破坏 `BaseChatOpenAI` 类型与 `.bind_tools()`，又能精准拦截请求计数、记录耗时和 Token 用量。

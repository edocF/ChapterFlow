# DeepSeek 网页搜索与摘要

调研日期为 2026-12-11。接口能力与价格以 DeepSeek 官方文档为依据。

## 接口与限制

- **Search** 使用 `POST https://api.deepseek.com/v1/tools/search`，以 DeepSeek API Key 做 Bearer 鉴权，请求体为 JSON。`query` 必须包含 1–128 个 Unicode 字符且不能全是空白。`count` 允许 1–50，默认 10。`need_content` 默认为 `false`。接口还支持查询运算符（如 `site:`、`lang:`、`after:`）及可选的 `ori_question` 和 `localization`。 [Search 接口](https://api-docs.deepseek.com/api/search/) · [搜索与抓取指南](https://api-docs.deepseek.com/guides/search/)
- 每条搜索结果都有标题和来源 URL，以及与查询相关的 `snippet`（通常 100–200 字符，供展示）和 `summary`（通常 600–800 字符，供模型阅读）。另有 `rerank_score`（0–3）、`authority`（0–4，未知为 -1）、发布时间和站点信息。需要原文时可请求 `need_content: true`，网页不可用时 `content` 仍可能为空。独立 Search API 目前只支持文本搜索。 [Search 接口](https://api-docs.deepseek.com/api/search/) · [搜索与抓取指南](https://api-docs.deepseek.com/guides/search/)
- **Fetch** 使用 `POST https://api.deepseek.com/v1/tools/fetch`，接收 `{"url": "https://example.com/"}`。URL 允许 HTTP(S)、最多 8192 字符且不能包含用户名或密码。返回 `title` 和 Markdown `content`，可用于选定 URL 后核对原文。 [Fetch 接口](https://api-docs.deepseek.com/api/fetch/)
- Search 和 Fetch 各自按每 1,000 次成功且有内容的请求收取 0.75 美元，每个账户分别有 100 QPS 和 25 QPS 的限制，Fetch 另有域名限速。两个端点均可能返回 429，余额不足时返回 402。 [搜索与抓取指南](https://api-docs.deepseek.com/guides/search/) · [定价](https://api-docs.deepseek.com/quick_start/pricing/)
- **模型内置联网工具**由 `deepseek-flash` 在生成回答时调用 `deepseek_web_search` 或 `deepseek_read_url`，可按需要搜索、读链接并生成带引用的回答。模型决定是否调用，指定这两个工具为 `tool_choice` 会返回 400。内置搜索和抓取按模型 token 用量计费。 [联网工具指南](https://api-docs.deepseek.com/guides/web_tools/) · [定价](https://api-docs.deepseek.com/quick_start/pricing/)

## ChapterFlow 接入边界

- 用独立 Search API 接入现有 `web_search`，将 `snippet` 留给展示，将 `summary` 提供给模型做单条搜索结果的定向摘要。这样可以省掉搜索结果的额外逐页摘要调用，独立图搜和图库仍需要各自的搜索服务。 [现有搜索工具](../../chapterflow/agent/tools/search.py) · [Search 接口](https://api-docs.deepseek.com/api/search/)
- 深度研究仍需获取网页正文和汇总多条来源。当前取证逻辑读取搜索结果的 `content` 或 `web_fetch` 返回的正文，并核对摘录能否在该正文中找到。DeepSeek 的 `summary` 可以帮助筛选来源，取证应使用 `content` 或 Fetch 返回的正文。 [正文提取](../../chapterflow/research/retrieval.py) · [证据核验](../../chapterflow/research/verifier.py)

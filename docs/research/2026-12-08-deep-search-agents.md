# Deep Search Agent 市场调研与 ChapterFlow 选型

调研日期为 2026 年 12 月 8 日。范围覆盖可手动使用的研究产品、可接入的研究 API 和可自行编排的开源方案。能力依据官方文档和源码，价格为当日公开口径。本轮未调用厂商付费接口，实际中文覆盖、引用准确率、延迟和单章成本有待同题实测。

## 结论

ChapterFlow 适合把工作拆成两阶段。**Deep Search 交付可复用的证据包，Livingbook 用证据包做教学编排和章节生成。** 重排章节、换例子或调难度时复用证据，遇到缺项、冲突或过期信息时按具体问题补搜。

首轮以 **现有 Tavily Search + 只读子 Agent** 为基线，用 **Tavily Research** 测试沿用现有配置的托管方案，用 **Parallel Task API** 测试逐条证据交付。若评测暴露中文一手资料覆盖不足，加入阿里云百炼 Qwen Deep Research 做同题对照。这个顺序依据当前工程基础和 API 契约，具体效果由实测决定。

## 市场对比

| 候选 | 可接入的输出和控制 | 适用场景与取舍 |
| --- | --- | --- |
| **Tavily Research** | `output_schema` 约束结果结构，支持 SSE 或按 `request_id` 轮询。查询结果带 `content`、`sources` 和用量。`include_domains` 是来源偏好，`exclude_domains` 是硬排除。 | ChapterFlow 已有 Tavily 配置，可优先复用接入经验。公开 `sources` 示例为报告级来源列表，验收时要检查每条发现能否可靠关联来源与原文。 [创建任务](https://docs.tavily.com/documentation/api-reference/endpoint/research) · [查询结果](https://docs.tavily.com/documentation/api-reference/endpoint/research-get) |
| **Parallel Task API** | 异步任务可返回结构化 JSON。`basis` 为顶层字段及顶层数组各元素提供来源 URL、可用的原文摘录和置信度。 | 把 `findings` 设计为顶层数组，可把每条发现映射到证据包。仍应抽检 URL 与摘录能否支撑具体说法。 [Research Basis](https://docs.parallel.ai/task-api/guides/access-research-basis) · [处理档位](https://docs.parallel.ai/task-api/guides/choose-a-processor) |
| **Exa Deep Search / Agent API** | `/search` 的 `deep` / `deep-lite` 可迭代检索，使用 `outputSchema` 时返回字段级 `output.grounding`。更长任务可用异步 Agent，并读取 `output.structured` 与可用的 `output.grounding`。 | 适合做单个教学问题的定向补搜，或作为替换检索源的备选。适配时处理缺失字段和引用。 [Deep Search](https://exa.ai/docs/search/deep-search) · [Agent 结果](https://exa.ai/docs/reference/agent-api/get-a-run) |
| **Perplexity Agent API** | 官方迁移指引把 `sonar-deep-research` 对应到 `effort=high`。返回带编号的引用及独立 `search_results`，可用后台轮询和取消。JSON Schema 支持取决于所用模型。 | 适合试多轮网页研究或带引用的摘要。需把回答里的引用编号映射回来源，并验证所选档位与结构化输出的组合。 [迁移](https://docs.perplexity.ai/docs/agent-api/migrate-from-sonar/overview) · [档位](https://docs.perplexity.ai/docs/agent-api/effort) · [输出](https://docs.perplexity.ai/docs/agent-api/output-control) · [后台](https://docs.perplexity.ai/docs/agent-api/background-mode) |
| **Google Gemini Deep Research** | Interactions API 支持后台研究、流式进度和预览版 `collaborative_planning`，可先审查研究计划。该 Agent 当前无原生结构化输出。默认 Google Search grounding 对自动采集、保存和再处理有专门条款。 | 适合参考研究计划交互。若评估持久化证据库，需要先核对适用的数据使用条款与授权，或选择仅接入自有 File Search／MCP 的工具配置。 [Agent 文档](https://aistudio.google.com/docs/deep-research) · [Google Search grounding 条款](https://aistudio.google.com/docs/terms#use-restrictions2) |
| **OpenAI Responses API + Web Search** | 官方指南用支持网页搜索的推理模型执行研究。响应可含行内 URL 引用，也可用 `include` 返回搜索调用中查阅过的来源。`o3-deep-research` 和 `o4-mini-deep-research` 已于 2026 年 7 月 23 日下线。 | 适合自行定义研究任务与证据提取。须建立结论与来源的映射，并区分查阅过的页面和正文引用。 [Web Search](https://developers.openai.com/api/docs/guides/tools-web-search?api-mode=responses) · [下线记录](https://developers.openai.com/api/docs/deprecations) |
| **阿里云百炼 Qwen Deep Research** | 北京地域的 DashScope 流式接口。提供反问确认、研究规划、网络搜索、回答阶段。搜索过程有 `webSites`，成稿有 `references`，文档标注不支持原生结构化输出。 | 适合列入中文来源覆盖对照，需从流式事件和引用结果转成证据包。 [模型能力](https://help.aliyun.com/zh/model-studio/model-qwen-deep-research) · [API 参考](https://help.aliyun.com/zh/model-studio/qwen-deep-research-api) · [调用指南](https://help.aliyun.com/zh/model-studio/qwen-deep-research) |
| **LangChain Open Deep Research** | 开源实现先生成研究简报，由主管 Agent 分派并检查证据缺口，最后单独写报告。研究、压缩和最终撰写可配置模型。 | 可参考其并行研究、统一创作的工作流。ChapterFlow 已有只读子 Agent 和 Livingbook 创作链路，可在这些能力上做验证。 [源码](https://github.com/langchain-ai/open_deep_research) · [官方架构](https://www.langchain.com/blog/open-deep-research) |

**成品体验。** Perplexity Computer 可在同一个工作区把 Deep Research 结果接成报告、表格、幻灯片或网页，是与你想要的流程直接对应的产品。ChatGPT Deep Research 支持编辑研究计划、查看来源和导出 Markdown，方便把报告交给下一轮编排。Gemini Apps 支持先改研究计划，再把报告导出到 Docs。 [Perplexity 更新说明](https://www.perplexity.ai/changelog/deep-research-command-panel-forking-inline-actions-and-enterprise-controls) · [ChatGPT 帮助](https://help.openai.com/en/articles/10500283-deep-research-in-chatgpt) · [Gemini 帮助](https://support.google.com/gemini/answer/15719111?co=GENIE.Platform%3DDesktop)

**自编排参考。** Anthropic 公开了 Claude Research 先并行研究、再由专门 Agent 处理引用的架构。若希望沿用自有研究流程并增加中文检索来源，Kimi 联网搜索 Pro 支持站点与时间范围约束，返回结构化正文片段。 [Anthropic 架构](https://www.anthropic.com/research/multi-agent-research-system) · [Kimi OpenAPI](https://platform.kimi.com/docs/openapi.json)

## 价格口径

| 方案 | 官方计费口径 |
| --- | --- |
| Tavily Research | Mini 每次 4–110 credits，Pro 每次 15–250 credits。按量价为 USD 0.008／credit，折合 Mini USD 0.032–0.88、Pro USD 0.12–2.00。 [官方定价](https://docs.tavily.com/documentation/api-credits) |
| Parallel Task API | 所有处理档位合计横跨 USD 5–2,400／1,000 个成功任务，单次价格由选用档位决定。 [官方定价](https://docs.parallel.ai/getting-started/pricing) |
| Qwen Deep Research | 官方模型主线列价为每百万输入 token ¥54、每百万输出 token ¥163，快照版本另有价格。 [模型定价](https://help.aliyun.com/zh/model-studio/model-qwen-deep-research) |

评测应按一章的实际花费记录研究、补搜和生成三项支出，再计算每条经核验的有效发现花了多少。广告价格范围和厂商基准可以用于筛选试验对象，选型依据应来自同题实测。

## ChapterFlow 的阶段交付物

当前 `web_search` 使用 Tavily Search 的 `basic` 深度。`include_content` 可附带有长度限制的抽取正文。现有只读子 Agent 可使用注入的搜索工具并返回摘要。Livingbook 已有分文件章稿、组件和 `SourceList`，可以继续负责教学顺序、例子、交互组件和练习。 [搜索实现](../../chapterflow/agent/tools/search.py) · [只读子 Agent](../../chapterflow/agent/subagent.py) · [章稿格式](../../chapterflow/skills/livingbook/references/authoring.md)

Tavily 对 Search 输出的官方说明允许缓存和复用搜索结果，并保留衍生摘要及抽取的事实，也说明原始内容权利仍由使用方负责。这个说明直接适用于现有 Search 基线。 [Tavily 输出使用说明](https://help.tavily.com/articles/1612400809-storing-caching-retaining-output)

| 阶段 | 交付物 | 使用方式 |
| --- | --- | --- |
| **一、研究** | 研究范围与日期、一条条可独立引用的事实、各事实对应的来源 URL 和段落或可保存的短摘录、冲突与证据缺口。每条发现带稳定 ID。 | 研究结果与所选教学顺序解耦。用同一份证据包支持不同读者、不同章序和不同呈现方式。搜索摘要以线索身份保存，已打开且支撑结论的页面可作为引用证据。 |
| **二、编排与生成** | 先出章节提纲，逐节列学习目标、证据 ID、例子和练习。再生成现有章节组件与 `SourceList`。 | 同一证据包可以重排、改写和重生成。新增事实只补查对应问题，记录新的证据后再进入章稿。 |

讲「浏览器事件循环」时，研究阶段先记录「一项任务结束后，事件循环会处理微任务队列，之后浏览器可能更新渲染」，以及来源段落和适用范围。编排阶段可以把这个发现做成运行顺序预测题，或做成逐步执行的交互演示，两种版本都复用同一个证据 ID。 [MDN 的任务与微任务说明](https://developer.mozilla.org/en-US/docs/Web/API/HTML_DOM_API/Microtask_guide#tasks_vs._microtasks)

## 同题试验

1. 选三道代表性问题。用浏览器事件循环测技术一手资料，用近一年 Deep Search API 变动测时效，用中国公开统计指标及口径测中文一手资料。给各候选相同的研究范围、截至日和预期字段。
2. 固定同一套编排提示词和生成模型。逐条开链接核对，比较关键问题覆盖率、关键结论中原文确实支持的比例、一手来源比例、总耗时和实付费用。顺带记录结构化字段或引用索引缺失的情况。
3. 用同一份证据包再生成一个不同顺序或难度的章节。验收第二次生成能复用证据、保持事实与引用对应，并能把新出现的问题定位为定向补搜项。优先选择达到同一证据质量标准后，维护与总成本更低的方案。

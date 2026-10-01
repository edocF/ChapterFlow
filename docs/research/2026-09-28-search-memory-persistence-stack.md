# ChapterFlow：搜索、学习历史与数据沉淀方案调研

调研日期：2026-09-28

这份调研只处理四件事：ReAct 节点怎样搜索和阅读资料、怎样搜索图片、怎样读取学习历史并维护本章工作区，以及哪些数据应该长期保存。沙箱代码组件、页面 UI 和商业能力不在本次范围内。

资料只采用官方文档、官方仓库和官方服务说明。不同搜索服务没有一套公开、统一、可复现的中文质量与可用性横向测试，因此下文不会凭空排出“搜索质量第一名”。

## 先给结论

MVP 建议采用下面这套窄组合：

1. `search_content` 先接 Tavily，负责发现网页、论文、官方文档和时效内容。
2. `read_source` 先用 Tavily Extract；遇到动态网页、PDF 或抽取失败时，再用 Firecrawl Scrape 兜底。
3. `search_images` 优先接 Openverse 和 Wikimedia Commons；真实照片不足时补 Pexels。Brave Image Search 只做发现，不把结果直接当作“可使用图片”。
4. ReAct 的工作区先做成有权限边界的逻辑工作区，不需要一开始就租一台可执行代码的云沙箱。To-do、草稿索引和运行检查点放 PostgreSQL，临时网页正文和候选图片放带 TTL 的对象存储或临时文件区。
5. 学习历史使用 PostgreSQL + `pgvector` 做“关系过滤 + 关键词 / 语义检索”。Chapter Package、Map、Roadmap、用户状态、学习证据和真正用到的来源都要保存并版本化。
6. MVP 不上独立图数据库。Map 虽然长得像图，但 PostgreSQL 的节点表、边表和递归查询已经足够。等出现大量跨课程、深层多跳查询并经压测证明 PostgreSQL 是瓶颈，再评估 Neo4j 一类图数据库。

## 一、`search_content` 与 `read_source` 应该分成两个工具

这两个工具解决的不是同一件事。

`search_content` 的工作是找到候选来源，返回标题、URL、摘要、发布时间、来源类型和相关片段。它不能仅凭搜索摘要就宣布某个事实成立。

`read_source` 的工作是打开一个已经选中的 URL，获取干净正文、相关段落、页面元数据和抓取时间。章节里的关键事实和引用应该来自这一步，而不是只来自搜索结果页。

对 ReAct 暴露的是 ChapterFlow 自己的统一工具，不应直接暴露某个供应商的专有字段。这样后续换供应商时，不需要改 Agent 的提示词、To-do 逻辑和 Chapter Package。

### Tavily

Tavily 是面向 Agent 的托管搜索与抽取服务，搜索和正文抽取都能通过同一产品完成。Search API 可以返回 URL、相关片段、相关度分数、发布时间、请求 ID，也支持日期范围、站点包含 / 排除、`general` 与 `news` 主题。`basic`、`fast`、`advanced` 等深度在延迟、片段生成和用量之间做取舍。[Tavily Search 官方文档](https://docs.tavily.com/documentation/api-reference/endpoint/search)

对中文，官方 Search API 明确接受 `zh-cn` 等 ISO 语言代码，可以选择只提升对应语言结果，也可以开启严格语言过滤。官方同时建议查询文本与指定语言保持一致。[Tavily 语言参数](https://docs.tavily.com/documentation/api-reference/endpoint/search)

Extract API 可以读取一个或多个 URL。`advanced` 会进一步处理表格和嵌入内容，官方说明其成功率更高但延迟也可能更高；还可以返回页面中发现的图片。[Tavily Extract 官方文档](https://docs.tavily.com/documentation/api-reference/endpoint/extract)

用量采用 credit：基础搜索通常为 1 credit，高级搜索为 2 credits；官方当前列出的免费层是每月 1,000 credits，按量付费是每 credit 0.008 美元。这个价格只代表 2026-09-28 查询时的官方页面，实施时仍需重新确认。[Tavily Credits & Pricing](https://docs.tavily.com/documentation/api-credits)

工程判断：Tavily 最适合做 MVP 的默认入口，因为一个 SDK 就能覆盖搜索和阅读，中文又有明确的语言参数。它给出的来源 URL 足以让 ChapterFlow 自己建立引用关系，但它返回的片段、分数和可选生成答案仍然只是检索辅助，不能代替 ChapterFlow 对来源类型与关键事实的判断。

### Exa

Exa 把 Search 与 Contents 分开。Search 支持域名包含 / 排除、发布时间范围、抓取时间范围、搜索类型和内容选项；Contents 可以为指定 URL 返回全文、查询相关 highlights、摘要及每个 URL 的抓取状态。它还支持以 `maxAgeHours` 控制对缓存内容新鲜度的要求。[Exa Search](https://exa.ai/docs/reference/search)、[Exa Contents](https://exa.ai/docs/reference/get-contents)

Exa 的正式价格页当前列出：Search 基础价格为每 1,000 次 7 美元，Contents 的正文、highlights、summary 分别按内容类型计费，每 1,000 页 1 美元；更深搜索另行计费。价格和套餐会变化，接入前需重新核对。[Exa Pricing](https://exa.ai/pricing)

工程判断：Exa 很适合“先做语义发现，再只取与问题相关的 highlights”这种 Agent 用法，也适合论文、公司、人物等有明确检索类别的任务。但官方文档没有给出中文检索质量承诺或与 Tavily / Brave 的统一横向测试，所以不能仅凭产品定位断言它的中文效果更好或更差。MVP 不需要同时付费接入 Tavily 与 Exa；可以把 Exa 留作后续 A/B 候选。

### Firecrawl

Firecrawl 同时提供 Search、Scrape、Crawl、Map 和结构化 Extract。Scrape 能把网页、PDF、DOCX 等转换为 Markdown，也能返回 HTML、链接、截图或按 JSON Schema 抽取的结构化数据；响应中包含标题、语言、源 URL、页面状态码等元数据。[Firecrawl Scrape](https://docs.firecrawl.dev/features/scrape)

它的用量按 credit 计算：官方目前说明 Scrape 基础读取为每页 1 credit，Search 每 10 个结果 2 credits；PDF 按页以及高级抽取会额外计费。免费层和各套餐的月度额度、并发限制也列在官方 billing 文档中。[Firecrawl Billing](https://github.com/firecrawl/firecrawl-docs/blob/main/billing.mdx)

Firecrawl 本身开源，主仓库采用 AGPL-3.0，并提供托管服务和自托管方案。不过官方自托管说明也明确列出了 API、worker、Playwright、Redis、RabbitMQ、PostgreSQL 等组件，并提醒使用者自行负责认证、TLS、容量、持久化、备份和升级。因此，“能自托管”不等于“对 MVP 更省事”。[Firecrawl 官方仓库](https://github.com/firecrawl/firecrawl)、[Firecrawl 自托管说明](https://github.com/firecrawl/firecrawl/blob/main/SELF_HOST.md)

工程判断：Firecrawl 更适合作为 `read_source` 的强力兜底，尤其是动态页面、PDF、需要浏览器渲染或 Tavily Extract 失败的页面。第一版没有必要让所有普通搜索都经过 Firecrawl，更没有必要先自托管整套系统。

### Brave Search

Brave 提供独立的 Web、News、Images 与面向模型的 LLM Context API。Web Search 有语言、地区、时间范围、站点查询和额外片段；LLM Context 可以按 token、URL 数和片段数限制预抽取上下文，并返回来源元数据。[Brave Web Search](https://api-dashboard.search.brave.com/app/documentation/web-search)、[Brave LLM Context](https://api-dashboard.search.brave.com/documentation/services/llm-context)

Brave 当前公开价格中，Search 为每 1,000 次 5 美元并有每月 5 美元 credit；官方页面列出的容量是 50 requests/s。[Brave Pricing](https://api-dashboard.search.brave.com/app/plans)

这里有一个对 ChapterFlow 很重要的限制：Brave 官方帮助页写明，默认情况下不得保留从 Brave Search API 收到的数据；若需要存储结果或训练模型，应联系其团队协商。由于 ChapterFlow 需要长期保留被引用来源的元数据与章节引用链，不能在没有进一步合同确认的情况下把 Brave 返回结果直接沉淀为持久数据。[Brave Search API Help](https://api-dashboard.search.brave.com/documentation/resources/help-feedback)

工程判断：Brave 的独立搜索索引和时效过滤很有吸引力，但数据保留条款与 ChapterFlow 的长期引用需求存在直接冲突。它可以作为临时检索或对照来源，不适合在未解决授权条款前成为 MVP 的唯一搜索底座。

### Jina Reader

Jina Reader 的 `r.jina.ai` 可以把给定 URL 转成适合模型读取的文本，`s.jina.ai` 可以进行搜索并返回模型友好的内容。官方价格页按输出 token 或每次搜索的固定 token 起步量计费，并列出了不同套餐的 RPM。[Jina Reader 官方说明](https://jina.ai/reader/)

工程判断：Jina 更像一个轻量 `read_source` 备选，而不是 ChapterFlow 首版再增加的一整套搜索依赖。若 Tavily Extract 与 Firecrawl 已经覆盖读取，不必同时接入。

### 搜索能力的实际稳定性怎么判断

官方资料只能证明接口、参数、计费和厂商自己公布的能力，不能证明某个服务在 ChapterFlow 的所有主题、中文来源和网站上都更准确。

在正式锁定供应商前，应准备一组小型验收集，而不是继续看营销页。建议选 30 至 50 个查询，覆盖：中文概念学习、英文官方文档、论文、近期新闻、PDF、动态网页和有争议主题。每个查询检查：能否找到权威来源、发布时间是否正确、正文读取是否完整、引用 URL 是否稳定、中文乱码与段落切分是否正常、失败能否由备用读取器恢复。

这不是扩大 MVP，而是避免把核心搜索能力押在无法验证的印象上。

## 二、`search_images` 的候选方案

图片搜索需要同时回答两个问题：图片和本章是否匹配，以及 ChapterFlow 是否有权展示它。通用网页图片搜索通常只解决第一个问题。

### Openverse

Openverse 是 WordPress 项目维护的开放许可媒体搜索引擎。其数据模型包含 license、license version、creator、provider、source、原始媒体 URL、缩略图等字段，适合把授权与署名信息带回 Chapter Package。[Openverse 官方仓库](https://github.com/WordPress/openverse)、[Openverse API 媒体字段](https://github.com/WordPress/openverse/blob/main/documentation/meta/media_properties/api.md)

但 Openverse 的条款也明确说明：它聚合第三方托管的开放许可内容，不验证每条许可声明，最终使用者仍需自行确认使用权并遵守署名要求。[Openverse Terms of Service](https://github.com/WordPress/openverse/blob/main/documentation/terms_of_service.md)

效果范围：很适合历史图片、艺术作品、公共领域图片、照片和部分图解。它的重点是开放许可媒体，不是专门的教学图解库，因此不能保证每个抽象概念都有高质量示意图。

另一个现实限制是非英文检索。Openverse 的官方搜索算法说明当前索引使用英文分析器，不能正确索引所有非英文内容。因此 ChapterFlow 可以先把中文图片意图扩写成中英文两组关键词，用英文查询 Openverse，再由模型依据图片描述与来源页判断是否符合本章。[Openverse Search Algorithm](https://docs.openverse.org/api/reference/search_algorithm.html)

### Wikimedia Commons

Wikimedia Commons 的 MediaWiki API 可以搜索文件，并通过 `imageinfo` 获取 URL、尺寸、时间戳和 `extmetadata`；CommonsMetadata 会提供 ImageDescription、Artist、Credit 等字段。需要注意，`extmetadata` 是较昂贵的查询，官方建议只对少量已筛选结果调用。[MediaWiki Imageinfo API](https://www.mediawiki.org/wiki/API:Imageinfo)、[CommonsMetadata](https://www.mediawiki.org/wiki/Extension:CommonsMetadata/en)

Commons 只接受自由内容，但每个文件仍可能采用不同许可证。官方复用指南要求查看文件描述页，按对应 CC BY、CC BY-SA 或公共领域规则署名、链接许可证，并在修改时遵守相应条件。[Wikimedia Commons 复用指南](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia/licenses)

效果范围：历史、科学、地理、人物、艺术、公共机构图像和已有知识图解通常比图库类服务更丰富；元数据也更适合形成可审计引用。缺点是 API 拼装比 Pexels 复杂，描述和作者字段可能含 HTML，需要清洗。

### Unsplash

Unsplash 提供正式 JSON API、关键词搜索、方向过滤、动态尺寸和摄影师信息。Demo 默认 50 requests/hour，获批 production 后官方文档列为 1,000 requests/hour。[Unsplash API](https://unsplash.com/documentation)

它的 API 有严格使用方式：必须直接使用 API 返回的图片 URL 进行 hotlink；展示时必须标注 Unsplash 与摄影师并链接摄影师资料页，发生下载类行为还需要调用下载跟踪端点。[Unsplash API Terms](https://unsplash.com/api-terms)、[Unsplash Attribution Guideline](https://help.unsplash.com/en/articles/2511315-guideline-attribution)

效果范围：高质量现实照片很好，但流程图、机制图、数学图、结构示意图等教学图解不是它的强项。由于 hotlink 和跟踪要求，它也不适合被统一下载后存入 ChapterFlow 对象存储。

### Pexels

Pexels 提供照片和视频的 REST JSON API，结果包含摄影师、资料页、图片尺寸与多个分辨率 URL；照片搜索支持方向、尺寸、颜色与 `zh-CN`、`zh-TW` 等 locale。官方默认限制为每小时 200 次、每月 20,000 次，满足署名与审核要求后可申请更高额度。[Pexels API](https://www.pexels.com/api/documentation/)

Pexels 要求应用突出显示 Pexels 链接，并建议尽可能署名摄影师。它同样适合现实照片和情境配图，不适合承担抽象教学图解的主要来源。

### Brave Image Search

Brave Image Search 可以从全网索引中一次返回最多 200 张图片，并提供图片 URL、缩略图、来源页、尺寸、标题、描述和 publisher；也支持地区、语言和严格安全过滤。[Brave Image Search](https://api-dashboard.search.brave.com/app/documentation/image-search)

但其返回结构没有承诺提供可直接使用的许可证或标准署名信息，官方还明确提醒使用者注意版权与许可。因此它适合“发现哪里可能有图”，不适合让 Agent 搜到后直接嵌入章节。再加上前述 API 数据保留限制，MVP 不应把它作为图片资产主库。

### 不应再选择的旧方案

微软已于 2025-08-11 完全停用 Bing Search APIs，包含过去常用的 Bing Image Search API，不能作为 2026 年新项目的候选。[Microsoft 官方退役公告](https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement)

Google Custom Search JSON API 虽能返回网页和图片 JSON，但已经不接受新客户；现有客户也必须在 2027-01-01 前迁移。因此不应把它加入 ChapterFlow 的新架构。[Google Custom Search JSON API](https://developers.google.com/custom-search/v1/overview)

### 图片搜索的 MVP 路由

ReAct 不应该只传一个模糊 query。它还应给出图片意图，例如 `diagram`、`historical`、`photo`、`map`、`artwork`，以及是否允许改编、是否需要商业可用。

推荐路由如下：

1. 历史图、科学图、地图、艺术和人物资料：先查 Wikimedia Commons，再查 Openverse。
2. 现实场景、人物活动和环境照片：先查 Openverse，不足时补 Pexels。
3. 找不到合适内容时，返回“没有找到授权明确且有教学价值的图片”，而不是降级到随便抓一张网页图片。
4. 被选中的图片必须保留原始页、作者、许可证、许可证版本、署名文本、检索时间和是否经过修改。

## 三、ReAct 工作区与 Learning History

### 不要把“工作区”与“代码执行沙箱”混为一谈

当前 ReAct 只需要存 To-do、候选资料、阅读笔记、章节草稿和检查结果。它还不需要运行用户或模型生成的任意代码，因此第一版不必引入 E2B / 容器一类真正的执行沙箱。

MVP 可以先提供一个逻辑工作区：每次章节生成都有独立 `run_id` 和路径 / namespace，Agent 只能通过受控工具读写本次运行的数据，不能看到宿主机其他文件，也不能读其他用户的工作区。

建议给 ReAct 的本章工作工具只保留这些：

- `todo_list`：列出本章任务与状态。
- `todo_upsert`：新增或更新任务、完成条件和阻塞原因。
- `workspace_list`：查看本次运行已有的资料、笔记和草稿。
- `workspace_read`：按 ID 读取一个暂存资源。
- `workspace_write_note`：保存来源笔记、提纲、检查结果或局部草稿。
- `workspace_delete`：删除不再需要的暂存项。
- `pin_source`：把真正被章节使用的来源从临时资源提升为持久来源记录。

To-do 不是 Roadmap。To-do 只描述“这一章还缺哪些工作”，Roadmap 描述“用户到最终目标还要怎么学”。

### 运行检查点

为了处理中断、网络错误和用户暂时离开，Graph 仍需要 checkpoint。若以后采用 LangGraph，其官方区分也正好吻合这里的需求：checkpointer 保存一个 thread 内的短期状态，store 保存跨 thread 的长期记忆；生产环境提供 PostgreSQL checkpointer。[LangGraph Persistence](https://langchain-ai.github.io/langgraphjs/how-tos/persistence-postgres/)、[LangGraph Checkpoint Reference](https://langchain-ai.github.io/langgraph/reference/checkpoints/)

这个能力不代表必须选 LangGraph，只说明数据边界应该这样定：运行到哪一步、当前 To-do、已完成工具调用属于可恢复的运行状态；用户掌握情况、章节、Map 与证据属于产品长期状态。

### `search_learning_history`

Learning History 不应该是一堆完整对话，也不应该每章把过去所有内容塞给模型。

后端需要把可检索对象切成较小、带明确来源的记录，例如：

- 已发布章节的摘要和 Handoff；
- 章节中的概念块与例子；
- 用户的一次原始回答；
- 对该回答的评分、错误类型和置信度；
- 用户明确提出的长期偏好与一次性要求；
- Map 节点与 Roadmap 节点的历史版本。

`search_learning_history` 应先用 `user_id`、`learning_session_id`、记录类型、Map 节点和时间范围做强过滤，再在剩余内容中做关键词与向量混合检索。返回的是小段内容、记录类型、发生时间、关联章节 / 节点、原始记录 ID 和为什么命中，而不是直接返回整本历史。

当 ReAct 需要核对某个具体答案或上一章原文时，再调用 `read_learning_history(record_id)` 读取精确记录。这样可以保持上下文小，也能追溯 Agent 的判断来自哪条真实证据。

PostgreSQL 自带全文检索与相关度排序；`pgvector` 支持向量相似度、HNSW / IVFFlat 索引，并明确建议与 PostgreSQL 全文检索组合做 hybrid search。[PostgreSQL Full Text Search](https://www.postgresql.org/docs/current/textsearch-intro.html)、[pgvector 官方仓库](https://github.com/pgvector/pgvector)

对于中文，不应只依赖 PostgreSQL 默认的词法配置。MVP 可以先以“结构化过滤 + 多语言 embedding 语义召回 + 关键术语精确匹配”为主，再用真实中文历史数据决定是否增加专门的中文分词扩展。这里的 embedding 是可重建索引，不是事实的唯一副本。

## 四、哪些数据应该长期保存

这里的“长期保存”都受用户删除学习任务 / 账号以及产品数据保留政策约束，不代表违背用户请求永久保留。

### 必须长期且版本化保存

**Chapter Package 必须完整保存。** 它是用户实际学过什么的事实记录，也是后续重新渲染、复查评价、解释下一章决策和处理内容投诉的基础。已发布版本应不可覆盖；修订时生成新版本，并记录由哪一版 Map、Roadmap、用户状态和 Agent / prompt 生成。

以下内容同样需要版本化：

- 学习目标及其变更；
- Map 的节点、边与每次调整理由；
- Roadmap 的版本与本章选点理由；
- 用户状态快照；
- Chapter Summary 与 Chapter Handoff；
- 每次已发布 Chapter Package；
- 内容和评估所使用的模型 / prompt / schema 版本。

### 必须长期、按事件追加保存

学习证据不应只保存“最终掌握度 0.7”。需要保留产生结论的事实：原始回答、选择结果、提示使用、重试、信心程度、用户文字反馈、评分 rubric、评估结果、评估器版本和关联 Map 节点。

当前用户状态可以覆盖更新，但证据事件应追加而不是原地改写。这样状态判断错了时才能重算，也能解释为什么下一章发生调整。

### 来源需要保存到什么程度

真正被章节使用的来源需要长期保存：canonical URL、标题、作者 / 发布者、发布日期、检索时间、来源类型、被使用的短摘录、内容 hash、关联的章节 block 与 claim。图片还要保存作者、许可证、版本、原始文件页、署名文本和修改情况。

通常不要永久复制第三方网页全文。一方面没有必要，另一方面不同搜索 API 和网页本身有保留 / 版权限制。全文只在生成阶段暂存；章节长期保存的是引用所需元数据和实际使用的小段证据。若来源后来改变，可由 URL、检索时间和 hash 说明当时使用的是哪个版本，但 ChapterFlow 不应把互联网全文做成自己的永久镜像。

### 按 TTL 暂存

以下内容建议设置 TTL：

- 未采用的搜索结果与搜索响应：24 小时；若供应商条款要求更短或禁止保存，按其条款执行。
- 抓取后的网页全文、PDF 临时解析文本、候选图片缩略图：24 小时至 7 天。
- 失败草稿、中间提纲、自检报告和工具原始输出：本章发布后 7 天。
- ReAct 工作区：运行中保留；成功发布后 7 天清理；失败或中断可保留 7 天用于恢复。
- Graph 细粒度 checkpoint：当前章节运行中保留，发布后压缩；只长期保留关键边界 checkpoint，不永久保存每一次模型思考与每一轮工具回显。
- 调试日志：建议 30 天，且应剔除不必要的用户原文与第三方全文。

S3 兼容对象存储普遍可以通过 lifecycle rule 自动过期对象。AWS 官方文档也把短期日志和临时文档作为典型过期场景，并支持按天删除。[Amazon S3 Lifecycle](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lifecycle-mgmt.html)

### 可重建、可以删除

- embedding；
- 全文检索索引；
- 缩略图缓存；
- rerank 分数；
- 从 Chapter Package 派生的纯展示 HTML；
- 未采用的候选资源。

这些都不是事实的唯一副本。只要原始记录仍在，就可以更换模型或索引后重新生成。

## 五、是否应该使用图数据库

现在不应该。

Map 确实是图形结构：知识点是节点，前置、包含、补救、验证等是边。但“数据像图”不自动等于“必须使用图数据库”。MVP 的主要查询都限定在一个用户的一条学习任务内：当前节点的前置是什么、哪些节点未掌握、下一步有哪些候选、这个证据关联哪个节点。这些关系规模小、路径浅，并且还要频繁和用户、章节、证据、版本、权限做事务查询。

PostgreSQL 可以用 `learning_nodes` 和 `learning_edges` 两张关系表保存 Map，用外键保证一致性；递归 CTE 可以处理层级与树形遍历。PostgreSQL 官方文档明确把 recursive query 用于层级或树结构数据。[PostgreSQL Recursive Queries](https://www.postgresql.org/docs/current/queries-with.html)

Chapter Package、rubric、状态快照这类结构经常演化的数据可以放 `jsonb`。PostgreSQL 官方说明 `jsonb` 会验证 JSON、处理时不必反复解析并支持索引，同时也提醒不要把需要独立更新的大对象全部塞进同一行。[PostgreSQL JSON Types](https://www.postgresql.org/docs/current/datatype-json.html)

独立图数据库只有在下面情况真实出现后才值得重新评估：

- 多个用户与课程共享一张非常大的知识图谱；
- 核心产品查询变成跨很多层的路径发现、相似路径推荐或图算法；
- 关系数量和多跳查询已经让 PostgreSQL 方案在真实压测中成为瓶颈；
- 团队愿意承担第二套数据库的一致性、备份、权限与运维成本。

Neo4j 的官方说明显示，其优势正是在节点、关系和深度 / 广度 traversal 成为一等查询对象时。[Neo4j Graph Database Concepts](https://neo4j.com/docs/getting-started/graph-database/)

在这些条件出现前，单独引入图数据库只会让一次章节更新跨两套数据库提交，增加同步失败与运维面，并不会让 Agent 更“智能”。

## 六、MVP 的最终工具边界

ReAct 节点先拥有下面七组工具就够了：

1. `search_content`：默认 Tavily Search，输入查询、语言、时效、来源偏好和结果数，返回统一候选来源。
2. `read_source`：默认 Tavily Extract，Firecrawl Scrape 兜底，返回清洗正文、相关片段、页面元数据和抓取时间。
3. `search_images`：按图片意图路由 Openverse、Wikimedia Commons 和 Pexels，返回图片预览与授权 / 署名元数据。
4. `search_learning_history`：按用户、学习任务、Map 节点、记录类型和时间过滤后做混合检索。
5. `read_learning_history`：读取一条已知历史记录的完整内容。
6. `todo_list` / `todo_upsert`：管理本章工作，不修改 Roadmap。
7. `workspace_list` / `workspace_read` / `workspace_write_note` / `pin_source`：管理临时资料，并只把实际采用的来源提升为长期记录。

这个版本不需要：独立图数据库、通用云代码沙箱、网页全文永久库、Bing / Google 旧搜索 API，或四家通用搜索供应商同时在线。

## 七、需要在实现前做的唯一小实验

用同一批 30 至 50 个中英文查询，对 Tavily Search + Extract 做一次验收；对 Extract 失败的 URL 用 Firecrawl 重试。记录召回到的权威来源、正文完整度、中文质量、延迟、单章平均调用数和成本。

如果结果满足章节生成，就按上述 MVP 组合实施；如果“搜索发现”明显不够，再用同一批查询替换成 Exa 或 Brave 做对照。这样换供应商是基于 ChapterFlow 自己的数据，而不是基于宣传文案。

## 主要官方来源

- [Tavily Search / Extract / Pricing](https://docs.tavily.com/documentation/api-reference/endpoint/search)
- [Exa Search / Contents / Pricing](https://exa.ai/docs/reference/search)
- [Firecrawl Scrape / Billing / Self-host](https://docs.firecrawl.dev/features/scrape)
- [Brave Web Search / LLM Context / Image Search / API Help](https://api-dashboard.search.brave.com/app/documentation/web-search)
- [Openverse 官方仓库、媒体字段与条款](https://github.com/WordPress/openverse)
- [Wikimedia Commons Imageinfo 与复用说明](https://www.mediawiki.org/wiki/API:Imageinfo)
- [Unsplash API 与 API Terms](https://unsplash.com/documentation)
- [Pexels API](https://www.pexels.com/api/documentation/)
- [PostgreSQL JSON、全文检索、递归查询](https://www.postgresql.org/docs/current/datatype-json.html)
- [pgvector 官方仓库](https://github.com/pgvector/pgvector)
- [Amazon S3 Lifecycle](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lifecycle-mgmt.html)
- [Neo4j Graph Database Concepts](https://neo4j.com/docs/getting-started/graph-database/)

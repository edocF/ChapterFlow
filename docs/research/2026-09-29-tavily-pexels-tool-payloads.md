# Tavily 与 Pexels 工具返回格式调研

> 调研日期：2026-09-29  
> 范围：仅使用 Tavily 与 Pexels 官方文档、官方 OpenAPI 规范。  
> 目的：为 ChapterFlow 的 `search_content`、可选 `read_source` 与 `search_images` 工具确定输入、输出和职责边界。

## 先给结论

Tavily Search 返回的是 JSON。默认每条搜索结果包含标题、网页 URL、相关文本片段和相关度，不是网页 HTML，也不是文件。开启 `include_raw_content` 后，Tavily 会把清洗后的网页正文作为字符串放进 JSON；这个字符串可以是 Markdown 或纯文本，仍然不是一个 `.md` 文件。

Tavily Extract 也返回 JSON。它接收一个或多个已知 URL，把抽取后的正文作为 `raw_content` 字符串返回。默认格式是 Markdown，也可以要求纯文本。它比 Search 更适合在 Agent 选中来源后“真正读正文”。

Pexels Photo Search 返回 JSON 图片元数据和多种尺寸的图片 URL，不返回图片二进制文件。`url` 是 Pexels 图片详情页，真正用于展示图片的是 `src.original`、`src.large`、`src.landscape` 等 URL。

三者都不能直接“转化为文件”。如果 ChapterFlow 希望把正文保存为 `.md`，或者把正式采用的图片保存到对象存储，需要由我们自己的工作区或资源服务完成。

## Tavily Search：官方事实

官方接口为 `POST https://api.tavily.com/search`，请求和响应都是 JSON。

### 请求参数

`query` 是唯一必填项，是要执行的搜索查询。

与检索范围和质量有关的参数：

- `search_depth`：默认 `basic`，可选 `advanced`、`basic`、`fast`、`ultra-fast`。
  - `advanced` 强调相关性，延迟更高，消耗 2 个 credit。
  - `basic`、`fast`、`ultra-fast` 消耗 1 个 credit。
  - `advanced`、`basic`、`fast` 的 `results[].content` 由多个相关片段组成。
  - `ultra-fast` 每个 URL 返回一个 NLP 摘要。
- `chunks_per_source`：默认 3，范围 1 到 3。每个片段最多 500 个字符，只对 `advanced`、`basic`、`fast` 有效。
- `max_results`：默认 10，范围 0 到 20。
- `topic`：默认 `general`，还可选 `news`、`finance`。
- `include_domains`：只纳入或优先指定域名，最多 300 个。
- `exclude_domains`：排除指定域名，最多 150 个。
- `include_domains_mode`：`restrict` 表示严格限制在 `include_domains`；`prefer` 表示优先这些域名，但仍允许其他网页出现。
- `country`：只在 `general` topic 下可用，用于提升指定国家来源的排名，并非严格过滤。
- `language`：接受 ISO 639-1 代码或英文语言名。默认只提升匹配语言的排名。
- `filter_by_language`：默认 `false`。设为 `true` 时严格移除不匹配 `language` 的结果；没有同时提供 `language` 会报 400。
- `exact_match`：默认 `false`。用于要求查询中被引号包裹的短语精确出现。
- `safe_search`：默认 `false`。官方说明它不支持 `fast` 和 `ultra-fast`。

与时间有关的参数：

- `time_range`：可选 `day`、`week`、`month`、`year` 及缩写。
- `start_date`、`end_date`：格式为 `YYYY-MM-DD`。
- `include_published_date`：默认 `false`，为结果增加 Tavily 估算的发布时间或最后更新时间；`news` 会自动开启。
- `filter_by_published_date`：默认 `false`。开启后会删除时间窗外的结果，也会删除无法识别日期的结果。

与附加返回内容有关的参数：

- `include_answer`：默认 `false`。`true` 或 `basic` 返回简短的 LLM 生成答案，`advanced` 返回更详细的答案。
- `include_raw_content`：默认 `false`。
  - `true` 或 `markdown`：在每个结果的 `raw_content` 中返回 Markdown 字符串。
  - `text`：返回纯文本字符串，官方提示可能增加延迟。
- `include_images`：默认 `false`。开启后同时返回顶层的查询相关图片，以及每个搜索结果网页中抽取的图片。
- `include_image_descriptions`：默认 `false`。只有开启 `include_images` 时才有意义，为图片增加描述文本。
- `include_favicon`：默认 `false`。
- `include_usage`：默认 `false`，开启后返回 credit 用量。
- `auto_parameters`：默认 `false`。开启后 Tavily 可以自动选择部分参数，但 `include_answer`、`include_raw_content` 和 `max_results` 仍必须手动指定。它可能自动把 `search_depth` 调成 `advanced`，从而按 2 credits 计费。

### 默认返回到底是什么

默认情况下，`results` 是按相关度排序的搜索结果数组。每条结果的主要字段是：

- `title`：页面标题。
- `url`：页面 URL。
- `content`：与查询相关的短文本片段；不是完整网页。
- `score`：相关度分数。
- `id`：Tavily 为该结果给出的唯一标识。

响应还包含：

- `query`：实际执行的查询。
- `images`：没有开启图片时通常为空数组。
- `response_time`：请求耗时。
- `request_id`：可用于排查问题的请求 ID。

下列内容是条件返回：

- `answer`：只在请求 `include_answer` 时有实际内容。
- `raw_content`：只在请求 `include_raw_content` 时有正文内容。
- `published_date`：只在请求日期字段或使用 `news` 时返回；无法判断日期时可为 `null`。
- `favicon`：只在请求时返回。
- 每条结果内的 `images`：只在请求图片时返回。
- `usage`：只在请求用量时返回。
- `auto_parameters`：只在开启自动参数时返回。

### 它返回文本、HTML、全文，还是文件

默认的 `content` 是相关文本片段，而不是 HTML，也不是全文。

`include_raw_content=true` 或 `markdown` 会返回清洗后的网页内容，但交付形式是 JSON 字段中的 Markdown 字符串；`text` 会返回纯文本字符串。虽然官方描述里使用了“cleaned and parsed HTML content”这个表述，但接口并不把原始 HTML DOM 或 `.html` 文件交给调用方。

Tavily Search 没有返回文件的模式。如果需要文件，ChapterFlow 可以把 `raw_content` 字符串写入自己的工作区，例如保存成 `sources/{source_id}.md`；这是 ChapterFlow 的行为，不是 Tavily API 的能力。

### `include_images` 是否能代替 Pexels

不能完全代替。Tavily 返回的是查询相关图片 URL和网页内抽取到的图片 URL；它的官方 Search schema 没有提供摄影师、Pexels 页面、统一多尺寸版本等 Pexels 字段，也没有在该返回结构中提供明确的授权信息。

因此 Tavily 图片更适合帮助 Agent 理解网页内容或发现候选图，不适合作为 ChapterFlow MVP 的正式图库接口。正式的图片搜索仍建议使用 Pexels。

官方来源：

- [Tavily Search API 文档](https://docs.tavily.com/documentation/api-reference/endpoint/search)
- [Tavily 官方 OpenAPI：Search schema](https://docs.tavily.com/documentation/api-reference/openapi.json)

## Tavily Extract：官方事实

官方接口为 `POST https://api.tavily.com/extract`。它用于已知 URL 的正文抽取，一次请求可以处理单个 URL，也可以批量处理 1 到 20 个 URL。

### 请求参数

- `urls`：必填。可以是一个 URL 字符串，也可以是 1 到 20 个 URL 的数组。
- `query`：可选。提供后，Tavily 会按这个意图对网页片段重排，不再返回完整正文，而是返回最相关的若干片段。
- `chunks_per_source`：默认 3，范围 1 到 5。只有提供 `query` 时生效；每个片段最多 500 字符，以 `[...]` 连接。
- `extract_depth`：默认 `basic`，可选 `basic`、`advanced`。`advanced` 会提取更多数据，包括表格和嵌入内容，成功率更高但延迟和 cost 也更高。
- `include_images`：默认 `false`。开启后为每个成功结果增加从页面抽取的图片 URL 列表。
- `include_favicon`：默认 `false`。
- `format`：默认 `markdown`，也可选 `text`。
- `timeout`：可选，范围 1 到 60 秒。未设置时，`basic` 默认超时为 10 秒，`advanced` 为 30 秒。
- `include_usage`：默认 `false`。

### 返回内容

HTTP 200 响应是 JSON，主要包含：

- `results`：成功抽取的结果。
  - `url`：原 URL。
  - `raw_content`：抽取后的正文字符串。
  - `images`：只有开启 `include_images` 时才有，内容是图片 URL 字符串数组。
  - `favicon`：只有开启时才有。
- `failed_results`：无法处理的 URL。
  - `url`：失败 URL。
  - `error`：失败原因。
- `response_time`：请求耗时。
- `request_id`：请求 ID。
- `usage`：请求时才返回的 credit 信息。

`raw_content` 的具体含义取决于请求：

- 没有提供 `query`：返回页面抽取到的完整正文。
- 提供 `query`：返回按相关度选出的若干片段，并用 `[...]` 连接。
- `format=markdown`：正文字符串为 Markdown，这是默认行为。
- `format=text`：正文字符串为纯文本。

Extract 的批量结果顺序不保证与输入 URL 顺序一致。即使 HTTP 状态为 200，也可能部分失败，甚至 `results` 为空而失败信息位于 `failed_results`；调用方必须同时检查两个数组。

### 它是否返回 HTML、图片文件或 Markdown 文件

不返回原始 HTML 文件，也不返回 Markdown 文件。它返回 JSON，其中 `raw_content` 是 Markdown 或纯文本字符串。

开启 `include_images` 后仍然只返回图片 URL 字符串，不返回图片文件本身，也不返回图片描述或授权信息。

如果需要把抽取结果沉淀为文件，ChapterFlow 可以在临时工作区里把 `raw_content` 保存为 `.md`；如果只需要给模型继续阅读，则可以直接把字符串作为工具结果返回，不必落盘。

官方来源：

- [Tavily Extract API 文档](https://docs.tavily.com/documentation/api-reference/endpoint/extract)
- [Tavily 官方 OpenAPI：Extract schema](https://docs.tavily.com/documentation/api-reference/openapi.json)

## Pexels Photo Search：官方事实

官方接口为 `GET https://api.pexels.com/v1/search`，通过 `Authorization` 请求头传入 API key。Pexels 明确把它描述为 RESTful JSON API。

### 请求参数

- `query`：必填，图片搜索词。
- `orientation`：可选，`landscape`、`portrait` 或 `square`。
- `size`：可选，`large`、`medium` 或 `small`，代表最低图片尺寸。
- `color`：可选，可以使用 Pexels 支持的颜色名或十六进制颜色值。
- `locale`：可选，支持 `zh-CN`、`zh-TW`、`en-US` 等多种地区语言。Pexels 官方帮助中心说明未提供时默认按 `en-US` 搜索。
- `page`：可选，默认 1。
- `per_page`：可选，默认 15，最大 80。

### 搜索响应

搜索响应是 JSON，顶层包括：

- `photos`：`Photo` 对象数组。
- `page`：当前页。
- `per_page`：每页结果数。
- `total_results`：总结果数。
- `prev_page`：存在上一页时返回对应 URL。
- `next_page`：存在下一页时返回对应 URL。

每个 `Photo` 的主要字段包括：

- `id`：图片 ID。
- `width`、`height`：原图像素尺寸。
- `url`：图片在 Pexels 网站上的详情页，不是图片文件地址。
- `photographer`：摄影师姓名。
- `photographer_url`：摄影师的 Pexels 主页。
- `photographer_id`：摄影师 ID。
- `avg_color`：平均颜色，可用于加载占位。
- `alt`：可用于 HTML `alt` 属性的图片文字描述。
- `src`：不同展示尺寸的图片 URL。

`src` 中包括：

- `original`：没有改变尺寸的图片 URL，对应原始 `width` 和 `height`。
- `large2x`：940 × 650、DPR 2 的版本。
- `large`：940 × 650、DPR 1 的版本。
- `medium`：按比例缩放到高度 350 像素。
- `small`：按比例缩放到高度 130 像素。
- `portrait`：裁剪为 800 × 1200。
- `landscape`：裁剪为 1200 × 627。
- `tiny`：裁剪为 280 × 200。

### 它返回图片文件还是 URL

Pexels Photo Search 返回的是 JSON 元数据和图片 URL，不是图片二进制文件。前端可以直接使用合适的 `src` URL 显示图片；如果 ChapterFlow 决定把已采用图片放进自己的对象存储，则必须再由后端从选定的 `src` URL 获取资源。

Pexels 官方要求 API 使用方明显链接回 Pexels，并建议尽可能标注摄影师和链接到图片详情页。因此工具结果不应只留下图片地址，必须同时保留 `url`、`photographer` 和 `photographer_url`。

Pexels 的 Photo API 返回结构没有独立的 license 字段。ChapterFlow 不应伪造“许可类型”字段，也不应把 `alt` 当成授权说明。

官方来源：

- [Pexels API 官方文档](https://www.pexels.com/api/documentation/)
- [Pexels 官方帮助：搜索语言与 locale](https://help.pexels.com/hc/en-us/articles/47678194141337-Can-I-change-the-search-language-when-using-the-Pexels-API)

## ChapterFlow 工具接口建议

以下内容是基于上述官方事实提出的设计建议，不是 Tavily 或 Pexels 的官方接口。

## `search_content`

### 职责建议

它负责“发现候选来源”，而不是一次性读取所有网页全文。默认返回少量高相关度片段，让 ReAct 判断哪些网页值得继续读。

不要把 Tavily 全部参数直接暴露给 Agent。对 Agent 保留少量真正影响决策的参数，其他参数由后端映射和记录。

### 建议输入

```json
{
  "query": "要搜索的问题或资料",
  "depth": "basic | advanced",
  "max_results": 5,
  "topic": "general | news",
  "language": "zh-cn",
  "strict_language": false,
  "time_range": "day | week | month | year | null",
  "include_domains": [],
  "exclude_domains": [],
  "content_mode": "snippets | full_markdown"
}
```

建议默认值：

- `depth=basic`：普通资料发现够用；遇到精确事实或第一次结果不足时，Agent 再选 `advanced`。
- `max_results=5`：足够比较来源，又不会一次灌入太多内容。
- `content_mode=snippets`：映射到 `include_raw_content=false`。
- `safe_search=true`：由后端强制开启，不必暴露给 Agent；因此后端不要使用不支持它的 `fast` 或 `ultra-fast`。
- `include_answer=false`：ChapterFlow 需要来源，不需要 Tavily 先替 ReAct 做一层不可控的总结。
- `include_images=false`：正式图片另走 Pexels。
- `include_published_date=true`：便于 Agent 判断时效性，但注意它是 Tavily 的估算值。
- `include_usage=true`：给运行层记账，不必把全部用量细节塞给模型。

`content_mode=full_markdown` 可以映射到 `include_raw_content=markdown`，作为少量场景下的快捷方式。但不建议默认开启，因为它会为所有搜索结果带回正文，增大网络、上下文和成本压力。

### 建议输出

```json
{
  "query": "实际执行的查询",
  "sources": [
    {
      "source_id": "内部稳定 ID",
      "title": "页面标题",
      "url": "https://example.com/page",
      "snippets": ["相关片段一", "相关片段二"],
      "full_content": null,
      "content_format": null,
      "relevance_score": 0.81,
      "published_at": null
    }
  ],
  "meta": {
    "provider": "tavily",
    "request_id": "Tavily request ID",
    "response_seconds": 1.2,
    "credits": 1
  }
}
```

建议在适配层把 Tavily `content` 中用 `[...]` 连接的片段拆成 `snippets` 数组。这样 Agent 不需要理解供应商专用的拼接格式。

如果使用 `full_markdown`，再把 `raw_content` 放入 `full_content` 并标记 `content_format=markdown`。

## 可选 `read_source`

### 是否有必要保留

建议保留。它与 `search_content` 不是两个相似操作：

- `search_content` 是“不知道 URL，先发现候选来源”。
- `read_source` 是“已经知道 URL，读取选中的来源”。

如果把全文默认塞进 `search_content`，一次搜索的每个结果都会带回大段正文，Agent 会更难控制上下文。独立 `read_source` 可以只读 Agent 真正选中的 1 到 5 个来源，也能利用 Tavily Extract 的批量 URL 和局部相关片段能力。

如果产品极度强调减少工具数量，可以把两者合并成一个通用 `web_content` 工具并增加 `action=search|read`。但不要把“已知 URL 的读取”伪装成搜索参数；两种 action 的输入结构和失败语义不同。对 ReAct 来说，两个语义清楚的感知工具通常比一个拥有大量互斥参数的工具更容易正确调用。

### 建议输入

```json
{
  "urls": ["https://example.com/page"],
  "focus": null,
  "depth": "basic | advanced",
  "format": "markdown | text",
  "max_chunks_per_source": 3
}
```

- `focus=null`：读取完整正文。
- `focus` 有值：映射到 Tavily `query`，只返回与当前写作目标最相关的片段。
- MVP 建议一次最多允许 5 个 URL，虽然 Tavily 官方上限是 20；这样更容易控制 ReAct 的上下文。
- 不默认抽取图片，因为网页内图片缺少 Pexels 那种归属和展示元数据。

### 建议输出

```json
{
  "documents": [
    {
      "source_id": "与 search_content 一致的内部 ID",
      "url": "https://example.com/page",
      "content": "抽取后的 Markdown 或文本",
      "format": "markdown",
      "scope": "full | relevant_chunks"
    }
  ],
  "failures": [
    {
      "url": "https://example.com/unavailable",
      "error": "失败原因"
    }
  ],
  "meta": {
    "provider": "tavily",
    "request_id": "Tavily request ID",
    "response_seconds": 0.5,
    "credits": 1
  }
}
```

适配层必须在 HTTP 200 时仍检查 `failures`，并按 URL 建立结果映射，不能依赖返回顺序。

## `search_images`

### 职责建议

它只负责搜索和挑选候选照片，不负责下载、持久化或把图片插入 Chapter Package。Agent 选中图片后，后端资源流程再负责正式采用和保存。

### 建议输入

```json
{
  "query": "现实场景或物体描述",
  "orientation": "landscape | portrait | square | null",
  "size": "large | medium | small | null",
  "color": null,
  "locale": "zh-CN",
  "page": 1,
  "per_page": 10
}
```

建议默认 `locale=zh-CN`，同时允许 ReAct 用英文搜索词并改为 `en-US`。Pexels 是照片库，工具描述需要明确：它适合实物、人物和现实情境照片，不适合流程图、公式图或科学机制示意图。

### 建议输出

```json
{
  "images": [
    {
      "image_id": 2014422,
      "page_url": "https://www.pexels.com/photo/...",
      "width": 3024,
      "height": 3024,
      "alt": "图片描述",
      "avg_color": "#978E82",
      "photographer": "Joey Farina",
      "photographer_url": "https://www.pexels.com/@joey",
      "src": {
        "original": "https://images.pexels.com/...",
        "large": "https://images.pexels.com/...",
        "landscape": "https://images.pexels.com/...",
        "portrait": "https://images.pexels.com/...",
        "tiny": "https://images.pexels.com/..."
      },
      "attribution_text": "Photo by Joey Farina on Pexels"
    }
  ],
  "pagination": {
    "page": 1,
    "per_page": 10,
    "total_results": 10000,
    "has_next": true,
    "has_previous": false
  },
  "meta": {
    "provider": "pexels"
  }
}
```

建议适配层生成 `attribution_text`，但必须保留原始 `page_url` 与 `photographer_url`，最终前端用它们做可点击署名。

工具输出中不要使用模糊的单一 `url` 字段：Pexels 的 `url` 是详情页，而 `src.*` 才是图片资源 URL。改名为 `page_url` 可以避免 Agent 和前端误用。

## 最终建议

MVP 保留三个语义明确的感知工具：

```text
search_content  → 用 Tavily Search 发现来源和相关片段
read_source     → 用 Tavily Extract 读取已选 URL 的正文
search_images   → 用 Pexels 搜索照片及署名信息
```

如果第一版需要进一步压缩工具数量，可以暂时不向 ReAct 暴露 `read_source`，允许 `search_content(content_mode=full_markdown)` 获取全文。但这适合快速原型，不适合作为长期默认方式。正式版本仍建议保留 `read_source`，因为它能把“发现”与“精读”分开，并显著减少不必要的全文返回。

无论采用两工具还是三工具，供应商原始响应都应经过 ChapterFlow 适配层再交给 Agent。Agent 不需要知道 Tavily 的 `[...]` 拼接规则、Pexels 的详情页与资源 URL 差异，也不需要自行处理 credit、分页 URL 或部分成功语义。

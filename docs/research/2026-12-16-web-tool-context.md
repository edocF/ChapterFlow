# 搜索、抓取与深度研究如何进入模型上下文

调研日期为 2026-12-16。下文区分调用工具的主模型、处理网页的模型和服务端 API。它们在同一次操作中看到的内容可能完全不同。

## Claude Code

- **选来源**。官方说明 `WebSearch` 返回标题与 URL，搜索本身不抓取结果页。要读某个来源，模型再调 `WebFetch`。[Claude Code 工具参考](https://code.claude.com/docs/en/tools-reference#websearch-tool-behavior)
- **带着问题读页面**。大多数网页交给另一次模型调用阅读，主模型得到针对问题的回答。启用专用 `web-fetch` 子 Agent 时，子任务中的工具能读到页面文本，主会话拿到处理后的结果。不能用子任务的原始工具日志推断主模型的输入量。额外的模型调用也有成本。[Claude Code WebFetch 行为](https://code.claude.com/docs/en/tools-reference#webfetch-tool-behavior)

## Anthropic 的 API 和研究系统

- **先筛选再进入模型**。基础版 API 搜索会把各条结果载入模型上下文。支持动态过滤的搜索和抓取版本允许模型编写代码，在执行环境里先处理结果，只让选出的信息进入上下文。这是可选的 API 能力，无法据此推断 Claude Code 每次都采用该路径。[Web Search API](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool) · [Web Fetch API](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-fetch-tool)
- **研究子任务**。各子 Agent 在各自的上下文中探索，提炼重要发现交给主 Agent。对需要保真或很长的成果，Anthropic 还建议让子任务直接持久化并回传轻量引用，减少协调者反复转述造成的信息损失。文章没有规定统一的研究摘要长度。[Anthropic 多 Agent 研究系统](https://www.anthropic.com/research/multi-agent-research-system)

## OpenCode

- **搜索取决于服务商**。例如配置 `claude-agent` 搜索后，由 Haiku 处理搜索结果，返回简短总结和链接。这个返回结构只适用于该配置。[OpenCode 搜索服务商](https://opencode.ai/docs/websearch)
- **保留可直接阅读的正文**。`webfetch` 默认输出 Markdown，也支持纯文本和 HTML。大结果可缩短展示，完整文本留在托管存储中。官方同页给出的 2,000 行与 50 KiB 是文件读取工具的每页限制，不能直接用作网页抓取的推荐预算。[OpenCode 工具参考](https://opencode.ai/docs/tools/#webfetch)

## DeepSeek Harness

- 搜索默认最多返回 10 个来源，每条 summary 上限 800 字符。渲染时保留标题、链接、可用的日期，优先展示 summary，缺失时使用 snippet。还可能带服务商提供的回答。800 限制的是 summary，不能由此推出整次结果只有 8,000 字符。[搜索实现](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/web/tool-web/src/search.ts#L15-L100)
- 抓取有两层限制。工具自身会转换 HTML 并渲染正文，默认渲染上限为 200,000 字符。通用 spill 插件若配置了 maxInlineTokens，还会按估算 token 缩短过大结果，保留头尾和完整结果的读取路径。12,500 只是文档配置示例，省略此配置会关闭该插件的保留策略。不能把其中任一数字当作产品每次给模型的输入量。[工具配置](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/web/tool-web/src/index.ts#L29-L61) · [抓取实现](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/web/tool-web/src/fetch.ts#L246-L325) · [输出策略](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/spill/spill-policy/README.md)

## Gemini CLI

- 搜索工具用带 Google 搜索的模型生成回答，再利用 grounding 信息加上引用与来源清单，返回给调用方。这里多了一次模型处理。[搜索实现](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/tools/web-search.ts#L110-L191)
- 抓取存在多条路径。按提示处理网页时，回退路径会把页面材料与任务交给另一次模型调用。开启 direct web fetch 的实验路径可直接返回受限文本。不能把送入处理模型的材料长度当成主模型的返回长度。[处理路径](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/tools/web-fetch.ts#L407-L467) · [直接抓取及分支选择](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/tools/web-fetch.ts#L650-L735)

## OpenAI 和 Codex 的公开边界

[OpenAI Web Search API](https://developers.openai.com/api/docs/guides/tools-web-search) 区分搜索、打开页面、页内查找。search_context_size 可选低、中、高，并不保证固定 token 数。受支持的推理模型还可用 return_token_budget 控制一次搜索运行的返回预算。[Codex 的 cached 配置](https://developers.openai.com/codex/config-basic/)控制是否使用预先索引的网页。它和模型请求前缀缓存是两个独立问题。公开资料不足以推定 Codex 主模型收到的内部文本或精确预算。

## ChapterFlow 的建议

仅讨论 Livingbook 主模型首次看到的工具结果。保存策略、工具参数和研究包格式维持现状。下表的数字是首轮实验值，单位为字符，未测线上成本。

| 工具 | 下一步要做的决定 | 默认保留 | 按需补读 |
|---|---|---|---|
| web_search 网页模式 | 哪个来源值得打开 | 默认 5 条。保留标题、完整 URL、每条约 400 至 600 字符的摘要，缺摘要才用片段。标明搜索线索及是否截断 | 返回已成功保存的文件路径。显式请求正文时提供匹配原文，避免只交摘要。图片模式保留图片地址、作者、许可和归属信息 |
| web_fetch | 这页能否支持当前说法 | 短页完整返回。长页 open 给来源、范围、精简目录、开头原文。find 优先匹配段落及邻近限定语。scroll 从指定位置提供连续原文。先试每次 4,000 至 6,000 字符 | 标明实际展示范围、保存范围和后续读取办法。已保存部分可读文件，未获取部分再抓取。不能把原抓取末尾冒充展示末尾 |
| deep_search | 能否写入章节，还缺什么证据 | 沿用 4,000 字符。保留结论、限定条件、来源、缺口、警告、遗漏数、路径和行号。优先呈现影响结论的冲突 | 对关键断言按行读证据包，必要时回看网页，避免把研究子任务的调用记录复制进主上下文 |

### 两个容易踩坑的地方

1. [Researcher](../../chapterflow/research/researcher.py#L397) 既把工具输出放入研究消息，也用同一输出提取正文供核验。直接改共用工具的返回字符串会一起改变核验输入。第一轮只调整主模型请求的展示内容，维持研究逻辑和完整 Checkpoint。简单检索优先使用已有摘要和确定性截取，无须额外模型调用。
2. [现有折叠](../../chapterflow/agent/folding.py#L49) 在历史较长时保留头尾。路径和关键定位应靠前，错误和关键警告不能被静默丢弃。首次生成展示内容后保持稳定，恢复也复用同一份。禁止根据目录实时状态重写旧消息。相邻请求的首次差异应在新增调用和结果，既有历史触发批量折叠时另行记录首次改写位置。

### 如何验证

对相同的选源、精确引用、跨章复用任务，先离线回放比较现版与候选版，再用真实模型检查是否增加补读。单独记录主 Agent、研究子任务和全链路的总输入、缓存读取、未命中输入、延迟、同 URL 重抓次数与补读次数。检查引用逐字匹配、限定条件保留率、错误与中断恢复。若减少首次返回却使整章未命中输入或耗时上升，应先查补读路径和遗漏证据，不能仅凭单次字符数判断节省。

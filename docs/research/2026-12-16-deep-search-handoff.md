# 深度研究如何把证据交给主 Agent

## Anthropic Research

子 Agent 独立检索、判断材料并把发现交给 LeadResearcher。主研究员综合发现，判断是否缺证，必要时追加子任务或调整方向。研究结束后，CitationAgent 再结合文档和研究报告定位引用。因此，协调阶段拿到的发现和引用阶段可查的证据可以有不同粒度。官方另建议某些长成果交由子 Agent 直接存储，只向协调者传引用。文章没有公布固定交接长度，也没有说所有任务都只传文件路径。[Anthropic 系统流程及工程经验](https://www.anthropic.com/research/multi-agent-research-system)

团队起初用约 20 条真实使用场景反复测试。评估关注事实准确、引用能否支持对应主张、问题覆盖、来源质量和工具效率，并通过人工抽检发现模型偏爱搜索排名靠前但质量不佳的来源。研究路径可不同，评分无需强制工具调用顺序。[Anthropic 评估方法](https://www.anthropic.com/research/multi-agent-research-system)

## LangChain Open Deep Research

1. **子研究员交接**。压缩节点同时产生整理后的 `compressed_research` 和保留工具与模型消息的 `raw_notes`。主管收到的研究工具消息采用前者。压缩提示要求合并重复说法，保留关键原文、各项发现和来源对应关系。这里的压缩仍可能很长。[研究图实现](https://github.com/langchain-ai/open_deep_research/blob/main/src/open_deep_research/deep_researcher.py#L493-L564) · [压缩提示](https://github.com/langchain-ai/open_deep_research/blob/main/src/open_deep_research/prompts.py#L158-L194)
2. **主管与写作分离**。主管结束时从工具消息提取 `notes`，最终报告节点把这些笔记拼接为 `findings`，连同研究任务和对话交给写作模型。该节点没有自动展开 `raw_notes`。如果写作超出模型窗口，代码会截短材料重试，因此末尾证据可能丢失。[主管交接](https://github.com/langchain-ai/open_deep_research/blob/main/src/open_deep_research/deep_researcher.py#L294-L335) · [报告合成](https://github.com/langchain-ai/open_deep_research/blob/main/src/open_deep_research/deep_researcher.py#L594-L655)
3. **引用与评测**。写作提示要求每个唯一 URL 使用同一编号，文末列来源。这是格式要求，不能据此认定主张已逐条核验。仓库采用 Deep Research Bench 的 100 个中英文任务，报告排行榜使用 RACE，由模型对照专家参考报告评分。整篇报告分数无法单独证明某次压缩没有遗漏事实。[引用规则](https://github.com/langchain-ai/open_deep_research/blob/main/src/open_deep_research/prompts.py#L256-L266) · [评估流程](https://github.com/langchain-ai/open_deep_research#-evaluation)

## OpenAI Agents SDK 研究示例

官方示例的搜索 Agent 为每个检索任务写少于 300 个英文单词、两到三段的摘要。写作 Agent 先设计文章结构和行文顺序，再把这些材料写成连贯报告。返回对象分为短摘要、完整 Markdown 报告和后续问题。这里借鉴的是两种输出粒度。公开 SDK 示例不能代表 ChatGPT Deep Research 的内部实现。[检索提示](https://github.com/openai/openai-agents-python/blob/main/examples/research_bot/agents/search_agent.py) · [写作提示与数据结构](https://github.com/openai/openai-agents-python/blob/main/examples/research_bot/agents/writer_agent.py)

## Stanford STORM

STORM 的任务与写书很接近。预写阶段收集材料、形成分层大纲。写作时使用当前章节和子标题检索已收集的资料，把相关材料交给该节作者。这样同一份资料可以支持不同章节，每次阅读的重点随章节目标变化。[项目流程](https://github.com/stanford-oval/storm#how-storm--co-storm-works) · [按节取证代码](https://github.com/stanford-oval/storm/blob/main/knowledge_storm/storm_wiki/modules/article_generation.py#L29-L110)

## ChapterFlow 的交接断点

2026-12-16 检查本地实现。这里的主 Agent 指编写章节的 Livingbook Agent，研究主管在 deep_search 内部运行。

1. [研究提取提示](../../chapterflow/prompts/research-extract.md#L18) 已要求每位研究员输出两到四句摘要、原子发现、适用条件和缺口。
2. [研究主管](../../chapterflow/research/supervisor.py#L278) 收到摘要和缺口，用于决定是否补搜。摘要进入 notes 和主管的工具消息。[结束分支](../../chapterflow/research/supervisor.py#L163) 直接进入核验打包。[打包参数](../../chapterflow/research/supervisor.py#L324) 没传 notes。research_brief 是任务说明，research_complete.summary 是结束理由。两者都不能替代研究结论。
3. [核验器](../../chapterflow/research/verifier.py#L55) 核对摘录是否出现在对应页面，按网址与规范化主张组合去重。它无法证明摘录支持推论、跨来源口径一致或来源权威。跨站转述会同时保留。不能将核验前的摘要直接当作已证实的结论。
4. [主 Agent 回执](../../chapterflow/agent/tools/deep_search.py#L25) 有 4,000 字符预算，发现数达到 8 时先按位置均匀尝试 8 条，再按原顺序补入能装下的条目。每条有主张、条件、来源和定位。缺口与告警各取前两条。该过程没有按照原问题、章节目标或解释关系选取材料。主 Agent 可以后续读文件，但首次回执没有告诉它哪些遗漏的行值得读。

## 离线回放

读取本地两本书已有的四份 JSON，用当前 EvidencePack 校验后，把实际路径、原文件内容与对象传给 evidence_receipt。计数来自本次回放，绝非当时线上请求的测量值。表内来源为完整包中的来源数与回执中出现的来源数。

| 研究包 | 字符（完整 → 回执） | 发现（完整 → 回执） | 来源（完整 → 回执） | 缺口总数 |
|---|---:|---:|---:|---:|
| 上下文工程 d0fc527fa7571fd4 | 39,645 → 3,877 | 48 → 9 | 19 → 8 | 24 |
| Agent 评估 3a7cb7feb08a362a | 33,905 → 3,859 | 45 → 8 | 12 → 7 | 24 |
| Agent 工程系列 902561528fe2e21e | 22,044 → 3,888 | 22 → 10 | 11 → 7 | 15 |
| 主动型 Agent 07fe3ffcf55aceac | 10,583 → 890 | 0 → 0 | 0 → 0 | 3 |

第四章的学习目标要求读者能诊断不同类型的上下文增长，选择合适动作。回执选中 finding 1、2、7、14、21、27、34、41、48。21 与 34 都讨论同组百分比，41 是报告元数据，48 的“作者限定称”需要前文才能理解。9、10、11 分别解释压缩、清理和记忆，全部漏掉。实际已写出的第四章包含这些概念，说明最终写作可以通过其他途径弥补。无法从成稿推断某一工具调用的贡献。

**顺序敏感性检查。** 人工挑出与该学习目标直接相关的 9、10、11、14 作为四个观察点。固定 Python random.Random(42)，连续对同一份 findings 原地 shuffle 100 次，每次用 model_dump_json(indent=2) 重建行号并重跑原回执函数。四条中入选 0、1、2、3、4 条的次数依次为 40、46、10、3、1。这个小实验说明选取依赖顺序。它只检查四个指定 ID，其他发现可能含相近信息，不是学习质量或语义召回率评估。

## 建议交给主 Agent 的内容

保留结构化证据包，先试在相同 4,000 字符预算内调整内容。以下为基于该包的人工示范，编号指向已收集材料，并非重新核实外部事实。

> 本章要回答的问题是，长任务中哪些信息该继续留在当前窗口？判断时先看信息能否找回、需要保留多久、是否属于独立子任务。
>
> - 可重新取得的旧工具输出可以清理，保留调用记录和恢复方式 [10]。如果后续还需要一段推理的连续性，用压缩保留关键状态 [9]。
> - 后续章节仍需复用的进度适合写外部笔记 [11]。一次性的大量阅读适合放入独立子上下文，主线只接收结论 [14]。
> - 数字要按实验分开解释。核对 token 降幅看 [19]，核对组合方案与单项方案的性能看 [33,34]。不要合并为同一实验。按需加载和重置策略仍需补证。

这个示范把事实组织为一套可迁移的判断方法，具体判断方法属于综合推论。实际生成时应附原包路径、编号对应的行号、来源和影响结论的限制。优先呈现会改变写作决定的缺证、冲突和适用范围。无有效发现时显式告知未取得可核验依据，列出待查问题。

### 实现顺序与验证

1. 首先对同一批核验后的发现按原问题分组，合并重复项，保留关键条件和编号。可以用研究员摘要帮助分组，但不能直接照搬其中已被核验器淘汰的结论。
2. 再测试一次核验后综合。输入为原问题、证据编号、主张、限定条件、相关摘录与缺口。要求说明各结论的关系、冲突与未解问题，区分来源陈述和综合判断。检查引用编号存在、摘录与推论是否对应。若综合失败则回退到按问题分组的版本。报告由研究工具生成一次，恢复复用，后续请求不在旧前缀插入重写的摘要。
3. 固定模型、原始研究包和章节目标，对比无研究包、当前抽样、按问题分组、带综合简报四组。后三组首次可见内容同为 4,000 字符预算。第一轮不允许补读，用新情境选择及理由、辨别混淆指标、指出证据不足来测首次交接。第二轮放开相同补读能力，盲评成稿并记录补读次数、额外搜索、总输入、缓存读取、未命中输入及延迟。分别计算研究端新增成本和写作端收益。只有后两组稳定提高回答质量或以更少补读达到同等质量，才有理由部署。

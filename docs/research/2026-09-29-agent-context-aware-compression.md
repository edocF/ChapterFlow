# Agent 上下文感知压缩：机制、实现与验证证据

调研日期：2026-09-29

这份报告讨论 Agent 运行时的上下文管理，重点回答四个问题：它到底是什么、工程上怎样做、是否有用、有什么工程与学术验证。

## 先给结论

1. **“上下文感知压缩”不是单一算法。** 在 Agent 系统里，它通常是一个闭环：监测 token 预算和任务状态，判断哪些历史仍有用，把旧历史做摘要、裁剪或外置存储，再用更小的工作上下文继续运行。
2. **最可靠的实现不是只做一份滚动摘要，而是分层管理：** 固定指令和硬约束原样保留；近期回合原样保留；陈旧工具输出清掉但保留可重新读取的引用；任务事实写入结构化状态；只有难以结构化的旧对话才做摘要。
3. **有用，但条件很强。** 对长时间、工具密集、重复携带大段结果的 Agent，压缩通常能降低 token、延迟和溢出概率，有时还会因为减少噪声而提高成功率；对短任务，压缩调用和 prompt-cache 失效可能反而增加成本。
4. **“能省 token”已有较强证据；“不损失任务正确性”只有条件性证据。** 长上下文本身并不等于模型能稳定利用全部内容；但摘要是有损变换，未来才显出重要性的细节可能被删掉。
5. **工程证据比独立学术证据成熟。** OpenAI、Anthropic 和 LangChain 都有正式机制或开源实现。学术界对 RAG/提示词/KV-cache 压缩验证很多；专门针对长时 Agent 历史 compaction 的公开研究到 2025—2026 年才明显增多，结论仍主要来自有限 benchmark、workshop 或预印本。

一句话判断：

> 值得做，但应把它当作“带可恢复存储和回归评测的上下文生命周期管理”，而不是“定期让模型随便总结一下聊天记录”。

## 一、先把几个容易混淆的概念分开

| 机制 | 被压缩的对象 | 典型做法 | 是否属于 Agent 历史 compaction |
|---|---|---|---|
| 对话/轨迹压缩 | 旧消息、推理、工具调用与观察 | 用摘要或 provider 的 compaction item 替换一段历史 | 是，本文核心 |
| 上下文裁剪 / editing | 旧工具结果、旧 thinking block | 按规则删除或替换为占位符 | 是相邻机制，但不是摘要 |
| 检索上下文压缩 | RAG 找回的文档 | 重排、选句、抽取、摘要后再送给模型 | 不是对话历史压缩 |
| 结构化状态 / 长期记忆 | 任务状态、用户事实、决策、外部材料 | 数据库、文件、向量/关键词检索，按需重新载入 | 不是压缩算法，是压缩能够安全发生的基础设施 |
| prompt token 压缩 | 单次请求中的自然语言 token | 按信息量或问题相关性删 token/短语 | 可用于历史或文档，但不是 Agent 状态管理本身 |
| KV-cache 压缩 | Transformer 推理时 GPU 中的 key/value 张量 | 淘汰、量化或聚合内部缓存位置 | 完全不同层；不会替 Agent 写摘要或记住任务状态 |
| prompt caching | 重复前缀的计算结果 | 缓存相同前缀以减少重复计算/计费 | 不是压缩；原上下文仍占窗口 |

“context-aware”也不是统一标准术语，至少有两种含义：

- **预算感知：** 模型或 harness 知道总窗口和剩余 token，据此决定何时保存状态、何时压缩。Claude 的官方“context awareness”就是 API 在系统上下文中提供总预算，并在工具调用后更新剩余额度；它本身不是压缩器。[Claude Context Windows：Context awareness](https://platform.claude.com/docs/en/build-with-claude/context-windows#context-awareness)
- **任务/查询感知：** 保留什么取决于当前目标、问题、环境状态和信息是否可重新取得，而不是机械保留最近 N 条。LongLLMLingua、RECOMP 以及后来的 Agent 压缩研究使用的更接近这一含义。

## 二、Agent 历史压缩实际上怎样工作

一个可用的系统通常包含下面七步。

### 1. 先定义上下文的不同层

不要把所有内容都放在一条无限增长的消息数组里。至少区分：

- **固定层：** system/developer 指令、安全约束、用户当前目标；
- **工作层：** 当前计划、未完成项、已确认决定、关键 ID、错误状态；
- **近期层：** 最近若干完整回合及尚未闭合的工具调用；
- **可丢弃层：** 已消费的搜索结果、文件全文、测试日志、重复输出；
- **可恢复层：** 原始对话、文件、网页、工具结果保存在窗口外，以稳定 ID 可重读；
- **长期记忆层：** 跨 session 仍需保留的用户事实、项目知识和经验。

这也是为什么“结构化状态”和“压缩摘要”应该并存：订单号、文件路径、硬约束、未完成 checklist 等适合字段化保存，不应依赖生成式摘要每次都准确改写。

### 2. 选择触发时机

常见触发器有三种：

- **token 阈值：** 渲染后的输入达到窗口的一定比例；
- **语义里程碑：** 一个调研阶段、debug 分支或子任务结束；
- **空闲/后台：** 用户暂时不等待时执行，避免 compaction 阻塞下一回合。

OpenAI Responses API 可以在 `compact_threshold` 到达时由服务端自动压缩，也可以显式调用 `/responses/compact`；返回的 compaction item 在后续请求中继续携带状态。[OpenAI Compaction 指南](https://developers.openai.com/api/docs/guides/compaction) OpenAI 也建议在完成有意义的阶段后压缩，而不是只等到窗口撞线。[OpenAI API deployment checklist](https://developers.openai.com/api/docs/guides/deployment-checklist#leverage-compaction)

### 3. 判断“保留、压缩、删除、外置”

最实用的判断维度是：

- 对当前目标是否相关；
- 是事实/约束，还是可重建的过程；
- 以后是否能通过文件、URL、tool call ID 重新读取；
- 是否已经产生了更权威的新状态；
- 删除后是否会破坏消息协议，例如留下没有对应结果的 tool call。

低风险顺序通常是：**先去重复和清旧工具输出，再做抽取式压缩，最后才做生成式摘要。** Anthropic 的 context editing 会按时间顺序清除旧工具结果并以占位符替代，客户端仍保存完整历史；这与“用摘要替换旧回合”的 compaction 明确不同。[Claude Context Editing](https://platform.claude.com/docs/en/build-with-claude/context-editing)

### 4. 生成可续跑的交接状态

一份面向 Agent 的摘要不应只是自然语言回顾，至少要覆盖：

```yaml
goal: 当前必须完成的目标
hard_constraints: 不得丢失或改写的约束
decisions: 已作决定及理由
done: 已完成且已验证的事项
open_items: 未完成项、阻塞和下一步
artifacts: 文件路径、URL、记录 ID、版本或提交
failures: 已试过但失败的路线及证据
uncertainties: 尚未验证的假设
```

近期几轮仍原样附在摘要后，既保留局部语气和引用关系，也避免刚发生的信息在第一次总结时就失真。Claude 当前的 compaction 文档明确支持“摘要旧回合、近期回合逐字保留”；OpenAI 的原生 compaction 则返回不供人解释的加密 item。[Claude Compaction Overview](https://platform.claude.com/docs/en/build-with-claude/compaction)、[OpenAI Compact conversation API](https://developers.openai.com/api/reference/resources/responses/methods/compact)

### 5. 原历史不能真的消失

对模型的活动窗口做有损压缩，不等于删除真实记录。原始消息、工具输出和文件应保存在日志/对象存储/数据库中，摘要只保存引用。需要细节时，Agent 用工具按 ID 精确回读，而不是让摘要承担永久真相。

MemGPT 将这个模式描述为类似操作系统的分层/虚拟内存：有限活动上下文与更大的外部存储之间移动信息，并在文档分析与多 session 对话中做了原型验证。[MemGPT 论文](https://arxiv.org/abs/2310.08560) LangMem 则提供结构化 memory 的提取、更新、删除与检索，并区分对话中的即时写入和后台整理。[LangMem Core Concepts](https://langchain-ai.github.io/langmem/concepts/conceptual_guide/)

### 6. 原子替换，保证可恢复

工程上，compaction 是一次“历史替换事务”：先保存旧状态，生成新状态，成功后再切换；失败或取消时恢复旧历史。还要串行化同时发生的消息追加，避免旧 compaction 覆盖新回合。OpenAI Agents SDK 的 compaction session 文档公开描述了自动/手动触发、阻塞流式结束、并发代际检查以及替换失败后的恢复行为。[OpenAI Agents SDK Sessions](https://github.com/openai/openai-agents-python/blob/main/docs/sessions/index.md#openai-responses-compaction-sessions)

### 7. 重复压缩时防止“摘要漂移”

反复对旧摘要再摘要，会让少见但关键的事实逐轮消失。工程上应：

- 硬约束和标识符从结构化状态重新注入，不让摘要自行改写；
- 每个事实带来源 ID 和版本；
- 允许回到原记录核对；
- 为多次 compaction 单独做回归测试；
- 摘要中明确“不确定/未知”，不能把缺失补成确定事实。

## 三、公开产品与开源实现做到什么程度

### OpenAI / Codex

Codex 早期把完整历史连同定制总结指令再请求一次，把生成的 assistant summary 作为新输入；现在改用 Responses `/compact`，当 `auto_compact_limit` 超过阈值时自动触发，用返回的更小 item 列表替换原输入。[OpenAI：Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/)

Responses 的服务端 compaction 会在阈值触发时，在同一响应流产生加密 compaction item并裁去更早上下文；无状态调用可只保留最近 compaction item 以后的内容。[OpenAI Compaction 指南](https://developers.openai.com/api/docs/guides/compaction) 开源 Agents SDK 中也能看到收到 compaction item 后截断其前历史的实现。[OpenAI Agents SDK `compaction.py`](https://github.com/openai/openai-agents-python/blob/main/src/agents/sandbox/capabilities/compaction.py)

**未公开部分：** opaque item 的内部表示、保留规则、训练数据和针对 compaction 的完整 benchmark 没有公开。因此能确认“接口怎样接、Codex 确实部署了”，不能独立复现“内部究竟保留了什么”。

### Anthropic / Claude

Anthropic 当前明确区分三层：

- compaction：由模型生成摘要替换旧回合；
- context editing：清掉旧工具结果或 thinking blocks；
- memory：模型通过工具把信息写入窗口外的文件存储。

Claude Code 的公开说明称其摘要会保留架构决定、未解决 bug 和实现细节，并丢弃冗余工具输出；同时保留最近访问的文件。官方也警告，过度压缩会遗失当下看不重要、以后才关键的细节。[Anthropic：Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)

### LangChain / LangGraph

LangChain 的 `SummarizationMiddleware` 是最容易读懂的参考实现：达到 token 阈值后，用另一个 chat model 摘要较早消息，并保留指定数量的最近消息；同一文档也提供 trim、delete 与自定义策略。[LangChain Short-term memory](https://docs.langchain.com/oss/python/langchain/short-term-memory#summarize-messages)

它证明该模式容易工程化，但不是性能证明。真正上线仍需自己设计摘要 schema、存储、回读与评测。

## 四、有用吗：工程证据

### 有用的正面证据

1. **Anthropic 的内部 Agent 搜索评测：** context editing 单独比 baseline 提升 29%，与 memory 合用提升 39%；在 100 轮网页搜索评测中，context editing 让原本会因上下文耗尽而失败的流程完成，并减少 84% token。[Anthropic：Managing context](https://claude.com/blog/context-management)
2. **OpenAI 的生产实现：** Codex 已从手写摘要迁移到原生 `/responses/compact` 并自动在阈值触发。这是很强的“实际采用”证据，但官方公开材料没有给出可复现的无压缩 A/B 数字。[Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/)
3. **短/长任务的差异已有官方测量：** Anthropic 的成本指南报告，在 20-issue 短 run 上 context editing 反而多花 74%；在长 run 上，任务边界手工 prune 节省 39%，compaction 节省 32%，context editing 基本不省。这说明策略必须按 workload 选择，不能把 84% 当作通用收益。[Claude：Optimizing for cost and intelligence](https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence#manage-the-context-lifecycle)
4. **长期 coding 的负面经验同样重要：** Anthropic 在长时应用开发实验中发现，compaction 本身仍会交接不清；加入进度文件、git 历史、增量任务和干净 checkpoint 后才更稳定。[Anthropic：Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)

### 如何解读这些数字

- 84% 是**工具结果清理**在特定 100 轮网页搜索中的 token 降幅，不是所有“摘要压缩”的普遍比例。
- 29%/39% 来自厂商内部 agentic-search 集合；公开页面没有给出完整数据集、统计区间和可复现实验脚本，证据等级应记为“有价值的一方工程证据”，不是独立学术复现。
- OpenAI 的公开材料证明了部署和接口机制，没有公开量化质量保持率。
- 对短任务，额外总结调用、等待时间和 prompt-cache 失效可能吞掉收益。

## 五、学术上验证到什么程度

### 1. 为什么需要管理上下文：证据较强

长窗口的“标称容量”不等于“有效容量”。TACL 2024 的 *Lost in the Middle* 在多文档 QA 和键值检索中发现，相关信息位于长上下文中间时性能显著下降。[论文原文](https://aclanthology.org/2024.tacl-1.9/) RULER 对 17 个长上下文模型、13 类任务的评测也发现，几乎所有模型随长度增加明显退化，只有约一半在 32K 仍保持满意表现。[RULER](https://arxiv.org/abs/2404.06654)

这能支持“减少无关历史可能有益”，但不能自动推出“任何摘要都优于原文”。

### 2. 单次 prompt / 检索上下文压缩：证据较多，但不是长时 Agent

- **LLMLingua（EMNLP 2023）** 使用预算控制、粗到细的 token 级压缩，在 GSM8K、BBH、ShareGPT 与 arXiv 文本等数据上报告最高 20× 压缩、性能损失较小。[论文](https://aclanthology.org/2023.emnlp-main.825/)
- **LongLLMLingua** 加入问题感知的重要性、动态压缩率、重排和子序列恢复；在 NaturalQuestions 中报告约 4× 更少 token 时最高 21.4% 性能提升，10K 左右 prompt 在 2×—6× 压缩下端到端加速 1.4×—2.6×。[论文](https://arxiv.org/abs/2310.06839)
- **RECOMP（ICLR 2024）** 针对检索文档训练抽取式与生成式 compressor，并允许无用检索返回空串；报告压到原文 6% 时任务性能损失很小。[论文](https://proceedings.iclr.cc/paper_files/paper/2024/file/bda88ed2892f5e61c9a9bf215c566913-Paper-Conference.pdf)
- **CompAct（EMNLP 2024）** 用主动、多步策略压缩多跳 QA 的检索文档，报告最高 47× 压缩并改善 benchmark 表现。[论文](https://aclanthology.org/2024.emnlp-main.1194/)

这些工作强力证明“针对当前问题过滤检索内容”可以提升 token 效率，甚至减少噪声后提升准确率；但它们通常是单次 QA/摘要 benchmark，不能直接证明一个 coding/research Agent 经过多轮重复压缩后仍保持所有未来相关状态。

### 3. 直接针对长时 Agent compaction：已有结果，但仍属新兴

- **ACON（ICLR 2026 Lifelong Agent workshop）** 对 AppWorld、OfficeBench 和多目标 QA 优化自然语言压缩准则，压缩观察与交互历史；报告峰值 token 降低 26%—54%，基本保持任务性能，蒸馏到小 compressor 后保留 95% 以上准确率。[论文](https://arxiv.org/abs/2510.00615)、[官方实现](https://github.com/microsoft/acon)
- **StateComp（2026-09 预印本）** 不只决定“压什么”，还学习“某段历史何时已经可以安全替换”；在 WorkBuddyBench 上报告 Agent 与总结 token 总量降低 52.27% 且保持任务表现。[论文](https://arxiv.org/abs/2609.27298)
- **Interaction-Aware Compression（2026-09 预印本）** 保留动作、工具调用与观察，只删除已外化为代码、文件或环境反馈的旧推理；在 260 个 WorkBuddyBench 任务上报告平均 reward 0.699→0.718、input token 降低 25.5%。[论文](https://arxiv.org/abs/2609.29875)

证据限制：后两项在本报告日期前不足一周，尚不能视为经过充分同行检验；ACON 是 workshop 论文，benchmark 数量与真实生产分布仍有限。因此“Agent 专用、状态感知压缩优于固定滚动摘要”是有支持的方向，但还不是跨模型、跨任务的定论。

### 4. KV-cache 压缩：学术验证强，但不能替代上层状态管理

- **H2O（NeurIPS 2023）** 动态保留近期 token 与 attention heavy hitters；论文报告在特定 OPT 配置上相对三种系统最高 29×/29×/3× throughput 提升，延迟最高降低 1.9×。[论文](https://proceedings.neurips.cc/paper_files/paper/2023/hash/6ceefa7b15572587b78ecfcebb2827f8-Abstract-Conference.html)
- **SnapKV（NeurIPS 2024）** 从 prompt 末端 observation window 推断各 attention head 的重要位置；16K 输入上报告 3.6× generation speed、8.2× memory efficiency，并在 16 个长序列数据集保持相近性能。[论文](https://proceedings.neurips.cc/paper_files/paper/2024/hash/28ab418242603e0f7323e54185d19bde-Abstract-Conference.html)
- 一项 Findings of EMNLP 2024 综合 benchmark 将 KV 量化、token dropping、prompt compression 等 10 多种方法放在七类长上下文任务上比较，说明不同方法的质量—效率交换并不一致。[论文](https://aclanthology.org/2024.findings-emnlp.266/)

这类方法解决的是服务端 GPU 显存和解码吞吐。API 使用者通常无法控制，而且它不会产出可审计的“任务摘要”，也不会解决跨 session 记忆。

## 六、证据等级总表

| 结论 | 证据强度 | 原因 |
|---|---|---|
| 长上下文会出现位置偏差和有效利用率下降 | 强 | 同行评审研究、多个模型与任务重复观察 |
| query-aware 的 RAG/prompt 压缩可显著省 token | 强但任务依赖 | 多篇同行评审论文；主要验证 QA/摘要，不是开放式 Agent |
| 长时工具 Agent 应清理陈旧工具结果 | 中—强 | 厂商部署与内部 A/B 明确；独立生产复现较少 |
| 生成式历史 compaction 能无限期无损续跑 | 弱 | 摘要天然有损；官方自己报告交接模糊和需要外部进度状态 |
| 结构化状态 + 外部可回读原文比纯滚动摘要稳 | 中 | 多个工程体系收敛到该架构，MemGPT/Agent 研究支持；缺统一大规模 benchmark |
| KV-cache 压缩可降低推理显存和提高吞吐 | 强 | NeurIPS/ACL/EMNLP 有实现与多任务测量；但属于模型服务层 |

## 七、建议怎样落地与验证

### 推荐的 MVP 顺序

1. **先做可观测性：** 每步记录输入 token、各上下文来源占比、cache hit、延迟、费用和任务结果。
2. **先清确定无用的内容：** 大工具结果、重复文件读取、已结束分支；原文保存在外部，只在窗口中保留 ID、短抽取和来源。
3. **建立结构化 task state：** 目标、约束、决定、完成项、下一步、artifact、错误与不确定项独立存储并版本化。
4. **再加历史摘要：** 只摘要旧段，保留近期完整回合；在里程碑或 60%—75% 窗口附近触发，具体阈值由实测决定。
5. **按需检索旧材料：** 先用 user/project/task/type/time 做过滤，再做关键词或向量检索；命中后返回原记录 ID 和小段原文。
6. **最后才考虑 token 级 compressor：** 适合大量 RAG 文档，不适合直接压硬约束、代码 diff、数值、ID 和工具协议。
7. **KV-cache 交给模型服务层：** 除非自托管模型，否则不应和应用层 memory/compaction 混在一个设计里。

### 必须做的 A/B

用真实 Agent 任务构建四组：

1. 全历史基线；
2. 只截断最旧消息；
3. 纯滚动摘要；
4. 分层方案：结构化状态 + 工具结果外置 + 旧历史摘要 + 按需回读。

至少测：

- 端到端任务成功率，而不只测摘要相似度；
- 对目标、硬约束、数字、路径、实体、否定条件的精确保持率；
- 中断后续跑成功率；
- 单次和全程 input/output token、费用、首 token 与总延迟；
- compaction 次数、失败率、平均压缩比；
- 重复压缩 1、3、5 次后的事实漂移；
- “早期看似无关、后期变关键”的反事实测试；
- 原材料回读是否成功、是否引用正确记录。

上线门槛应同时满足：任务成功率不显著下降、硬约束零静默丢失、长任务总成本下降。只证明 token 变少，不足以证明机制有用。

## 最终判断

**机制上：** 上下文感知压缩是一个控制系统，不只是 summarization prompt。它需要感知预算、当前任务、信息类型和可恢复性，在摘要、裁剪、外置、检索之间选择。

**效果上：** 对长时、工具密集 Agent 很有价值；对短会话不一定划算。最确定的收益是避免超窗和减少重复 token，质量提升取决于能否去掉噪声而不丢未来关键状态。

**验证上：** 工程采用已经成熟，公开的独立学术验证正在形成。RAG/prompt/KV 压缩的学术证据较强；真正的 Agent 轨迹 compaction 证据仍偏新，不能用厂商内部数字替代自己的端到端评测。

**实施上：** 优先建设可恢复的外部状态与来源引用，再压缩活动窗口。纯滚动摘要可以做 demo，不应成为长期 Agent 的唯一记忆系统。

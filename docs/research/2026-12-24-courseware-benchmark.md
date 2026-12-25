# ChapterFlow 教程质量对标与首轮样本

核查日期为 2026-12-24。以课程作者的公开正文、课程目录、代码或练习入口为依据，优先选有明确先修、可观察的教学步骤、练习或项目验收的材料。本轮核查了公开材料与实践入口，尚未逐套运行代码、验证所有交互，也未生成 ChapterFlow 对照书稿或测量学习成效。

[ChapterFlow 产品概览](../chapterflow-overview.md)描述的目标是给定读者基础和学习目标，按章生成可连续阅读和跟做的教程。下面的教材为正文、实践和交互提供质量参照。续章核验关注前章术语、案例和产出能否得到复用。

## Datawhale 同系列参照

| 教程 | 在原文能看到什么 | 适合怎么对标 |
| --- | --- | --- |
| [Hello-Agents 第 4 章与习题](https://github.com/datawhalechina/hello-agents/blob/main/docs/chapter4/%E7%AC%AC%E5%9B%9B%E7%AB%A0%20%E6%99%BA%E8%83%BD%E4%BD%93%E7%BB%8F%E5%85%B8%E8%8C%83%E5%BC%8F%E6%9E%84%E5%BB%BA.md#%E4%B9%A0%E9%A2%98) | 实现 ReAct、Plan-and-Solve、Reflection，展示执行过程，章末要求比较、修改实现与迁移到新任务。全书后面还有综合案例和毕业设计。 | 取 ReAct 一节作主参照，检验机制、实现、运行结果和开放练习是否衔接。 [全书目录](https://github.com/datawhalechina/hello-agents#-内容导航) |
| [How-Agentic](https://github.com/datawhalechina/how-agentic) | Hello-Agents 的续作，前四章逐步扩展同一个旅行助手，从 Agent Loop 到工具、上下文、检索与记忆。正文和配套代码分开，可按章配置。 | 最直接的跨章工程对标。对照前两章，检查后续是否复用已讲过的接口和项目成果，并能解释新机制解决的实际问题。 [工具与执行](https://github.com/datawhalechina/how-agentic/blob/main/docs/zh/part01/chapter02.md) |
| [All-in-RAG](https://github.com/datawhalechina/all-in-rag) | 路线从索引构建、检索优化走到生成、评估和项目集成。第 4 章有混合检索，第 6 章专讲评估。 | 对照 RAG 教程能否讲清两种检索分别擅长什么，并用同一查询集展示取舍。 [混合检索](https://github.com/datawhalechina/all-in-rag/blob/main/docs/chapter4/11_hybrid_search.md) |
| [Happy-LLM](https://github.com/datawhalechina/happy-llm) | 从 NLP 和 Transformer 原理走到搭建小型 LLM、训练 Tokenizer、预训练和微调，并提供分章依赖和硬件建议。 | 取第 2 章评公式、张量形状与实现是否一致。训练类案例另核对硬件和环境要求。 |
| [Tiny-Universe](https://github.com/datawhalechina/tiny-universe) | 有手写的 Tiny Agent、Tiny RAG、Tiny Transformer 和 Tiny Eval。 | 选单模块对照最小实现是否暴露关键机制，读者能否逐步跟踪输入输出。 |
| [Wonderful SQL](https://github.com/datawhalechina/wonderful-sql) | 中文课程涵盖 JOIN、子查询、窗口函数，并配章节参考答案入口和综合题。 | 取 JOIN 小节，评表结构、样例数据、查询结果和易错点。 [集合运算与 JOIN](https://github.com/datawhalechina/wonderful-sql/blob/main/ch04_%E9%9B%86%E5%90%88%E8%BF%90%E7%AE%97.md) |
| [EasyRL《蘑菇书》](https://github.com/datawhalechina/easy-rl) | 目录将正文、章末习题、项目和 Notebook 并列，表格型方法一章提供 Q-learning 与 Sarsa 等代码入口。 | 对照公式、状态转移示例、代码更新步骤和课后题能否指向同一个概念。 |
| [Self-LLM](https://github.com/datawhalechina/self-llm) | 按模型组织部署、推理和微调。 | 适合对标版本、环境、硬件和复现说明。 |

## 本轮优先对标的非 Datawhale 教材

本轮优先挑选完整技术教材。课程应能从具体问题推进到实现，并有实际章节、代码、实验或项目验收可核对。下面按与 ChapterFlow 的贴合程度排序，优先查了正文和配套材料。

| 教程 | 建议先读 | 可以直接用来评什么 |
| --- | --- | --- |
| [《从零开始学 AI Agent》](https://github.com/Haozhe-Xing/agent_learning/blob/main/README_ZH.md) | 有 26 章双语正文、离线项目和交互演示。第 8.7 节用 SQLite 讲跨进程恢复，第 12.5 节用售后工单项目复用该机制。 [跨进程恢复](https://haozhe-xing.github.io/agent_learning/zh/chapter_harness/07_resumable_tasks.html) · [客服项目](https://haozhe-xing.github.io/agent_learning/zh/chapter_langchain/05_practice_customer_service.html) | **互动教材主参照。** 检查正文、演示和运行输出能否解释同一个机制，以及后续实战能否复用前章知识。 |
| [邱锡鹏《大模型与智能体》](https://github.com/nndl/llm-beginner) | 出版前电子稿配六个独立编程任务，从 Transformer、mini-GPT 走到 RAG、工具调用和编程 Agent。先看 RAG 任务的测试问答、接口和自检方法。 [RAG 实验](https://github.com/nndl/llm-beginner/blob/master/task-4-rag/README.md) | **中文技术教材和作业参照。** 检查正文解释能否转成实现规格、测试数据、指标和对照实验。书稿仍在修订，正式比较时记录电子稿版本。 |
| [《从零手写 Agent Harness》](https://github.com/kittimzhe/build-agent-harness-from-scratch) | 第 12 章做断点恢复，第 17 章的深度研究助手复用这些机制，通过脚本模型、假搜索引擎展示规划、检索、综合，以及 checkpoint、笔记与 trace。 [深度研究助手](https://github.com/kittimzhe/build-agent-harness-from-scratch/blob/main/17-%E5%AE%9E%E6%88%98%E9%A1%B9%E7%9B%AE%E6%B7%B1%E5%BA%A6%E7%A0%94%E7%A9%B6%E5%8A%A9%E6%89%8B.md) | **跨章项目参照。** 检查终章实际接入了哪些前章组件，哪些只是可选扩展，以及每个关键行为能否用输出文件验证。 |
| [Learn Claude Code 中文版](https://github.com/shareAI-lab/learn-claude-code/blob/main/README-zh.md) | 从循环和工具逐步加机制，第 15 课再集成。第 8 课把上下文压缩讲到工具调用配对、最近结果保护和归档回读。 [第 8 课](https://github.com/shareAI-lab/learn-claude-code/blob/main/s08_context_compact/README.md) | **工程机制小节参照。** 同一节覆盖问题、关键实现与失败边界。正式采用时锁定修订版，仓库目录有新旧课程编号映射。 |
| [TinyTorch](https://mlsysbook.ai/tinytorch/preface.html) | 从张量和自动微分逐步搭建同一个框架，Attention 模块标明所需的前置模块，后续实验复用读者自己的量化与 KV cache 实现。 [Attention 模块](https://mlsysbook.ai/tinytorch/modules/12_attention.html) · [综合实验](https://mlsysbook.ai/tinytorch/milestones/06_mlperf.html) | **跨章依赖和硬验收参照。** 终章先核对实现正确性，再测内存和延迟。可以借鉴这种验收顺序设计 ChapterFlow 的工程类练习。 |
| [LLM Zoomcamp](https://github.com/DataTalksClub/llm-zoomcamp) | 从关键词检索、工具调用、向量检索走到评估、监控和综合 RAG 项目，课程含视频与 GitHub 作业。 [结课项目评分表](https://github.com/DataTalksClub/llm-zoomcamp/blob/main/project.md) | **项目评分参照。** 评分表分别列出检索评估、生成评估、可复现性和监控的明确条件，适合改写成自有评测条目。 |
| [Sebastian Raschka 的 LLMs from Scratch](https://sebastianraschka.com/llms-from-scratch/) | 从分词、注意力和 GPT 实现走到预训练与微调。作者的公开代码库提供按章 Notebook、练习解答和补充实验。 [Attention Notebook](https://github.com/rasbt/LLMs-from-scratch/blob/main/ch03/01_main-chapter-code/ch03.ipynb) · [练习解答](https://github.com/rasbt/LLMs-from-scratch/blob/main/ch03/01_main-chapter-code/exercise-solutions.ipynb) | **原理到代码的参照。** 可检查单章公式、形状、代码与输出的对应关系。公开代码和视频可用，完整出版正文需另行获取。 |

## 首轮建议用两个题目

| 学习任务 | 人工参照 | ChapterFlow 的核验点 |
| --- | --- | --- |
| **写一个可断点续跑的研究助手。** 学习者会 Python 和基本工具调用。用三章实现最小流程、持久化进度、从中断恢复。 | 《从零开始学 AI Agent》的离线练习、《从零手写 Agent Harness》第 12 和 17 章，另用 How-Agentic 对照贯穿项目的连贯性。 | 给固定搜索数据和确定性模型桩。在一个步骤写入后中断，从新进程继续。用独立检查确认已完成副作用只发生一次、检索笔记仍可供合成、步骤顺序可从 trace 查回。 |
| **说明一次 RAG 检索改动是否有效。** 学习者会基本 Python，理解关键词检索，第一次做量化比较。 | 《大模型与智能体》任务四、All-in-RAG 检索章节、LLM Zoomcamp 结课评分表。 | 固定自制小语料和带标准文档 ID 的问题集，对照两种切分或重排策略。分别检查检索排名和答案是否受证据支持，报告例外及条件。 |

按[现有章节评测](2026-12-15-chapter-text-evaluation.md)评价事实准确、目标匹配、讲解质量和阅读体验。对照节选和生成章节使用相近的目标、先修与阅读时长，盲评时记录具体证据。为代码、交互和跨章衔接另存独立核验结果。教程给出质量参照，用原创建题与独立预期输出验证生成内容，学习成效需要学习者参与。本轮已检查来源与配套入口，尚未运行示例或生成对照章。

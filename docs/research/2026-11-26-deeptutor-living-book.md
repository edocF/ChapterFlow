# DeepTutor Living Book 源码调研

调研日期 2026-11-26。查阅官方 Books 文档和 DeepTutor v1.7.4（提交 `341af37`）源码，未部署运行。Book Engine 从 v1.2.0 开始发布。 [Books 官方文档](https://docs.deeptutor.info/explore/book/) · [v1.2.0 发布说明](https://github.com/HKUDS/DeepTutor/releases/tag/v1.2.0#book-engine--multi-agent-living-book-compiler) · [v1.7.4 发布说明](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.4)

## 它做的是什么

DeepTutor 的 **Learning → Books** 可以把选定资料做成一本可阅读、可做题、可逐页聊天、可修改的电子书。用户选择主题和资料，先确认教学提案，再确认整本目录。之后可以让后台把所有章节写完，也可以采用按需模式，正文页打开时再生成。两种模式都从确认过的目录出发。 [官方创建流程](https://docs.deeptutor.info/explore/book/#creation-flow) · [引擎入口](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L5-L36)

## 一本书怎么生成

BookEngine 按阶段调度提案、检索、骨架合成、页面规划和块生成，并把章目标、资料范围和生成深度传给相应模块。 [BookEngine 的调度入口](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L1-L36)

1. **先出提案。** 用户提供学习意图，可选知识库、笔记、题库或聊天历史。后端保留输入快照，`IdeationAgent` 先产出 `BookProposal`，界面允许用户编辑并确认。 [创建书稿](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L469-L552) · [确认提案界面](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/components/BookCreator.tsx#L314-L337)
2. **先确定全书骨架。** 确认提案后，`SourceExplorer` 设计检索查询、并行查知识库并纳入其他选定材料。随后 `SpineSynthesizer` 生成章节、学习目标、概念图，按需进行草稿审查和修订。用户可以再调整目录，确认之后才启动正文生成。 [资料探索和骨架生成](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L562-L703) · [草稿、审查和修订](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/agents/spine_synthesizer.py#L119-L183)
3. **按页规划，再逐块写。** 确认目录后，后端为章节创建待生成的页面记录，并建立导读页。需要写某页时，`PagePlanner` 根据章目标、资料、深度和允许的块类型排出内容顺序。接着 `BookCompiler` 按类型找对应生成器，比如正文、测验、图示各有自己的生成逻辑。它支持逐块保存、发出进度事件、重试和保留部分成功的页面。 [确认目录与创建页面](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L896-L999) · [规划内容块](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/compiler.py#L402-L449) · [逐块生成与保存](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/compiler.py#L265-L345) · [页面完成状态](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/compiler.py#L454-L471)

### 「逐章」究竟是什么意思

- **生成全部章节**是界面的默认选项。待生成页面进入每本书的队列，由后台 worker 处理，读者可以先看已生成内容。 [默认值](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/components/SpineEditor.tsx#L130-L134) · [队列与同页请求合并](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L22-L36)
- **First chapter only** 保留全书目录，后面的页面首次打开时按需触发生成。翻到某页时，前端可请求编译该页，章主题和学习目标已经存在于 `Spine` 中。 [两种生成选项](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/components/SpineEditor.tsx#L561-L601) · [打开页面触发编译](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/BooksRoute.tsx#L683-L703) · [编译时读取既定章节](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L1321-L1346)

有一个界面细节值得区分。虽然按钮叫「只生成第一章」，这个版本确认后打开并请求编译的是列表首项。后端会先插入并生成 Overview，已就绪的页面直接返回，所以点击确认并不能保证第一篇正文立即开写。 [确认后打开首个页面](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/BooksRoute.tsx#L608-L634) · [预先生成导读](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L930-L974) · [已就绪页面直接返回](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L1285-L1315)

## 它怎么做到可互动、可编辑

- **前端按块类型渲染。** `Spine → Chapter → Page → Block` 是书的结构。块有类型、生成参数和内容数据，前端用自己的 `BlockRenderer` 分发给 React 组件。正文、测验卡、闪卡、概念图、时间线等共用这一套机制。互动 HTML 是其中一种独立块，走项目共用的可视化沙箱查看器。 [书、页、块的数据定义](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/models.py#L342-L478) · [组件分发](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/components/blocks/BlockRenderer.tsx#L158-L224) · [互动 HTML 渲染](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/components/blocks/InteractiveBlock.tsx#L13-L76) · [官方阅读体验](https://docs.deeptutor.info/explore/book/#the-reading-experience)
- **Page Chat 知道读者在哪一页。** 对话请求携带书 ID、页 ID 和知识库，读者可以就这一页追问。有编辑权限时还可以预览、应用或撤销编辑。章节和块也支持单独增删、换类型或重生成。 [Page Chat 请求](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/components/BookChatPanel.tsx#L499-L515) · [书稿编辑预览与撤销](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/api/routers/book.py#L2015-L2057) · [块级编辑接口](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/api/routers/book.py#L952-L1108)
- **书稿与个人学习记录分开。** 目录、输入快照和各页内容分别存储。读者有独立的进度、学习摘录和逐页会话关联。生成暂停时保留已生成的内容，恢复时从未完成的页继续。同页并发生成请求会合并。 [书稿存储](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/storage.py#L1-L19) · [读者个人记录](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/learning_overlay.py#L36-L69) · [暂停与恢复](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L1035-L1135) · [同页生成合并](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L1218-L1271)

## 答题会改变下一章吗

**Book 会记录掌握线索，并提供当前页补弱。** 提交测验后，按每题最近一次作答计算正确题数和薄弱章节。答错后，读者可以主动点击“加练习”，系统在当前页追加易错点提示、例题式解释和两道较简单的题。它还会把符合条件的测验同步到学习记录，已验证的选择题结果可关联 Mastery Path 的知识点。 [最新作答与薄弱章节](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/progress.py#L38-L106) · [主动触发补弱](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/BooksRoute.tsx#L885-L942) · [当前页补弱实现](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L2346-L2400) · [测验与 Mastery 证据关联](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/api/routers/book.py#L1259-L1375)

**在查到的 Book 主流程里，答题不会自动重选下一章。** 翻页编译从已有目录读取该章目标，使用知识库、语言、深度和资料探索结果完成内容计划。调用链没有把上一章作答或薄弱章节传给编译器，也没有在提交作答后调用目录生成。这里的按需模式决定的是**什么时候写**，目录确认决定的是**写什么**。DeepTutor 另有独立的 Mastery Path 学习活动。 [页面编译入口](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L1285-L1346) · [编译器输入](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/compiler.py#L152-L202) · [测验提交入口](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/api/routers/book.py#L1259-L1375) · [Mastery Path 官方文档](https://docs.deeptutor.info/explore/mastery-path/)

## 对 ChapterFlow 的参考

DeepTutor 里更接近 ChapterFlow 学习规划的是独立的 **Mastery Path**。它可以引用 Books 作为材料，由导师询问已有基础、共同设计路线，并用掌握证据控制进度。它把改路线放在 Outline 模式，由用户审阅。这个模式和 Book 的翻页生成各有自己的入口。 [Mastery Path 的建图和学习流程](https://docs.deeptutor.info/explore/mastery-path/#build-a-path)

- **章节包可以细到块。** 两个项目都可以让书稿保存为结构化数据，再交给前端组件。DeepTutor 额外示范了按块编辑、重生成、保存生成进度，以及通过页 ID 把聊天绑定到阅读位置。ChapterFlow 首版可以继续用现有组件和整章校验交付策略。 [组件分发](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/web/app/%28workspace%29/learning/books/components/blocks/BlockRenderer.tsx#L158-L224) · [ChapterFlow 概述](../chapterflow-overview.md)
- **保留 ChapterFlow 的反馈闭环。** DeepTutor 这条链路适合参考怎么把一章做出来。ChapterFlow 的规划节点要先处理上一章的作答和反馈，再决定是否改路线、补前置或跳过，并把明确的本章目标交给独立的 ReAct 写章节点。验收时可以让两个学习者学完同一章、给出不同的答案，再看他们下一章的目标或练习有没有实际变化。 [ChapterFlow 概述](../chapterflow-overview.md) · [DeepTutor 的页面编译入口](https://github.com/HKUDS/DeepTutor/blob/341af371bf8143b2da3569084edf8e6cb46d7404/deeptutor/book/engine.py#L1321-L1346)

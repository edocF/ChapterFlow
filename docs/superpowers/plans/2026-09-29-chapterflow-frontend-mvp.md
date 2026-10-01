# ChapterFlow 前端 MVP 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从空目录实现一个可运行的 ChapterFlow 前端纵切，展示 Codex 风格三栏工作台、由 `json-render` JSON 驱动的章节、可作答互动和学习事件采集。

**Architecture:** 本计划只实现 `frontend/` 下的 Vite + React + TypeScript 单页应用；未来 Python 后端独立放入根目录 `backend/`，不得混入 React 工程。Chapter Package 经过独立适配与校验层后交给 `json-render` Registry；教学组件只产生统一事件，不直接修改 Roadmap 或掌握状态。前后端最终通过根目录 `contracts/` 中的 JSON Schema / OpenAPI 对接。MVP 使用本地样例数据和 `localStorage` 验证浏览器边界，便于后续替换为真实 Python API。

**Tech Stack:** Node 18、Vite 5、React 19、TypeScript、`@json-render/core@0.21.0`、`@json-render/react@0.21.0`、Zod 4、Vitest、Testing Library、原生 CSS。

**Spec:** `docs/design/frontend-design.md`

## Global Constraints

- 只实现创建学习任务、章节学习、学习进度三个一级界面。
- Agent 只能通过 Catalog 中的组件和语义 Props 组织章节；不接受任意 HTML、CSS、JavaScript 或 iframe。
- Chapter Package 是产品协议，`render_spec` 通过适配层进入 Renderer。
- 正确答案和评分规则不得放进下发给 Renderer 的题目 Props。
- 默认跟随系统深浅主题，支持用户手动切换。
- 桌面端使用 Codex 式三栏工作台；移动端完整降级为单列和抽屉。
- 首版不实现真实后端、Agent 生成、沙箱、音频、视频、复杂图表或流式章节发布。
- 当前目录不是 Git 仓库，因此本计划不执行提交步骤；每个任务以完整测试命令作为检查点。

## Review Focus

- 非法组件名、失效 children 或错误 Props 必须在渲染前产生可理解的校验结果，而不是白屏。
- 正确答案不能从浏览器使用的 `render_spec` 中读到，评分只通过独立 assessment 输入完成。
- 刷新页面后未提交答案、主题选择和侧栏状态应恢复，损坏的本地数据应安全回退。
- 键盘用户应能作答选择、排序和配对题，不能依赖拖拽。
- 小屏下左右侧栏不得挤压正文或遮挡底部输入框。

---

## 文件结构

```text
frontend/package.json                       前端依赖与脚本
frontend/vite.config.ts                    Vite 与 Vitest 配置
frontend/src/main.tsx                      React 入口
frontend/src/app/App.tsx                   页面状态和一级界面切换
frontend/src/app/AppShell.tsx              顶栏、三栏、底部输入框与响应式抽屉
frontend/src/app/sample-data.ts            三种主题的样例 Chapter Package 与 Roadmap
frontend/src/chapter/catalog.ts            json-render Catalog 与 Zod Props
frontend/src/chapter/registry.tsx          Catalog 类型到 React 组件的映射
frontend/src/chapter/package-schema.ts     前端运行时 Chapter Package 校验
frontend/src/chapter/adapter.ts            校验并提取 render_spec
frontend/src/chapter/ChapterRenderer.tsx   Providers、Renderer 与错误降级
frontend/src/components/content/*          布局和内容教学组件
frontend/src/components/interactive/*      互动教学组件
frontend/src/components/system/*           主题、进度、保存和抽屉控件
frontend/src/events/learning-events.ts     统一事件类型和构造函数
frontend/src/events/event-store.ts         localStorage 事件队列与草稿保存
frontend/src/pages/*                       创建、章节、学习进度三个页面
frontend/src/styles/*                      主题 Token 和响应式样式
frontend/src/test/*                        测试环境和测试工具
contracts/                                 未来前后端共享 JSON Schema / OpenAPI
backend/                                   未来独立 Python 后端（当前不创建）
```

## Task 1：工程基础、主题与工作台 Shell

**Files:**
- Create: `package.json`, `tsconfig.json`, `tsconfig.app.json`, `vite.config.ts`, `index.html`
- Create: `src/main.tsx`, `src/app/App.tsx`, `src/app/AppShell.tsx`
- Create: `src/components/system/ThemeToggle.tsx`, `src/components/system/DrawerToggle.tsx`
- Create: `src/styles/tokens.css`, `src/styles/global.css`
- Test: `src/app/AppShell.test.tsx`, `src/components/system/ThemeToggle.test.tsx`

**Interfaces:**
- Produces: `AppShell({ left, main, right, composer })`, `ThemeToggle()`, `Theme = "light" | "dark" | "system"`。
- Produces: npm scripts `dev`, `test`, `test:run`, `build`, `typecheck`。

- [ ] **Step 1: 写 Shell 和主题的失败测试**

断言三栏均有可访问名称、左右栏可以折叠、主题切换写入 `localStorage`，损坏的主题值回退为 `system`。

- [ ] **Step 2: 运行测试并确认因组件不存在而失败**

Run: `npm test -- src/app/AppShell.test.tsx src/components/system/ThemeToggle.test.tsx`

- [ ] **Step 3: 建立 Vite/React/TypeScript 测试工程**

使用 Vite 5 以兼容当前 Node 18；安装并固定 React 19、json-render 0.21、Zod 4 和测试依赖，生成锁文件。

- [ ] **Step 4: 实现 Token、主题状态和三栏 Shell**

按设计稿落实 248px 左栏、弹性中栏、288px 右栏、底部 Composer 位置及折叠状态；移动端控件先提供语义结构，完整样式在 Task 4 收口。

- [ ] **Step 5: 运行任务测试和全量测试**

Run: `npm run test:run`

Expected: Shell 和主题测试通过，无控制台错误。

## Task 2：Chapter Package、Catalog 与内容组件

**Files:**
- Create: `src/chapter/package-schema.ts`, `src/chapter/catalog.ts`, `src/chapter/adapter.ts`
- Create: `src/chapter/registry.tsx`, `src/chapter/ChapterRenderer.tsx`
- Create: `src/components/content/ChapterRoot.tsx`, `Section.tsx`, `Stack.tsx`, `Columns.tsx`, `Divider.tsx`
- Create: `src/components/content/RichText.tsx`, `Concept.tsx`, `Example.tsx`, `Callout.tsx`, `Quote.tsx`, `ChapterImage.tsx`, `CodeBlock.tsx`, `Formula.tsx`, `SourceList.tsx`
- Test: `src/chapter/adapter.test.ts`, `src/chapter/ChapterRenderer.test.tsx`, `src/components/content/ChapterImage.test.tsx`

**Interfaces:**
- Consumes: `AppShell` 的中栏插槽。
- Produces: `parseChapterPackage(input: unknown): ChapterPackageResult`，成功结果含 `chapter` 与 `renderSpec`，失败结果含稳定的字段路径和中文错误。
- Produces: `ChapterRenderer({ chapter, assessment, onEvent })`。

- [ ] **Step 1: 写 Chapter Package 校验失败测试**

覆盖合法 Spec、未知组件、错误 Props、失效 child、循环 children、非 `ChapterRoot` 根节点，以及题目 Props 中偷带 `correctAnswer`。

- [ ] **Step 2: 运行校验测试并确认因 Schema/Adapter 不存在而失败**

Run: `npm test -- src/chapter/adapter.test.ts`

- [ ] **Step 3: 实现 Package Schema、Catalog 和 Adapter**

Catalog 注册设计稿中的布局、内容、互动组件；Adapter 先执行产品级安全检查，再调用 json-render 约束所需的结构校验。返回判别联合类型，不向调用方抛出不可解释异常。

- [ ] **Step 4: 运行校验测试并确认通过**

Run: `npm test -- src/chapter/adapter.test.ts`

- [ ] **Step 5: 写内容渲染和图片降级失败测试**

断言真实 `render_spec` 能渲染章节标题、正文、例子和图片；图片加载失败后显示替代文字、说明和署名，不卸载章节。

- [ ] **Step 6: 运行渲染测试并确认因 Registry/组件不存在而失败**

Run: `npm test -- src/chapter/ChapterRenderer.test.tsx src/components/content/ChapterImage.test.tsx`

- [ ] **Step 7: 实现 Registry、Renderer 和内容组件**

`RichText` 只支持安全 Markdown 子集；不启用原始 HTML。组件只接收语义 Props，视觉全部来自产品 CSS。

- [ ] **Step 8: 运行任务测试和全量测试**

Run: `npm run test:run`

Expected: Package 边界、内容渲染和媒体降级全部通过。

## Task 3：互动组件、独立评分与本地事件队列

**Files:**
- Create: `src/events/learning-events.ts`, `src/events/event-store.ts`
- Create: `src/components/interactive/ChoiceQuestion.tsx`, `ShortAnswer.tsx`, `OrderingTask.tsx`, `MatchingTask.tsx`
- Create: `src/components/interactive/Hint.tsx`, `InlineFeedback.tsx`, `SynthesisTask.tsx`, `ConfidenceCheck.tsx`, `ChapterFeedback.tsx`
- Test: `src/events/event-store.test.ts`, `src/components/interactive/ChoiceQuestion.test.tsx`, `OrderingTask.test.tsx`, `MatchingTask.test.tsx`, `ChapterFeedback.test.tsx`

**Interfaces:**
- Consumes: `assessment[interaction_id]` 受保护评分数据和 `ChapterRenderer.onEvent`。
- Produces: `LearningEvent`、`createLearningEvent(input)`、`eventStore.append(event)`、`draftStore.load/save(key, value)`。
- Produces: 每个互动组件统一调用 `onEvent(type, interactionId, payload)`，不修改全局掌握状态。

- [ ] **Step 1: 写事件与草稿恢复失败测试**

断言事件含唯一 ID、时间、章节版本和尝试次数；队列按写入顺序恢复；损坏 JSON 被隔离并返回空状态；未提交答案刷新后可恢复。

- [ ] **Step 2: 运行事件测试并确认因 Store 不存在而失败**

Run: `npm test -- src/events/event-store.test.ts`

- [ ] **Step 3: 实现事件模型和 localStorage Store**

把浏览器存储封装在小接口后面；测试使用内存实现。事件只描述事实，评分结果也作为事件而非 Roadmap 变更。

- [ ] **Step 4: 写四类互动的失败测试**

覆盖显式提交后才评分、答案不在 Props、提示使用被记录、重试保留首次尝试、开放题显示待验证、排序与配对可用按钮和键盘完成。

- [ ] **Step 5: 运行互动测试并确认因组件不存在而失败**

Run: `npm test -- src/components/interactive`

- [ ] **Step 6: 实现互动组件并接入 Registry**

评分函数接收独立 assessment；选择、排序和配对在本地可确定评分，开放题只提交待后端判断事件。所有反馈区使用合适的 `aria-live`。

- [ ] **Step 7: 运行任务测试和全量测试**

Run: `npm run test:run`

Expected: 互动、评分隔离、事件和恢复测试全部通过。

## Task 4：三个页面、样例章节与响应式收口

**Files:**
- Create: `src/app/sample-data.ts`
- Create: `src/pages/CreateTaskPage.tsx`, `src/pages/ChapterPage.tsx`, `src/pages/ProgressPage.tsx`
- Create: `src/components/system/ChapterProgress.tsx`, `SaveState.tsx`, `ResumeBanner.tsx`, `UnsupportedBlock.tsx`
- Modify: `src/app/App.tsx`, `src/app/AppShell.tsx`, `src/styles/global.css`
- Test: `src/app/App.test.tsx`, `src/pages/CreateTaskPage.test.tsx`, `src/pages/ProgressPage.test.tsx`

**Interfaces:**
- Consumes: `ChapterRenderer`、事件 Store、Shell。
- Produces: 可切换的创建、章节、进度界面；提供概念知识、实操技能、语言学习三份样例 Package 验证 Catalog 通用性。

- [ ] **Step 1: 写页面流程失败测试**

断言创建页能进入逐题诊断演示、章节页能完成至少一次互动并记录事件、进度页分别展示内容状态与用户状态、暂停后出现恢复摘要。

- [ ] **Step 2: 运行页面测试并确认因页面不存在而失败**

Run: `npm test -- src/app/App.test.tsx src/pages`

- [ ] **Step 3: 实现三个页面和三份样例数据**

默认打开完整章节工作台；顶部导航允许切换创建和进度视图。所有 Agent/后端行为使用明确标注的本地演示数据，不伪装成已连接服务。

- [ ] **Step 4: 完成桌面、平板和移动端样式**

落实设计稿断点：`≥1280px` 三栏、`768～1279px` 抽屉、`<768px` 单列；尊重 `prefers-reduced-motion`，确保 200% 文本缩放不丢主要操作。

- [ ] **Step 5: 运行单元测试、类型检查和生产构建**

Run: `npm run test:run`

Run: `npm run typecheck`

Run: `npm run build`

Expected: 三条命令退出码均为 0，无警告和未处理异常。

- [ ] **Step 6: 启动应用并进行视觉与交互验收**

使用浏览器分别检查 1440px、1024px 和 390px 宽度；完成主题切换、侧栏折叠、一次选择题、一次排序题、章节反馈和刷新恢复。

- [ ] **Step 7: 对照设计稿逐项复核范围**

确认没有引入任意代码执行、音视频、真实后端假接口或 Catalog 外样式控制；记录仍由后端阶段实现的边界。


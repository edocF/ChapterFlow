# 结构化章节渲染开源方案选型

调研日期：2026-09-28

这份调研只回答当前问题：Agent 生成结构化章节块、前端使用固定组件渲染、暂时不允许 Agent 生成代码时，现成开源项目里哪一个最适合 ChapterFlow。

资料只采用官方文档、官方 GitHub 仓库、许可证和发布记录。下面会把官方事实和基于这些事实做出的判断分开说明。

## 先说结论

我建议 MVP 采用 **Vercel Labs 的 json-render**，而不是 H5P、Tiptap、BlockNote 或 Editor.js。

原因很直接：json-render 本身就是为这种分工设计的：

1. 产品先定义 Agent 可以使用的组件目录，例如正文、图片、单选题、排序题和总结。
2. 每个组件的参数都用 Schema 限定。
3. Agent 只生成符合目录的 JSON。
4. 前端把 JSON 中的组件名映射到产品自己写好的 React 组件。
5. Agent 不能输出任意代码，也不能调用目录之外的组件。

这与 ChapterFlow 已经确定的方向几乎一致。json-render 官方对自己的定义也是：开发者定义组件和动作目录，AI 生成受目录约束的 JSON，前端使用自己实现的组件原生渲染，不使用 iframe、不执行模型生成的代码。[json-render 官方介绍](https://json-render.dev/docs)、[官方 GitHub](https://github.com/vercel-labs/json-render)

但这个推荐有一个明确条件：**MVP 要锁定具体版本，并在 json-render 外面保留一层很薄的 ChapterFlow 适配层。** 它目前仍是 `0.x` 版本，更新快，也发生过破坏性修改，不适合让 ChapterFlow 的数据库格式直接等同于它的内部格式。[json-render 发布记录](https://github.com/vercel-labs/json-render/releases)

如果项目最看重“底层已经经过多年验证，宁可自己多写一些 Agent 适配代码”，第二选择是 Tiptap。它更成熟，但它首先是富文本编辑器框架，不是为 Agent 生成 UI 设计的。

## json-render 到底提供什么

json-render 不是现成电子书，也不替我们提供教学组件。它提供的是中间这一层：

```text
ChapterFlow 定义可用组件
        ↓
把组件参数和使用说明交给 Agent
        ↓
Agent 生成受约束的 JSON 章节结构
        ↓
json-render 检查并读取 JSON
        ↓
调用 ChapterFlow 自己的 React 组件
```

官方把组件目录称为 `catalog`，把组件的真实前端实现映射称为 `registry`。组件参数通过 Zod 定义，目录也能定义允许触发的动作。Agent 最终生成的是一棵带 `type`、`props` 和 `children` 的 JSON 树。[json-render Quick Start](https://json-render.dev/docs)

对于 ChapterFlow，可以把目录控制在下面这些内容：

- `RichText`：正文，内容使用受限 Markdown；
- `Image`：图片、说明文字和来源；
- `Callout`：定义、提示、警告和重点；
- `SingleChoice`：单选题；
- `MultipleChoice`：多选题；
- `Ordering`：排序题；
- `Matching`：配对题；
- `ShortAnswer`：简答题；
- `ChapterSummary`：章节总结；
- `Sources`：关键资料来源。

Agent 只决定组件顺序、嵌套关系和组件参数。字体、颜色、移动端适配、按钮行为、答案提交、重试、提示以及学习证据上报，仍由 ChapterFlow 的前端组件决定。

这里必须把边界说透：json-render **没有内置单选题、排序题、配对题或简答题**。这些固定教学组件仍要由 ChapterFlow 开发一次。它省掉的是另外一层工作：不用再自行设计“模型可以用哪些组件、每种组件参数是否合法、JSON 怎样安全映射到 React 组件、动作怎样受控触发”这一整套通用连接机制。

章节的 Roadmap 节点、评估 Rubric、Chapter Handoff 和预计学习时长不必全塞进 json-render 的 UI 树。它们应该继续保存在 Chapter Package 的外围。json-render 只负责其中“用户实际看到和操作的章节内容”。

## 为什么它比四个传统候选更贴合

### H5P

#### 市面上已经做到什么

H5P 是这批候选里教育功能最完整的。它已经有 Interactive Book，以及选择题、拖拽、填空、热点、互动视频、分支情境等大量内容类型。Interactive Book 官方仓库把它定义为“以页面和分节展示内容的互动书”。[H5P Interactive Book](https://github.com/h5p/h5p-interactive-book)、[H5P 内容类型](https://h5p.org/content-types-and-applications)

H5P 的内容类型用 `semantics.json` 声明允许的字段。官方说明，这份语义定义既用于自动生成编辑表单，也用于在内容进入运行时前验证数据。用户互动还可以通过 xAPI 事件向宿主平台报告分数、完成和其他行为。[H5P Semantics](https://h5p.org/semantics)、[H5P 与 xAPI](https://h5p.org/node/2397)

#### 稳定性和活跃度

H5P 已经是成熟教育生态，不是实验项目。官方 GitHub 组织包含 150 多个仓库，Interactive Book、拖拽、判断题、WordPress 集成和 PHP 核心库在 2026 年 9 月仍有更新。[H5P 官方 GitHub 组织](https://github.com/h5p)

许可证不是一个简单的“全部 MIT”。许多具体内容类型，包括 Interactive Book 和 Multi Choice，使用 MIT；通用 PHP 核心库使用 GPL-3.0。实际集成前必须按采用的仓库逐一确认。[H5P Interactive Book library.json](https://github.com/h5p/h5p-interactive-book/blob/master/library.json)、[H5P PHP library](https://github.com/h5p/h5p-php-library)

#### 展现范围和自由度

现成教育互动范围最大，尤其适合传统 LMS。固定内容类型虽然限制了自由创作，但类型数量已经很多；还可以自行开发新的 H5P Library。

它的问题是整体运行方式比较重。H5P 内容是内容包、媒体、内容类型 Library、编辑器依赖和运行时依赖的组合，宿主平台还要实现集成接口。Interactive Book 官方配置以 iframe 为嵌入方式；xAPI 的官方说明也指出，从外部网站 iframe 嵌入时，宿主页不能直接监听内部学习事件，内容与监听代码需要在同一站点托管。[H5P 文件规范](https://h5p.org/node/2463)、[H5P PHP library 集成说明](https://github.com/h5p/h5p-php-library)、[H5P 与 xAPI](https://h5p.org/node/2397)

#### 对 ChapterFlow 的判断

H5P 适合“快速嵌入一个成熟互动活动”，不适合直接成为 ChapterFlow 的章节数据层。为了用上它，项目会被迫接受 H5P 的包格式、Library 依赖、运行时和事件体系。Agent 也需要生成每种 H5P Library 各自的深层参数，而不是生成一份干净、统一的 Chapter Package。

它可以留作后续的外部互动资源，但不建议作为 MVP 的核心渲染框架。

### Tiptap

#### 市面上已经做到什么

Tiptap 是建立在 ProseMirror 上的 Headless 富文本编辑器框架。官方开源核心使用 MIT 许可证。它把文档保存为受 Schema 约束的 JSON 节点树，可以通过扩展增加新的 Node 和 Mark。[Tiptap 核心概念](https://tiptap.dev/docs/editor/core-concepts/introduction)、[Tiptap Schema](https://tiptap.dev/docs/editor/core-concepts/schema)、[Tiptap 官方仓库](https://github.com/ueberdosis/tiptap)

它不仅能编辑。官方 Static Renderer 可以在不创建编辑器实例的情况下，把 Tiptap JSON 渲染成 HTML、Markdown 或 React 元素；自定义节点可以明确映射到 React 组件。这意味着选择题、配对题和图片完全可以被做成自定义节点。[Tiptap Static Renderer](https://tiptap.dev/docs/editor/api/utilities/static-renderer)、[Tiptap Node Views](https://tiptap.dev/docs/editor/extensions/custom-extensions/node-views)

#### 稳定性和活跃度

Tiptap 是几项候选中最成熟的底层之一。官方仓库截至调研时约有 3.8 万 GitHub Star，2026 年 8 月至 9 月连续发布多个 `3.30.x` 和 `3.31.x` 版本，最新记录为 `v3.31.3`。发布内容包含移动端 Node View、性能和安全修复，维护活跃。[Tiptap 发布记录](https://github.com/ueberdosis/tiptap/releases)

Tiptap 对 JSON 内容的结构检查很强。官方明确说明 JSON 的内容检查是准确的，并会在初始内容不符合 Schema 时产生 `contentError`。这对 Agent 输出尤其有价值。[Tiptap Schema](https://tiptap.dev/docs/editor/core-concepts/schema)

#### 展现范围和自由度

自由度很高。正文、标题、列表、表格、图片、公式等常规内容可以使用扩展；任何 ChapterFlow 固定互动都能做成自定义节点，并用 React 渲染。它也不强迫使用某套 UI。

它不内置教育互动。选择、排序、配对、简答及其评分和事件上报，都要由 ChapterFlow 自己实现为扩展。

代价是 ChapterFlow 需要自己完成 Agent 目录、组件参数说明、动作协议和学习证据事件。Tiptap 的 Schema 解决的是“文档树是否合法”，不是“模型应该怎样选择教学组件”或“某次作答怎样进入学习状态”。

#### 对 ChapterFlow 的判断

Tiptap 是最稳妥的保守方案。若 json-render 的 `0.x` 变化速度无法接受，可以用 Tiptap 的 JSON Schema 和 Static Renderer 自己搭一层 Chapter Catalog。

但对 MVP 来说，它会让我们重复实现 json-render 已经提供的 Agent Catalog、类型化参数、动作和 JSON 渲染衔接。因此它排第二。

### BlockNote

#### 市面上已经做到什么

BlockNote 是基于 React 的块式富文本编辑器，目标是以较少配置得到接近 Notion、Google Docs 或 Coda 的编辑体验。文档原生格式是一组 JSON Block，每个 Block 有 `id`、`type`、`props`、`content` 和 `children`；官方推荐直接存储这份 JSON，因为它是无损格式。[BlockNote 介绍](https://www.blocknotejs.org/docs)、[BlockNote 文档结构](https://www.blocknotejs.org/docs/foundations/document-structure)、[BlockNote 格式互操作](https://www.blocknotejs.org/docs/foundations/supported-formats)

它允许使用 React 创建自定义 Block，并在 Schema 中注册。编辑器也能切换成只读模式。[BlockNote 自定义 Block](https://www.blocknotejs.org/docs/features/custom-schemas/custom-blocks)、[BlockNote 编辑器 API](https://www.blocknotejs.org/docs/reference/editor/overview)

#### 稳定性和活跃度

项目维护非常活跃，官方 GitHub 在 2026-09-22 发布 `v0.55.0`，近期连续发布多个版本。[BlockNote 发布记录](https://github.com/TypeCellOS/BlockNote/releases)

许可证需要注意：官方说明大部分核心代码是 MPL-2.0，可用于闭源商业应用，但如果修改 BlockNote 源文件，需要公开这些修改；`@blocknote/xl-*` 包是 GPL-3.0，无法遵守时需要商业许可证。[BlockNote 官方仓库与许可证说明](https://github.com/TypeCellOS/BlockNote)

#### 展现范围和自由度

作为编辑器，它的开箱体验比 Tiptap 更完整，内置正文、标题、列表、表格、图片、视频和音频等 Block。自定义 React Block 也能承载互动题。

不过它的优势主要是“让人编辑内容”。ChapterFlow 当前的核心是 Agent 生成后给用户阅读和互动，不需要 Notion 式编辑器、斜杠菜单、拖拽编排和协同编辑。为了得到现成编辑体验而接受更厚的 UI 层和许可证细节，收益不大。

它同样不内置教育题型；自带的是文本、列表、表格、图片、音频和视频等通用内容块。选择题等必须做成自定义 React Block。

#### 对 ChapterFlow 的判断

如果未来要让教师或用户手工改写章节，BlockNote 会变得有吸引力；当前 MVP 不需要这种编辑能力，因此不选。

### Editor.js

#### 市面上已经做到什么

Editor.js 是块式编辑器，官方定位是输出干净 JSON 而不是整段 HTML。保存结果包含版本、时间和 Block 数组；每个 Block 有 `id`、`type` 和由对应 Tool 定义的 `data`。[Editor.js 官方仓库](https://github.com/codex-team/editor.js)、[Editor.js 保存格式](https://editorjs.io/saving-data/)

每种 Block 由一个 Tool 插件实现。Tool 负责渲染、保存、可选验证和清理规则，也可以声明支持只读模式。[Editor.js Tools API](https://editorjs.io/tools-api/)

#### 稳定性和活跃度

Editor.js 核心使用 Apache-2.0 许可证。官方仓库在 2026-09-17 发布 `v2.31.7`，2026 年仍有多次维护发布，项目活跃。[Editor.js 官方仓库](https://github.com/codex-team/editor.js)、[Editor.js 发布记录](https://github.com/codex-team/editor.js/releases)

#### 展现范围和自由度

它的结构简单，Agent 容易生成 `type + data` 的块数组。自定义 Tool 可以做任意 DOM 组件，因此理论自由度很高。

实际稳定性取决于每个 Tool。官方只规定 Tool 的基本生命周期，具体数据结构、验证、只读行为和界面由各 Tool 自己负责；官方还明确要求，只有所有启用的 Tool 都支持只读模式，整个编辑器才能进入只读模式。[Editor.js Configuration](https://editorjs.io/configuration/)

官方核心没有教育题型。教育互动需要自行开发 Tool，或采用质量、数据格式和维护状态各不相同的第三方 Tool。

它没有 Tiptap 那样统一严格的文档 Schema，也没有 json-render 面向 Agent 的组件 Catalog 和类型化动作。要把它用于学习证据采集，仍然需要自行设计每个 Tool 的统一事件协议。

#### 对 ChapterFlow 的判断

Editor.js 足够轻，适合普通块文章编辑器。但 ChapterFlow 的互动组件和学习证据是核心，不是附加插件。把核心建立在一组质量和接口各不相同的 Tool 上，不如直接使用类型化 Catalog，因此不选。

## 额外候选：json-render

### 它是否真的开源、可用

json-render 使用 Apache-2.0 许可证。官方已经提供 React、Vue、Svelte、Solid、React Native 等渲染器，以及 React 的一组 shadcn/ui 预制组件。核心模式是：用 Zod 定义 Catalog，用 Registry 映射真实组件，Agent 生成受约束 JSON，Renderer 原生渲染。[json-render 官方仓库](https://github.com/vercel-labs/json-render)、[json-render 文档](https://json-render.dev/docs)

它的内置组件偏通用 UI，不是教育组件库；教育互动丰富度在开箱状态下为零。这次推荐它，是因为它最贴合 ChapterFlow 的生成与渲染协议，而不是因为它现成功能最多。

它不是只存在于 README 的概念项目。官方发布记录显示，2026-09-18 发布 `v0.21.0`，此前几个月连续发布 `0.16` 到 `0.20`；最近版本继续增加多框架渲染、校验修复、开发工具和流式渲染稳定性。[json-render 发布记录](https://github.com/vercel-labs/json-render/releases)

### 效果和稳定性

它在“运行安全和输出可预测性”上比让 Agent 写 HTML/JS 稳定得多：

- Agent 只能使用 Catalog 中注册的组件；
- 每个组件的 props 有 Zod Schema；
- 动作也在 Catalog 中预先声明；
- 前端渲染的是产品自己的组件，不执行 Agent 代码；
- 官方支持 Spec 校验、错误报告和流式 JSON Patch；
- React 渲染器已经加入错误边界，避免单个坏组件导致整个页面白屏。

相关能力可在官方介绍、Validation 文档和发布记录中核验。[json-render 官方介绍](https://json-render.dev/docs)、[json-render Validation](https://json-render.dev/docs/core/validation)、[json-render React Changelog](https://github.com/vercel-labs/json-render/blob/main/packages/react/CHANGELOG.md)

它的主要风险不是运行方式，而是项目成熟度。当前版本仍为 `0.x`，发布记录中明确存在 Breaking Changes；仓库位于 `vercel-labs`，意味着它仍处于快速演进阶段。因此，不能假设小版本升级永远兼容。

### 能展现到什么范围

它的展现范围完全由 ChapterFlow 的 Catalog 决定。

首版只注册正文、图片、提示框、选择、排序、配对、简答、总结和来源，它就只能生成这些内容。前端样式和行为完全由我们掌控，因此一致性很高。

以后需要时间线、图表、步骤演示、音频、视频、代码练习或图片标注，只要开发者新增一个组件并把参数 Schema 加入 Catalog，Agent 就能开始使用。不需要修改 Agent 的整体输出机制。

这种自由度不是“模型可以做任何东西”，而是“开发者可以持续扩大安全边界”。这正好符合当前暂不做沙箱的决定。

## 最终选择

MVP 选择 json-render，理由不是它功能最多，而是它与 ChapterFlow 的职责边界最一致：

- Agent 负责决定使用哪些教学块、怎样排序、内容是什么；
- ChapterFlow 负责定义允许使用的教学组件和参数；
- json-render 负责把受约束 JSON 连接到真实前端组件；
- 前端组件负责外观、交互、可访问性和事件上报；
- 学习系统负责把互动事件转换成用户状态更新。

采用时应坚持四条边界：

1. Chapter Package 是 ChapterFlow 自己的长期数据格式，不能直接照搬 json-render 的全部内部字段。
2. UI 部分可以保存 json-render Spec，但通过一个适配层进入 Renderer。
3. 固定版本，不自动追随每次 `0.x` 升级；升级前运行章节样例和互动事件回归测试。
4. MVP 不注册任何“原始 HTML”“执行 JavaScript”或“任意代码”组件。

如果 json-render 在实际原型中出现不可接受的版本兼容问题，退路是 Tiptap 的 JSON Schema + Static Renderer。两者的 Chapter Package 外围结构可以保持一致，因此这个退路不需要推翻 Agent 的章节协议。

## 主要官方来源

- [json-render 官方文档](https://json-render.dev/docs)
- [json-render 官方仓库](https://github.com/vercel-labs/json-render)
- [json-render 发布记录](https://github.com/vercel-labs/json-render/releases)
- [H5P 内容类型](https://h5p.org/content-types-and-applications)
- [H5P 文件格式规范](https://h5p.org/node/2463)
- [H5P Semantics](https://h5p.org/semantics)
- [H5P Interactive Book](https://github.com/h5p/h5p-interactive-book)
- [Tiptap 核心概念](https://tiptap.dev/docs/editor/core-concepts/introduction)
- [Tiptap Static Renderer](https://tiptap.dev/docs/editor/api/utilities/static-renderer)
- [Tiptap 发布记录](https://github.com/ueberdosis/tiptap/releases)
- [BlockNote 文档结构](https://www.blocknotejs.org/docs/foundations/document-structure)
- [BlockNote 自定义 Block](https://www.blocknotejs.org/docs/features/custom-schemas/custom-blocks)
- [BlockNote 发布记录](https://github.com/TypeCellOS/BlockNote/releases)
- [Editor.js 保存格式](https://editorjs.io/saving-data/)
- [Editor.js Tools API](https://editorjs.io/tools-api/)
- [Editor.js 发布记录](https://github.com/codex-team/editor.js/releases)

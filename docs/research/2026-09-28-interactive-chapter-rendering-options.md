# AI 交互式电子书章节渲染方案调研

调研日期：2026-09-28

这份调研只回答四个问题：市场上谁在用相近做法、有哪些现成方案、实际效果和稳定性如何、能表达的范围有多大。

资料只采用官方文档、官方规范和官方源码仓库。下文会把“资料能直接证明的事实”和“基于这些事实做出的工程判断”分开写。

## 先用人话说清楚三种路线

### 路线一：每一章都生成一个完整小网站

模型直接输出 HTML、CSS 和 JavaScript。章节的标题、正文、图片、按钮、动画、答题逻辑、页面布局都由这份代码决定。

它像是：每次写一章，都临时请模型重新做一个网页。

好处是想象空间最大。坏处是每一章都可能用不同结构、不同代码和不同交互方式，稳定性、安全性、数据采集和后续修改都要重新兜底。

### 路线二：正文用 Markdown/MDX，互动只能从已有组件里选

Markdown 是写标题、段落、列表、图片和链接的轻量文本格式。MDX 在 Markdown 里增加了组件标签，例如：

```mdx
这是一段正文。

<MultipleChoice question="这里应该选什么？" options={...} />
```

页面系统看到 `MultipleChoice`，就调用已经开发好的选择题组件。模型负责决定“在哪里放、题目是什么、选项是什么”，但选择题怎样运行、怎样记分、怎样把作答结果交给 Agent，是产品代码提前写好的。

它像是：模型负责写教材，并从一套现成积木里选互动。

### 路线三：章节由结构化内容块组成，特殊情况才放一块隔离代码

这里的“结构化内容块”不是玄学，本质就是章节不再是一整段 MDX，而是一串机器能检查的内容对象，例如：

```json
[
  { "type": "text", "markdown": "这里是正文" },
  { "type": "image", "src": "...", "caption": "..." },
  { "type": "multiple_choice", "question": "...", "options": [] },
  { "type": "sandbox_widget", "files": { "App.js": "..." } }
]
```

前面的正文、图片、选择题都走稳定组件。只有遇到现成组件表达不了的内容，比如一个拖动参数就能观察曲线变化的模拟器，模型才生成一个 `sandbox_widget`，并把这小块代码放在隔离环境里运行。

它像是：大部分章节用标准积木搭，偶尔允许模型在一个透明防护盒里做一块定制积木。它不是某个单独产品的名字，而是一种组合架构。

## 路线一：直接生成 HTML/JavaScript

### 市场上哪些产品在做相近的事

这条路线在“AI 生成网站/应用”市场已经成立，但在“连续学习电子书”里不是常见主架构。

- Vercel 的 v0 会根据自然语言生成可运行的 Web 应用，官方列出的能力包括生成 HTML/CSS、React 组件、交互组件以及完整的 Next.js 应用。[v0 官方介绍](https://v0.dev/docs/introduction)
- Replit Agent 会根据对话创建网站或完整应用，并提供实时预览、代码、部署和迭代。官方也明确区分了纯浏览器静态应用和带后端的全栈应用。[Replit Agent 官方说明](https://replit.com/products/agent)、[Replit Learn：Design Mode 与 Build Mode](https://learn.replit.com/docs/ai-foundations/lesson-4)

这些产品证明了“模型直接生成完整网页/应用”能够产出很丰富的交互效果。但它们的产品目标是让用户参与检查、修改和迭代一个应用，不是连续自动生成几十章并要求每章都稳定采集学习证据。

### 有哪些现成可用的方案

最直接的组合是：模型生成 HTML/CSS/JavaScript，产品把它放入 `<iframe sandbox>` 中显示，再通过 `postMessage` 与主页面交换“用户答了什么”之类的事件。

浏览器原生 `iframe sandbox` 可以限制脚本、表单、弹窗、下载和顶层页面跳转等能力。MDN 和 HTML 标准都特别警告：如果同源 iframe 同时获得 `allow-scripts` 和 `allow-same-origin`，它可以移除沙箱限制；潜在恶意内容还应该放在与主站不同的域名上。[MDN iframe 文档](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/iframe)、[HTML 标准的 iframe sandbox 说明](https://html.spec.whatwg.org/multipage/iframe-embed-object.html)

如果模型生成的不是单文件网页，而是 React/Vue 等小应用，可以使用：

- Sandpack：CodeSandbox 官方提供的浏览器内实时编译与预览组件，支持 JavaScript/Node.js 应用、React、Vue、Svelte、Angular 等模板，也能注入文件、依赖、测试、控制台和预览。[Sandpack 官方文档](https://sandpack.codesandbox.io/docs)、[Sandpack 使用说明](https://sandpack.codesandbox.io/docs/getting-started/usage)
- WebContainers：StackBlitz 提供的浏览器内 Node.js 运行时，能在浏览器标签页里运行 Node、包管理器和现代前端工具链。[WebContainers 官方介绍](https://webcontainers.io/guides/introduction)

### 效果和稳定性

#### 可验证事实

- v0 和 Replit 已能生成并运行复杂网页或完整应用；Sandpack 和 WebContainers 能在浏览器内运行现代 JavaScript 工程。
- Sandpack 自带代码编辑、预览、测试、控制台和多种框架模板，适合把一份代码即时编译成可交互界面。[Sandpack 组件文档](https://sandpack.codesandbox.io/docs/advanced-usage/components)
- WebContainers 的完整能力更重：官方 API 说明 `boot` 是昂贵操作，而且同一页面同时只能启动一个 WebContainer；生产环境还需要正确配置跨源隔离头，不同浏览器运行行为可能存在小差异。[WebContainers API](https://webcontainers.io/api)、[WebContainers Quickstart](https://webcontainers.io/guides/quickstart)、[WebContainers 浏览器支持](https://webcontainers.io/guides/browser-support)
- 原生 iframe 能提供重要隔离，但不是“放进去就绝对安全”。官方规范要求谨慎授予权限，并建议潜在敌对内容使用独立域名。

#### 基于资料的工程判断

视觉和交互上，这条路线的上限最高；作为自动连续出书的默认路线，稳定性最低。

原因不是 HTML 本身不稳定，而是每一章都等于一个新软件：可能出现语法错误、依赖不存在、移动端布局坏掉、按钮没有上报事件、组件风格漂移、无障碍缺失或运行时间过长。v0 和 Replit 会通过迭代、测试、修复来提高结果，而 ChapterFlow 希望章节生成后就直接交给用户，这两种使用条件不同。

如果采用这条路线，必须额外建设代码校验、自动运行测试、超时终止、网络权限、独立域名、事件协议、移动端检查和失败降级。否则“看起来很炫”与“可长期稳定教学”之间会有很大差距。

### 能展现的范围和限制

它几乎可以表达浏览器能够表达的一切：复杂布局、动画、Canvas、SVG、WebGL、音视频、拖拽、小游戏、模拟器、数据可视化和多步骤交互。

真正的限制来自运行权限和可维护性：

- 允许得越多，安全面越大；限制得越严，联网、存储、下载、摄像头等能力越容易失效。
- 每章结构都可能不同，主系统很难统一获得“这次互动验证了哪个能力、用户用了几次提示、答案是什么”。这些数据必须额外规定统一的通信协议。
- 某章代码坏掉时，整章可能无法阅读，而不只是一个互动坏掉。

## 路线二：Markdown/MDX 加固定互动组件

### 市场上哪些产品在做相近的事

这条路线在文档、教程和互动教材领域非常常见。

- MDX 本身就是“Markdown + JSX 组件”。官方文档说明它会把 Markdown 和 JSX 编译成 JavaScript，并允许导入或传入组件。[MDX 官方文档](https://mdxjs.com/docs/what-is-mdx/)
- Docusaurus 使用 MDX 编写文档，允许在正文中插入 React 组件；它也支持把组件注册到全局组件表里。[Docusaurus 的 MDX 与 React 文档](https://docusaurus.io/docs/markdown-features/react)
- Mintlify 的每个文档页面都是 MDX，使用 Markdown 与 React 组件组合成富交互文档。[Mintlify 页面文档](https://mintlify.com/docs/pages)
- Runestone Academy 用文本作者格式加预制互动组件构建互动教材，已经提供可运行代码、题目和教学数据，并把“阅读与实验不离开教材”作为核心体验。[Runestone 官方概览](https://runestone.academy/ns/books/published/overview/index.html)
- Khan Academy 的 Perseus 是其练习和文章渲染系统。官方仓库显示，它使用渲染器、结构化数据和固定 Widget，支持单选、数字输入、互动图形等，并能校验和评分。[Khan Academy Perseus 官方仓库](https://github.com/Khan/perseus)
- H5P 也属于“固定内容类型”这一家族。官方提供互动视频、分支情境、互动书、拖拽、填空、热点、时间线、360° 场景等大量现成内容类型，并能集成到 Moodle、WordPress、Drupal 或通过 LTI 连接多种 LMS。[H5P 官方内容类型列表](https://h5p.org/content-types-and-applications)

### 有哪些现成可用的方案

如果自己开发 ChapterFlow，最轻的技术组合是：

- MDX 或受限 Markdown 负责正文；
- React 组件负责选择题、排序、匹配、开放题、图片标注等互动；
- 组件统一上报答案、尝试次数、提示使用和信心程度。

Docusaurus、Next.js 的 MDX 集成或 MDX 官方编译器都可以作为渲染底层。Docusaurus 更偏静态文档站；ChapterFlow 如果本身是动态 Web 应用，通常只会使用 MDX 编译/渲染能力，而不会把整个产品建成 Docusaurus 文档站。

如果想快速获得大量教育互动类型，可以评估 H5P。它的内容包由 `content.json`、媒体和所需代码库组成，内容结构受对应内容类型的语义定义约束。[H5P 文件格式规范](https://h5p.org/documentation/developers/h5p-specification)

Perseus 更接近数学练习系统，具有成熟的题目渲染和评分能力，但它是 Khan Academy 的专业系统，不是开箱即用的通用电子书框架。官方仓库明确表示源码主要供参考学习，目前不接受外部贡献。[Perseus 官方仓库](https://github.com/Khan/perseus)

### 效果和稳定性

#### 可验证事实

- Docusaurus、Mintlify、Runestone、Khan Academy 和 H5P 都证明了“文字内容 + 预制互动组件”能长期运行在真实产品中。
- 固定组件可以内置一致的外观、移动端适配、无障碍、记分和数据上报。
- MDX 的语法比普通 Markdown 严格，Docusaurus 官方明确提示可能产生编译错误。[Docusaurus MDX 文档](https://docusaurus.io/docs/markdown-features/react)
- 更重要的是，MDX 官方明确写道：MDX 是编程语言；作者不可信时，直接执行是不安全的。[MDX 安全说明](https://mdxjs.com/docs/getting-started/#security)

#### 基于资料的工程判断

如果只允许白名单组件，不允许模型随意 `import`、写 JavaScript 表达式或定义新组件，这条路线的运行稳定性很高，也最容易统一采集学习证据。

但这时使用的已经不是“完全开放的 MDX”，而是“看起来像 MDX 的受限章节语法”。系统必须解析并检查组件名、参数和层级，拒绝未注册组件。否则让模型原样生成并执行 MDX，会重新引入任意代码问题。

内容质量也容易控制：文字、图片和互动可以自然穿插，组件坏掉通常只影响那一块。不过 MDX 是面向人写作的字符串格式，模型漏一个括号或引号就可能整章编译失败，需要语法修复或转换层。

### 能展现的范围和限制

它能稳定覆盖正文、图片、公式、引用、折叠内容、标签页、流程图，以及产品预先开发的所有互动类型。

H5P 的官方目录证明固定组件并不等于“只有选择题”：它可以做到互动视频、分支剧情、拖拽、热点、时间线、语音作答、360° 场景和互动书等。固定组件库足够大时，表现力可以很丰富。

但它有一个硬边界：模型不能即时发明新交互。比如突然需要一个“调节重力和初速度来观察抛物线”的专属模拟器，如果组件库里没有，就必须由开发者先增加组件。允许模型在 MDX 内直接写新 React 组件，又会退回路线一的风险模型。

## 路线三：结构化内容块 + 沙箱代码组件

### 市场上哪些产品在做相近的事

没有一个现成产品完整等于“AI 生成自适应章节 + 标准教育组件 + 必要时生成隔离代码”这一整套。它是把几个已经成熟的模式组合起来。

最接近的市场形态有三类：

- Jupyter Notebook：文件本身是经过 JSON Schema 定义的结构化文档，包含 Markdown 单元、代码单元和输出。它证明“正文块与可执行代码块混排”是成熟的文档模型。[Jupyter nbformat 官方规范](https://nbformat.readthedocs.io/en/latest/format_description.html)
- Quarto 和 Observable：Quarto 可以在长文档中混排 Markdown、Jupyter、Observable JS 等可执行单元，并生成 HTML、PDF、Word、ePub 和演示文稿；Observable 的 Notebook 则将 Markdown、JavaScript、HTML 和可视化组织成响应式单元。[Quarto 官方入门](https://quarto.org/docs/get-started/hello/text-editor)、[Quarto 互动布局](https://quarto.org/docs/interactive/layout)、[Observable Markdown 单元](https://old.observablehq.com/documentation/cells/markdown)
- 教育组件平台：H5P 用结构化参数、媒体和代码库组成内容包；Open edX 的 XBlock 由运行时承载组件，组件可以交付 HTML、JavaScript、CSS、事件和评分逻辑。[H5P 规范](https://h5p.org/documentation/developers/h5p-specification)、[Open edX XBlock Runtime](https://docs.openedx.org/projects/xblock/en/latest/xblock-tutorial/concepts/runtimes.html)

这些系统分别证明了“结构化文档”“可执行单元”“教育互动组件”都能成熟运行，但没有直接替 ChapterFlow 完成三者组合。

### 有哪些现成可用的方案

这条路线可以用现有库拼出来，不需要从零造编辑器和代码运行环境。

第一层，章节结构可以使用 Tiptap/ProseMirror 或 BlockNote：

- Tiptap 把文档保存为受严格 Schema 约束的 JSON 树，可以校验、存储，并通过自定义 Node 增加新内容类型；官方还提供把 JSON 渲染成 HTML、Markdown 或 React 的静态渲染器。[Tiptap 核心概念](https://tiptap.dev/docs/editor/core-concepts/introduction)、[Tiptap 自定义 Node](https://tiptap.dev/docs/editor/extensions/custom-extensions/create-new/node)、[Tiptap 静态渲染器](https://tiptap.dev/docs/editor/api/utilities/static-renderer)
- BlockNote 也支持以 React 组件创建自定义块，并为块定义类型、属性和可包含内容。[BlockNote 自定义块](https://www.blocknotejs.org/docs/features/custom-schemas/custom-blocks)

第二层，选择题、排序、配对、开放题、图片、提示框等作为普通 React 内容块。

第三层，特殊互动使用：

- Sandpack：适合运行单个前端互动、React 小组件和可编辑代码练习；接入成本相对低。
- WebContainers：适合真的需要完整 Node.js 工程、npm 安装和开发服务器的编程课程；能力更大，但启动、浏览器兼容和跨源隔离要求也更重。
- 最小版本也可以只用独立域名上的 sandboxed iframe 承载一份单文件 HTML/JS，不急着上完整运行时。

### 效果和稳定性

#### 可验证事实

- Jupyter 的结构化单元模型有正式 JSON Schema；Jupyter 对不可信 HTML 和 JavaScript 有明确的信任机制：不可信 HTML 会清理，不可信 JavaScript 不执行，避免用户仅打开文档就运行他人代码。[Jupyter 安全模型](https://github.com/jupyter-server/jupyter_server/blob/main/docs/source/operators/security.rst)
- Tiptap 的 Schema 会限制文档只能包含允许的节点；不符合 Schema 的任意 HTML 不能被可靠保留。它也支持为自定义节点定义结构和渲染行为。[Tiptap 官方 FAQ](https://tiptap.dev/docs/guides/faq)
- Sandpack 已提供浏览器内编译、运行、测试、控制台和错误显示；WebContainers 已在 StackBlitz 以及 Svelte、Angular、Nuxt 等互动学习环境中使用。[Sandpack 官方文档](https://sandpack.codesandbox.io/docs)、[WebContainers 官方介绍](https://webcontainers.io/guides/introduction)

#### 基于资料的工程判断

这是三条路线里最适合 ChapterFlow 长期形态的一条，但前提是“沙箱代码块是例外，不是默认”。

普通章节块和固定互动的稳定性接近路线二；定制代码块的稳定性接近路线一。但代码错误只会让那一个块失败，正文、图片和其他题目仍然能读。系统还可以在代码块失败时显示静态图、文字解释或普通练习作为降级内容。

结构化 JSON 对 Agent 也更友好：每个块的类型、目标、答案、评分方法和证据字段都可以验证，不需要从一长串 MDX 里重新解析。代价是早期要设计章节 Schema 和渲染器，开发量高于“先把 Markdown 显示出来”。

另外，沙箱只解决了代码隔离的一部分，不自动解决教学数据问题。每个定制组件仍需要遵循统一事件协议，例如只能上报 `attempt`、`hint_used`、`answer_submitted` 和 `completed`，否则 Agent 无法把互动转成学习证据。

### 能展现的范围和限制

固定内容块能覆盖日常 80% 至 95% 的教学展示；这只是工程估计，不是资料中的统计数据。包括正文、图片、公式、引用、卡片、步骤、图表、选择、排序、匹配、开放题、图片标注和常规代码练习。

剩余特殊需求可以由沙箱代码块覆盖，因此总体表现力接近路线一，同时把风险局部化。

它仍不是无限能力：

- WebContainers 主要解决 JavaScript/Node.js；Python、R 或重计算需要 WebAssembly、远程运行环境或专门内核。
- 受沙箱权限影响，摄像头、文件、跨域网络、支付、登录态和主站存储不能随便访问。
- 低性能手机上运行复杂模拟器、3D 或完整开发环境会受限。
- 如果模型频繁生成新代码块，测试成本会迅速接近路线一，混合架构的优势也会消失。

## 三条路线的直接结论

### 路线一适合什么

适合做炫目的原型、一次性专题互动和验证模型能否创造新交互。它的展示上限最高，但不适合作为每章默认格式。要把它用于正式产品，安全、测试和学习事件采集的工程成本最大。

### 路线二适合什么

适合最快做出稳定 MVP。文字体验好，组件一致，答案和学习证据容易采集。问题是表现力完全由组件库决定；遇到新型互动时，只能等开发者加组件。

不要把模型生成的任意 MDX 当作可信内容直接执行。真正可用的版本必须是白名单组件和受限语法。

### 路线三到底是什么，以及是否值得做

第三种不是一种新文件格式，也不是某个现成产品。它是：

> 用结构化块保存整章；普通互动走稳定组件；只有组件库表达不了时，才生成一个隔离运行的小应用。

它在能力和稳定性之间最好，但不是最省开发量。市场上有成熟零件，没有开箱即用的整套 ChapterFlow 方案。

## 对 ChapterFlow 的阶段性判断

以下是基于调研资料做出的工程判断，不是外部资料直接给出的结论。

MVP 不应选择“每章完整生成 HTML/JavaScript”。这会把产品最关键的学习闭环，绑在每章代码是否正确上。

也不建议直接把完整 MDX 当 Agent 输出并执行。MDX 官方已经明确它是编程语言；若只想使用白名单组件，结构化 JSON 比 MDX 字符串更容易验证、修复和采集证据。

较合理的起点是路线三的轻量版：

1. 章节输出为结构化内容块。
2. 第一阶段只提供正文、图片、提示框、单选/多选、排序、匹配、短回答等固定块。
3. 预留 `sandbox_widget` 类型，但最初只在少数需要模拟或可视化的章节启用。
4. 代码块先用独立域名的 sandboxed iframe 或 Sandpack；只有编程课程真的需要完整 Node 工程时，再考虑 WebContainers。
5. 所有互动，不论固定还是定制，都必须通过同一事件协议产生学习证据。

如果目标只是最快验证“用户反馈会不会改变下一章”，甚至可以先不开放沙箱代码块，只做结构化块和固定组件。等固定组件确实表达不了某类高价值教学任务，再打开第三层。这样仍然保留路线三的架构，不会把 MVP 提前拖进代码生成平台的复杂度。

## 主要来源

- [v0 官方介绍](https://v0.dev/docs/introduction)
- [Replit Agent 官方说明](https://replit.com/products/agent)
- [MDX 官方文档与安全说明](https://mdxjs.com/docs/getting-started/#security)
- [Docusaurus：MDX 与 React](https://docusaurus.io/docs/markdown-features/react)
- [Runestone Academy 官方概览](https://runestone.academy/ns/books/published/overview/index.html)
- [Khan Academy Perseus 官方仓库](https://github.com/Khan/perseus)
- [H5P 官方内容类型与文件规范](https://h5p.org/content-types-and-applications)
- [Jupyter Notebook 格式与安全模型](https://nbformat.readthedocs.io/en/latest/format_description.html)
- [Tiptap 文档模型与自定义节点](https://tiptap.dev/docs/editor/core-concepts/introduction)
- [Sandpack 官方文档](https://sandpack.codesandbox.io/docs)
- [WebContainers 官方文档](https://webcontainers.io/guides/introduction)
- [MDN iframe sandbox 文档](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/iframe)

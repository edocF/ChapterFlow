# Codex 富内容与布局：谁决定什么

研究日期：2026-12-05。综合下述官方契约的判断：应分清**对话客户端、嵌入的交互内容、Agent 生成的网站**。Agent 可组织内容、编写交互界面；宿主决定可用的呈现方式与外层界面，不能概括为“全部固定”或“全部由 Agent 自由排版”。这是分层解释，并非桌面 renderer 源码结论。

| 内容／场景 | Agent／内容提供方控制 | 客户端／宿主控制与证据边界 |
| --- | --- | --- |
| 对话文字、代码块 | 本会话允许 Agent 输出 Markdown，决定文字、段落、列表及代码内容；这是当前会话契约 | 官方 App Server 将回复表示为 `agentMessage{text, phase}`，而非任意页面布局树；客户端设置提供 UI／代码字体与字号、主题等。不能由此反推出桌面端具体 Markdown 解析器或 DOM 结构。[协议](https://learn.chatgpt.com/docs/app-server#items)、[设置](https://learn.chatgpt.com/docs/reference/settings#appearance) |
| 图片 | 可请求生成、编辑图片并指定内容 | 桌面端提供图片展开查看器、Focused／Canvas 两种查看模式及评论操作；官方说明没有给 Agent 任意指定聊天图片像素坐标的契约。[图片生成](https://learn.chatgpt.com/docs/image-generation) |
| 会话内交互可视化 | 可选择图表、模拟器、计算器等，并按问题设计交互 | Visualizations 在支持的 Chat／ChatGPT Work 中可用；桌面版仍为预览，Codex CLI／IDE 扩展不渲染这种可视化。支持范围随账号、版本而异。[可视化](https://learn.chatgpt.com/docs/visualizations) |
| Apps SDK／MCP Apps 组件 | 开发者提供 HTML／JS 组件和 UI 资源；模型可调用工具并传入数据。组件库是可选项，不是每次回复都由模型重写组件 | 官方 ChatGPT 路径在 iframe 内运行组件，经 MCP Apps bridge 通信；宿主提供 inline／fullscreen／PiP 等模式。inline 当前出现在模型回复前。[组件](https://developers.openai.com/plugins/build/chatgpt-ui)、[布局规范](https://developers.openai.com/plugins/concepts/ui-guidelines) |
| Agent 生成的网页／HTML 文件 | Agent 可编写文件中的 HTML、样式与交互，修改其中的导航栏、字体等 | 当桌面端支持 HTML 预览时，可切换交互预览和源码；这属于生成作品，不代表聊天窗口本身被重新设计。[文件预览](https://learn.chatgpt.com/docs/artifacts-viewer) |

## 当前会话的直接证据

已安装的 [Visualize 技能](C:/Users/fht74/.codex/plugins/cache/openai-curated-remote/visualize/1.0.109/skills/visualize/SKILL.md) 要求 Agent 写 HTML fragment，可含 CSS／JS，并在最终回复中引用文件；提供主题变量、组件样式、宽模式与资源限制。其预览脚本用 sandboxed iframe 包装。这证明**本会话中交互内容的内部布局可以由 Agent 编写，同时受宿主契约约束**，不证明所有 Codex 客户端使用同一实现。

## 已知与未知

官方协议明确区分文字、工具、图片查看等 item；MCP 工具还可附 `mcpAppUi`，包含资源与 inline／fullscreen 偏好。这支持“分型事件／内容交给客户端呈现”的理解，但协议不保证每个客户端都渲染相同 UI。[App Server](https://learn.chatgpt.com/docs/app-server#items)

本次未找到桌面对话 renderer 的公开完整布局算法、组件树或任意绝对定位契约。因此，“文字→图片→交互块”的语义组织可由 Agent 参与；具体插入位置、尺寸、折叠、滚动与样式，应逐项依据对应客户端或插件契约核实。不能把 Apps SDK 的 iframe 机制直接当作所有普通消息的内部实现。

## ChapterFlow 现在对应哪一层

以下是本项目源码直接确认的行为，不是对 Codex 内部实现的推测。

| 层次 | 当前实现 | 自由度 |
| --- | --- | --- |
| 客户端外壳 | 左侧目录、中央书页、右侧对话、输入框、章节标题区 | 由产品代码控制，Agent 的章节源文件不能修改它们。[BookWorkspace](../../ui/src/pages/BookWorkspace.tsx)、[ChapterRenderer](../../ui/src/chapter/ChapterRenderer.tsx) |
| 章内内容组合 | Agent 写组件树与 children 顺序，客户端通过 registry 渲染 | 可以安排讲解、图片、代码、实验、练习的顺序与嵌套，没有每章固定的内容顺序。[catalog](../../ui/src/chapter/catalog.ts)、[registry](../../ui/src/chapter/registry.tsx) |
| 常规排版规则 | Columns 支持等宽双栏或正文/侧栏；Stack 支持三个间距档位 | Agent 选布局档位，客户端定义列宽比例、实际像素和窄屏折行。[Columns](../../ui/src/components/content/Columns.tsx)、[Stack](../../ui/src/components/content/Stack.tsx)、[样式](../../ui/src/styles/global.css) |
| 图片和代码块 | Image 的资源、说明、比例；CodeBlock 的代码、语言、标题 | 内容与选项由 Agent 给出；边框、字体、复制按钮、图片容器样式由客户端控制。章节图片使用独立 Image 组件；当前对话 SafeMarkdown 未开放 img 标签。[Image](../../ui/src/components/content/ChapterImage.tsx)、[CodeBlock](../../ui/src/components/content/CodeBlock.tsx)、[SafeMarkdown](../../ui/src/components/reading/SafeMarkdown.tsx) |
| 定制交互实验 | InteractiveDemo 接收 Agent 写的 HTML、CSS、JavaScript | 实验内部布局与交互可以生成；启动/重置/停止按钮、外框和 iframe 权限由客户端控制。它没有正式题型的学习事件桥接。[InteractiveDemo](../../ui/src/components/interactive/InteractiveDemo.tsx) |

例如，Agent 可以生成这样的章内结构；下次讲另一个主题时可以换顺序和组合：

```text
Section
├─ RichText：先解释概念
├─ Columns：并排展示代码和示意图
│  ├─ CodeBlock
│  └─ Image
├─ InteractiveDemo：改变参数观察结果
└─ ChoiceQuestion：检查理解
```

适合本项目的分工是：**客户端维护统一阅读样式，Agent 组织章节结构，局部实验允许生成代码和布局**。这是基于现有源码与上述公开契约的工程建议。是否扩大章内 CSS 自由度、增加布局类型，应另行确认需求；本次调研不改变渲染行为。

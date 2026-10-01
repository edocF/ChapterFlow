# ChapterFlow 前端设计

**状态：** MVP 设计稿  
**日期：** 2026-09-29  
**范围：** 创建学习任务、章节阅读与互动、学习进度；不包含后台管理、音视频、代码沙箱。

## 1. 核心决定

前端采用 `json-render + React 组件目录`。

工作方式是：

1. ChapterFlow 开发一组稳定的 React 教学组件；
2. 每个组件通过 Catalog 声明名称、可用参数和参数约束；
3. Agent 生成符合 Catalog 的 JSON，选择组件、填写内容并组织顺序；
4. Chapter Package 工具在保存时校验 JSON；
5. 前端 Registry 把 JSON 中的组件名称映射为真实 React 组件；
6. 用户互动产生统一事件，交给学习状态系统评估。

Agent 生成的是“页面的结构与教学内容”，不是 HTML、CSS 或 JavaScript。前端始终控制视觉、行为、安全性和可访问性。

`json-render` 官方将这个结构称为受 Catalog 约束的 Spec：Agent 可以组合已注册组件，但不能生成任意代码。ChapterFlow 在它外面保留自己的 Chapter Package，避免产品数据格式与渲染库内部格式完全绑定。

## 2. 设计目标

前端首先要解决四件事：

- 让 20～25 分钟的一章读起来清楚、安静，不像信息密集的仪表盘；
- 让互动自然穿插在正文中，而不是把阅读和做题割裂成两个系统；
- 让用户随时知道自己在学什么、为什么学、下一步可能去哪里；
- 让不同 Agent 生成的章节仍然像同一个产品，而不是每章一种界面。

“Codex 风格”在这里指一种工作台式体验：中性色、清晰分栏、细边界、紧凑控件、克制的强调色，以及内容优先的排版。它不是逐像素复制 Codex，也不使用 OpenAI 品牌资产。

## 3. Agent 与前端的边界

### 3.0 仓库边界

前端与未来的 Python 后端保持物理分离：

```text
ChapterFlow/
├── frontend/          React、json-render、视觉组件和浏览器事件采集
├── backend/           未来的 Python Agent、工具、状态更新和持久化
├── contracts/         与语言无关的 JSON Schema / OpenAPI 协议
├── docs/              产品、架构和实施文档
└── prompts/           Agent 提示词源文件
```

当前阶段只实现 `frontend/`。`backend/` 在 Python 后端开始时再创建，不能为了演示在 React 工程内伪造 Python 业务模块。

前后端通过 `contracts/` 中的协议连接。Chapter Package、Learning Event 和 API 错误结构最终都以 JSON Schema 或 OpenAPI 为唯一事实来源，再分别生成 TypeScript 与 Python 类型。前端内部暂时保留 TypeScript Schema，是在共享协议正式落地前的实现，不应成为第二份长期标准。

### 3.1 Agent 可以决定

- 本章有哪些内容段落；
- 内容块的先后顺序；
- 哪些地方使用图片、提示、例子或互动；
- 互动题目、选项、答案规则、提示和反馈内容；
- 哪些来源支持哪些内容；
- 章节总结和 Chapter Handoff。

### 3.2 Agent 不可以决定

- 字体、颜色、阴影、圆角和具体间距；
- 任意 CSS class 或行内样式；
- 任意 HTML、脚本、iframe 或网络请求；
- 按钮最终长相和交互状态；
- 页面主导航和侧栏结构；
- 绕过前端直接修改学习状态；
- 创建 Catalog 之外的组件或 Action。

组件只暴露有教学意义的语义参数，例如 `tone="warning"`、`layout="compare"`、`feedbackMode="after_submit"`。不向 Agent 暴露 `color="#..."`、`marginTop=17` 之类的视觉参数。

## 4. 整体信息架构

MVP 只有三个一级界面：

1. **创建学习任务：** 输入主题、目标和当前情况，并完成动态诊断；
2. **章节学习：** 阅读、互动、提交综合任务与章节反馈；
3. **学习进度：** 查看 Roadmap、掌握状态和下一步理由。

进入学习任务后使用统一三栏工作台：

```text
┌──────────────────────────────────────────────────────────────────────┐
│ ChapterFlow     当前学习任务                              用户菜单   │
├──────────────┬───────────────────────────────────┬───────────────────┤
│              │                                   │                   │
│ Roadmap      │  Chapter 阅读画布                 │ 学习上下文        │
│ 与章节目录   │  正文 / 图片 / 互动               │ 本章目标          │
│              │                                   │ 当前掌握          │
│              │                                   │ 来源与笔记        │
│              │                                   │                   │
├──────────────┴───────────────────────────────────┴───────────────────┤
│        向 Agent 提问或反馈当前章节……                        发送    │
└──────────────────────────────────────────────────────────────────────┘
```

- 左栏回答“整个学习路线走到哪了”；
- 中栏承载实际学习，是视觉和交互焦点；
- 右栏回答“当前为什么学这个、系统怎么看我的状态”；
- 底部输入框用于随时提问和纠偏，不代替章节内正式作答。

左右栏都可折叠。页面不是固定三等分，中间阅读区永远获得主要空间。

## 5. 页面结构

### 5.1 创建学习任务

创建页保持单列，不提前展示复杂 Roadmap。

首屏只有：

- 产品名和一句解释；
- “你想学什么？”输入框；
- “学到什么程度算成功？”输入框；
- “你目前知道什么？”可选输入框；
- “开始判断当前状态”主按钮。

用户提交后，诊断题在同一页面逐个出现。一次只突出当前问题，已完成答案折叠为摘要。诊断结束后展示一张简洁的初始计划卡：目标、第一章方向、预计单章时长。初始 Roadmap 可以查看，但不要让用户承担编辑课程目录的工作。

### 5.2 章节学习

章节页面分为五段：

1. **章节头部：** 标题、核心能力目标、预计用时、与上一章的连接；
2. **正文主体：** 解释、例子、图片和穿插式互动；
3. **综合任务：** 独立区块，明确说明它验证什么；
4. **本章总结：** 关键结论与容易混淆的点；
5. **章节反馈：** 难度、信心程度、自由反馈与提交。

阅读列正文宽度控制在 `720px` 左右；图片、对比和配对组件可扩展到 `880px`，但不突破主画布。长段落不使用整屏宽度。

章节内不显示强制倒计时。顶部使用细进度线表示“本章内容位置”，不把阅读速度误当成学习质量。

### 5.3 学习进度

进度页以 Roadmap 为主，不做数据大屏。每个节点显示两种独立状态：

- 内容状态：未覆盖、已讲解、已练习、已验证；
- 用户状态：未知、学习中、基本掌握、已验证掌握。

选择节点后展示支持当前判断的简短证据、相关章节以及 Agent 下一步决定。默认只展开当前路径，非核心支线保持收起，避免把 Roadmap 变成庞大知识图谱。

### 5.4 暂停与恢复

用户选择“今天到这里”时，页面展示本次学习摘要：完成位置、仍不稳定的点、下次恢复位置。恢复时直接回到保存位置，并用一小段“上次学到这里”恢复上下文，不重新走创建流程。

## 6. Codex 风格的视觉系统

### 6.1 视觉原则

- 大面积使用中性色，强调色只用于当前状态和主要动作；
- 用边框、留白和背景层级区分区域，少用投影；
- 不使用渐变、玻璃拟态、彩色大卡片和装饰性插画；
- 系统字体负责正文，等宽字体只用于代码、公式标识和技术元数据；
- 图标使用单色线性图标，文字能说清时不单独依赖图标；
- 动画只解释状态变化，持续时间以 120～200ms 为主。

这些选择遵循 OpenAI 官方 UI 指南中的系统字体、中性系统色、统一间距与圆角、单色图标和可访问性原则。

### 6.2 颜色

默认跟随系统主题，同时完整支持浅色和深色。

深色主题：

```text
--bg-app:          #0f1012
--bg-sidebar:      #121315
--bg-canvas:       #17181b
--bg-elevated:     #1d1f23
--border-subtle:   #2a2d32
--text-primary:    #f1f2f4
--text-secondary:  #a6abb3
--text-tertiary:   #747a84
--accent:          #8da2fb
--success:         #67b88a
--warning:         #d2a65a
--danger:          #d97777
```

浅色主题：

```text
--bg-app:          #f3f3f1
--bg-sidebar:      #eeeeeb
--bg-canvas:       #ffffff
--bg-elevated:     #f8f8f6
--border-subtle:   #deded9
--text-primary:    #20211f
--text-secondary:  #696c68
--text-tertiary:   #92958f
--accent:          #536fd7
--success:         #3f8a61
--warning:         #9a6d27
--danger:          #b74f4f
```

正确与错误状态不能只靠绿色和红色表达，还要配合图标、文字和边框样式。

### 6.3 字体与排版

```text
界面字体：system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif
等宽字体："SFMono-Regular", Consolas, "Liberation Mono", monospace
正文：16px / 1.75
章节标题：32px / 1.25 / 600
二级标题：22px / 1.35 / 600
三级标题：18px / 1.45 / 600
辅助文字：13px / 1.5
```

正文中文每行建议 30～42 个汉字。标题层级主要依靠字号、字重和留白，不依赖彩色标签。

### 6.4 间距、边界和形状

- 基础间距单位为 `4px`；常用间距为 8、12、16、24、32、48；
- 普通控件圆角为 `8px`，内容容器为 `12px`；
- 默认边框为 `1px`；
- 普通卡片无阴影，浮层只使用轻微阴影；
- 触控目标最小 `44 × 44px`；
- 键盘焦点使用清晰的 2px 外轮廓，不能移除。

## 7. Chapter 组件目录

MVP 的 Catalog 要小而完整。组件负责表达稳定教学原语，不为每个主题创建专用模板。

### 7.1 布局组件

- `ChapterRoot`：唯一根节点，接收章节元信息；
- `Section`：一个有标题和目标的内容部分；
- `Stack`：受限的垂直组合，只允许少量间距等级；
- `Columns`：仅支持 `equal` 和 `content_aside` 两种布局，移动端自动改单列；
- `Divider`：章节内部的弱分隔。

### 7.2 内容组件

- `RichText`：安全渲染 Markdown 子集，支持段落、列表、强调、链接；
- `Concept`：突出一个定义、原则或核心结论；
- `Example`：展示带标题的例子或反例；
- `Callout`：`note | tip | warning | misconception` 四种语义；
- `Quote`：带来源的短引用；
- `Image`：图片、替代文字、说明和署名；
- `CodeBlock`：只读代码与高亮，不执行；
- `Formula`：静态公式；
- `SourceList`：章节末尾的来源与延伸阅读。

### 7.3 互动组件

- `ChoiceQuestion`：单选或多选；
- `ShortAnswer`：简短开放题；
- `OrderingTask`：排序；
- `MatchingTask`：配对；
- `Hint`：用户主动展开提示，并记录提示使用；
- `InlineFeedback`：提交后的解释、纠错和下一步建议；
- `SynthesisTask`：章末综合任务容器；
- `ConfidenceCheck`：用户对答案或本章目标的信心；
- `ChapterFeedback`：难度与自由反馈。

### 7.4 系统组件

这些组件由前端插入，不允许 Agent 直接生成：

- `GenerationStatus`：章节生成中的状态；
- `ChapterProgress`：本章位置；
- `SaveState`：正在保存、已保存、离线；
- `ResumeBanner`：恢复学习提示；
- `UnsupportedBlock`：开发环境中展示的安全降级块。

## 8. JSON 组织方式

Chapter Package 是产品协议；其中 `render_spec` 才是交给 `json-render` 的内容。MVP 不把整个 Chapter Package 直接交给 Renderer。

```json
{
  "schema_version": "chapter-package-v1",
  "chapter_id": "chapter-03",
  "title": "用约束理解供需变化",
  "learning_goal": "能够区分沿曲线移动与曲线本身移动",
  "estimated_minutes": 22,
  "render_spec": {
    "root": "chapter-root",
    "elements": {
      "chapter-root": {
        "type": "ChapterRoot",
        "props": {},
        "children": ["section-1", "question-1"]
      },
      "section-1": {
        "type": "Section",
        "props": {
          "title": "先区分两个动作",
          "purpose": "建立判断框架"
        },
        "children": ["text-1", "example-1"]
      },
      "text-1": {
        "type": "RichText",
        "props": {
          "content": "价格变化会让我们沿着原有曲线移动……"
        }
      },
      "example-1": {
        "type": "Example",
        "props": {
          "title": "咖啡价格上涨",
          "body": "只改变咖啡本身价格时，观察发生了什么。"
        }
      },
      "question-1": {
        "type": "ChoiceQuestion",
        "props": {
          "prompt": "消费者收入提高属于哪一种变化？",
          "selection": "single",
          "options": [
            { "id": "a", "label": "沿需求曲线移动" },
            { "id": "b", "label": "需求曲线移动" }
          ],
          "interaction_id": "interaction-03-01"
        }
      }
    }
  },
  "assessment": {},
  "sources": [],
  "handoff": {}
}
```

关键约束：

- `root` 必须指向存在的 `ChapterRoot`；
- `elements` 使用稳定且唯一的 ID；
- `type` 必须存在于 Catalog；
- `props` 必须通过该组件的 Zod Schema；
- 互动组件必须有唯一 `interaction_id`；
- 正确答案和评分规则存放在受保护的 `assessment`，不能随题目 Props 下发给浏览器；
- 正式章节不得包含未引用元素、循环 children 或失效资源；
- Agent 每次编辑后由 `edit_chapter_package` 原子校验，失败则不保存该版本。

## 9. 组件交互规范

### 9.1 通用状态

所有互动组件使用同一组状态：

```text
idle → focused → answered → submitting → evaluated
                               ↘ error
```

`evaluated` 之后可以根据题目规则进入 `retrying`，但不会抹除第一次作答。历史尝试属于学习证据。

### 9.2 提交与反馈

- 用户明确点击提交后才评分，不因选择选项立即判定；
- 提交中锁定重复操作并展示轻量状态；
- 评分后先解释原因，再显示正确或错误；
- 允许重试时明确说明是否使用了提示；
- 开放题低置信度评分显示“需要进一步验证”，不能伪装成确定结论；
- 网络失败保留本地答案，重试成功前不丢失输入。

### 9.3 底部 Agent 输入框

输入框用于：

- 追问当前内容；
- 请求换一种解释；
- 反馈太难、太简单、太长或不相关；
- 指出事实错误；
- 请求暂停学习。

它不替代章节内互动。正式学习证据仍由注册组件产生。输入框默认单行，获得焦点后扩展，支持 `Enter` 发送、`Shift+Enter` 换行。

## 10. 事件协议

前端组件不直接判断是否掌握，只产生事实事件：

```text
interaction_viewed
answer_changed
answer_submitted
answer_evaluated
hint_opened
retry_started
confidence_submitted
chapter_feedback_submitted
chapter_completed
```

每个事件至少包含：

```json
{
  "event_id": "uuid",
  "occurred_at": "ISO-8601",
  "learning_task_id": "task-id",
  "chapter_id": "chapter-id",
  "chapter_version": 4,
  "interaction_id": "interaction-id",
  "attempt": 1,
  "payload": {}
}
```

前端负责可靠发送和失败重试；后端负责评分、生成学习证据和更新用户状态。组件不得直接把 Roadmap 节点标记为“已掌握”。

## 11. 生成、加载与错误状态

### 11.1 章节生成

用户等待新章节时显示稳定的空画布和简短状态，例如“正在核对资料”“正在组织本章”“正在检查互动”。不要向用户展示 Agent 的私有 State Bar、完整思维过程或工具调用流水。

虽然 `json-render` 支持流式 Spec，MVP 不边生成边开放作答。只有完整 Chapter Package 通过最终校验后才成为正式章节。生成过程中可以显示骨架屏，但不能把半章当成可学习内容。

### 11.2 非法 Spec

- Draft 环境：在具体元素位置显示 `UnsupportedBlock`，并输出可定位的开发错误；
- 正式环境：`finalize_chapter_package` 必须拦截，不发布非法 Spec；
- 已发布历史章节因版本升级无法渲染时，使用锁定的旧 Renderer 版本，不在线猜测修复。

### 11.3 媒体失败

图片失败时保留 `alt`、说明和署名，并允许继续阅读。图片永远不能成为完成互动的唯一信息来源，除非组件另有可访问的等价描述。

## 12. 响应式设计

### 大屏：`≥ 1280px`

- 左栏 248px；
- 右栏 288px；
- 中间画布占剩余空间；
- 两侧可独立折叠。

### 中屏：`768～1279px`

- 左栏缩为图标/窄导航或抽屉；
- 右栏默认收起为 Context 按钮；
- 阅读列保持最大 760px。

### 小屏：`< 768px`

- 单列阅读；
- Roadmap 与学习上下文使用全屏抽屉；
- 底部输入框贴近安全区域；
- `Columns`、排序和配对组件自动改为纵向；
- 不因为移动端缩小正文到 16px 以下。

MVP 以桌面 Web 为主要验收面，但不能阻止用户在手机上完成章节。

## 13. 可访问性

- 目标至少达到 WCAG 2.2 AA；
- 所有互动可仅使用键盘完成；
- 屏幕阅读器能够读出题目、选项、状态和反馈；
- 图片必须有教学意义明确的替代文字；
- 排序与配对不能只支持拖拽，必须有“上移/下移”或选择式替代操作；
- 动画尊重 `prefers-reduced-motion`；
- 文本放大到 200% 时不丢内容和功能；
- 焦点不能被重新渲染意外重置；
- 评分反馈使用 `aria-live`，但避免重复朗读整道题。

## 14. 首版实现顺序

前端首版只做能够证明闭环的最小纵切：

1. 建立视觉 Token、三栏 Shell 和主题切换；
2. 建立 Catalog、Registry 和 Chapter Package 适配层；
3. 实现 `ChapterRoot`、`Section`、`RichText`、`Concept`、`Example`、`Callout`、`Image`；
4. 实现 `ChoiceQuestion`、`ShortAnswer`、`OrderingTask`、`MatchingTask`；
5. 实现 `SynthesisTask`、`ConfidenceCheck`、`ChapterFeedback`；
6. 接通统一事件协议、保存恢复和错误降级；
7. 完成创建任务、章节学习、学习进度三个页面。

首版不实现：

- Agent 生成任意组件代码；
- HTML/JavaScript Block；
- 代码执行沙箱；
- 音频和视频组件；
- 自由拖拽的页面编辑器；
- 复杂图表、3D 和模拟器；
- 对 json-render 流式 Spec 的正式发布。

## 15. 验收标准

前端 MVP 满足以下条件才算完成：

- 同一套 Catalog 可以渲染至少三类明显不同主题的章节；
- 非法组件名、非法 Props、重复 ID 和失效 children 会在发布前被拦截；
- Agent 无法通过 JSON 改变全局视觉或执行任意代码；
- 一章可以稳定承载 20～25 分钟的正文、图片、3～5 次互动和综合任务；
- 每次作答、提示、重试、信心和章节反馈都能形成统一事件；
- 刷新或暂时离线后，未提交答案不会丢失；
- 键盘和屏幕阅读器可以完成核心学习流程；
- 桌面端具有 Codex 式三栏工作台体验，移动端可完整降级为单列；
- 图片失败、单个组件异常或保存失败不会导致整个章节白屏；
- Chapter Package 与 Renderer 解耦，未来替换或锁定 json-render 版本时不需要重写学习状态协议。

## 16. 参考资料

- [json-render 官方文档](https://json-render.dev/docs)
- [json-render Catalog](https://json-render.dev/docs/core/catalog)
- [json-render Registry](https://json-render.dev/docs/rendering/registry)
- [json-render Validation](https://json-render.dev/docs/core/validation)
- [OpenAI 官方 UI 指南](https://developers.openai.com/plugins/concepts/ui-guidelines)


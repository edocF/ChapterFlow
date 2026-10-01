# ChapterFlow ReAct 工具设计

**状态：** 讨论稿  
**日期：** 2026-09-29  
**范围：** 章节内容生成 ReAct 节点，不包含 Learning History、代码沙箱、音视频与完整 Graph。

## 1. 当前决定

- 网页搜索与正文抽取使用 Tavily；
- 图片搜索使用 Pexels；
- Learning History 工具后续扩展；
- To-do 采用 Agent 私有、可周期性重新注入 Context 的 State Bar；
- 首版不向 Agent 暴露原始命令行；
- 减少相似工具，优先使用带明确 `mode` 或 `action` 的深模块；
- ReAct 自主决定工具调用顺序，代码不把它改造成固定 Workflow。

## 2. 设计原则

### 2.1 什么时候值得成为独立工具

只有当一项能力具有不同的领域语义、权限、费用、延迟、失败方式或持久化副作用时，才单独成为工具。

同一资源上的 `list/read/write/delete` 不应拆成四个浅工具，而应由一个 `workspace` 工具通过 `action` 参数完成。

搜索网页和搜索图片保持独立，因为两者的供应商、返回数据、使用许可和模型判断方式不同。

### 2.2 工具隐藏供应商细节

Agent 使用 ChapterFlow 的稳定 Interface，不直接理解 Tavily 或 Pexels 的原始字段。供应商差异由 Adapter 处理。

例如：

- Tavily 的片段拼接被转换为 `snippets[]`；
- Tavily 的 Markdown 正文可以被物化为工作区资源；
- Pexels 的详情页与图片资源 URL 使用不同字段；
- 费用、请求 ID 和延迟统一放入 `meta`。

将来替换供应商时，不需要重写 System Prompt 和 Chapter Package。

### 2.3 参数合并也有边界

可以用参数合并同一能力的不同深度，但不能制造一个包含大量互斥参数的“万能工具”。

本设计使用：

- `search_content.mode = discover | fetch`；
- `workspace.action = list | read | write | delete | pin`；
- `subtask.action = run | poll | cancel`。

每种模式使用可区分的输入结构，避免 Agent 同时提交互相冲突的参数。

### 2.4 统一结果外壳

所有工具返回统一外壳：

```json
{
  "ok": true,
  "data": {},
  "error": null,
  "meta": {
    "request_id": "internal-request-id",
    "provider": "chapterflow",
    "retryable": false
  }
}
```

失败时：

```json
{
  "ok": false,
  "data": null,
  "error": {
    "code": "RATE_LIMITED",
    "message": "请求暂时受限",
    "suggested_action": "稍后重试或降低结果数量"
  },
  "meta": {
    "request_id": "internal-request-id",
    "provider": "tavily",
    "retryable": true
  }
}
```

Agent只需理解稳定的错误类别和是否值得重试，不处理供应商原始异常。

## 3. 工具分类

### 感知工具

感知工具让 ReAct 获取新的外部信息。默认不修改产品长期状态，可以写入当前运行的临时工作区。

- `search_content`：发现或读取网页资料；
- `search_images`：发现可用于章节的现实照片；
- `workspace` 的 `list/read`：观察当前运行已有资源。

### 执行工具

执行工具改变当前运行状态、保存资源或提交最终结果。

- `workspace` 的 `write/delete/pin`；
- `statebar`：维护并重新注入当前章节的 Agent To-do；
- `create_chapter_package`：创建合法的 Chapter Package 草稿；
- `edit_chapter_package`：原子修改草稿并立即校验；
- `finalize_chapter_package`：通过最终校验后固定正式版本；
- `request_replan`：请求外层重新规划。

### 子任务工具

子任务工具把一个边界清楚、可以独立验收的工作交给临时子任务执行。

- `subtask`：创建、等待或取消一个子任务。

子任务不是每章必用。只有资料量明显超出当前上下文、多个调查可以并行，或者需要独立复核时才调用。

## 4. 通用工具

### 4.1 `workspace`

### 职责

管理当前 `run_id` 下的临时资源，不提供宿主机任意文件访问。

它替代下面这些零散工具：

```text
workspace_list
workspace_read
workspace_write_note
workspace_delete
pin_source
```

统一为：

```text
workspace(action=...)
```

### Interface

```json
{
  "action": "list | read | write | delete | pin",
  "resource_id": "可选",
  "kind": "source | note | outline | draft | image_ref | validation | chapter_package",
  "name": "可选的人类可读名称",
  "content": "write 时提供的文本或 JSON",
  "filters": {
    "kind": "可选",
    "status": "temporary | pinned | all"
  }
}
```

不同 `action` 只接受相关字段，使用可区分 Schema 校验。

### 行为

- `list` 返回资源摘要，不返回全部正文；
- `read` 按 `resource_id` 返回完整内容；
- `write` 创建或覆盖当前运行资源；
- `delete` 只删除未固定的当前运行资源；
- `pin` 将正式采用的来源或图片引用提升为可进入 Chapter Package 的持久记录。

Chapter Package 草稿会作为 `kind=chapter_package` 的受保护资源出现在 Workspace 中：

- `workspace(action="list/read")` 可以查看它；
- `workspace(action="write/delete/pin")` 不能修改它；
- 只有 Chapter Package 专用工具可以改变其内容和生命周期。

### 权限

- 只能访问当前用户、当前学习任务和当前 `run_id`；
- 不能读取任意文件路径；
- 不能修改 Map、Roadmap 或用户状态；
- 临时资源在章节完成后按 TTL 清理；
- `pin` 需要保存来源、署名和关联章节信息。

### 4.2 `statebar`

### 职责

维护 ReAct 当前章节的 To-do。它只给 Agent 使用，不展示给用户；它不是用户学习 Roadmap，也不保存模型私有推理。

### Interface

Agent每次提交完整的当前状态，运行时直接替换上一版：

```json
{
  "phase": "understanding | researching | composing | reviewing | ready | blocked",
  "focus": "当前正在推进的一件事",
  "items": [
    {
      "id": "stable-item-id",
      "label": "核实本章关键事实",
      "status": "pending | active | done | blocked",
      "note": "可选的简短结果或阻塞说明"
    }
  ],
  "note": "给 Agent 自己的简短状态提醒"
}
```

### 行为

- Agent 在开始实质工作时设置第一版 State Bar；
- 每次调用返回并保存完整 State Bar；
- 运行时按 `run_id` 持久化，模型中断后可以恢复；
- `items` 建议保持 3～7 项，只记录可完成、可检查的工作；
- Agent 完成、阻塞或重新拆分一项任务后，应更新 State Bar；
- State Bar 不保存百分比、私有推理或工具调用流水账。

### 运行时重新注入

运行时负责把最新 State Bar 周期性追加到模型 Context 末尾，默认触发条件为：

- 每 4 个模型轮次；
- Context 压缩或运行恢复之后；
- 当前活动项完成但 State Bar 尚未更新时；
- 调用 `finalize_chapter_package` 之前。

注入格式：

```xml
<agent_todo_state>
当前 State Bar 的结构化内容
</agent_todo_state>
<todo_instruction>
继续围绕当前活动项工作；任务状态发生变化后更新 statebar。
</todo_instruction>
```

这是运行时提醒，不是新的用户消息，也不改变本章目标。周期性注入只防止长循环漂移，不强迫 Agent 按固定工具顺序工作。

### 为什么不拆成 To-do CRUD

State Bar 本身很小，每次替换完整状态比 `todo_create/todo_update/todo_complete/todo_list` 更简单，也不会产生补丁顺序和并发合并问题。

### 4.3 `subtask`

### 职责

执行一个可以独立描述和验收的临时子任务，例如：

- 深读一组来源并返回证据摘要；
- 独立检查章节中的关键事实；
- 从候选图片中筛选最适合教学的照片；
- 对章节草稿进行一次独立教学质量审查。

### Interface

```json
{
  "action": "run | poll | cancel",
  "task_id": "poll/cancel 时提供",
  "task": "run 时提供的单一目标",
  "context_resources": ["workspace-resource-id"],
  "allowed_tools": ["search_content", "search_images", "workspace"],
  "deliverable": "期望返回的具体结果",
  "budget": {
    "max_tool_calls": 8,
    "max_minutes": 5
  }
}
```

### 行为

- 子任务只能看到显式传入的 Context 和资源；
- 子任务不继承父 Agent 的全部权限；
- 子任务不能调用任何 Chapter Package 写工具或 `request_replan`；审查子任务只能读取显式传入的 Chapter Package 快照；
- 父 Agent 负责判断子任务结果是否采用；
- 子任务结果写回当前工作区，并返回 `resource_id`。

### MVP 建议

保留 Interface，但第一版可以暂不启用并行子任务。单个 ReAct 已足够验证章节生成闭环；真实运行数据证明上下文或时间成为瓶颈后再开启。

### 4.4 `commandline`：暂缓

原始命令行确实可以避免为每个文件动作创建独立工具，但当前章节 Agent 不需要运行任意代码，也不应该访问宿主环境。

首版使用 `workspace` 已能覆盖列表、读取、写入和删除。暂不注册 `commandline`。

以后确实需要计算、转换文件或生成图表时，可以增加受限命令行：

- 工作目录固定为当前运行沙箱；
- 禁止访问宿主机和其他用户资源；
- 默认关闭网络；
- 限制命令、CPU、内存、输出和运行时间；
- 生成文件仍通过 `workspace` 登记。

## 5. 专用感知工具

### 5.1 `search_content`

### Tavily 实际返回什么

Tavily Search 返回 JSON，不直接返回网页、HTML 文件或 Markdown 文件。

默认每条结果包含：

- 标题；
- 网页 URL；
- 与查询相关的文本片段；
- 相关度；
- 可选发布时间。

默认 `content` 是相关片段，不是全文。开启 `include_raw_content=markdown` 后，Tavily 会把清洗后的正文作为 Markdown 字符串放进 JSON；设置为 `text` 时返回纯文本字符串。它仍然不是文件。

Tavily Extract 同样返回 JSON。它接收已知 URL，默认把正文作为 Markdown 字符串放入 `raw_content`；也可以只返回与指定问题相关的片段。

[Tavily Search 官方文档](https://docs.tavily.com/documentation/api-reference/endpoint/search)  
[Tavily Extract 官方文档](https://docs.tavily.com/documentation/api-reference/endpoint/extract)

### 是否保留 `read_source`

首版不单独暴露 `read_source`，而是把发现与读取作为 `search_content` 的两个模式：

```text
search_content(mode="discover")
search_content(mode="fetch")
```

内部 Adapter 分别调用 Tavily Search 与 Tavily Extract。这样保留语义差异，又避免增加相似工具名。

如果真实使用证明模型经常混淆两个模式，再拆分 Interface，而不是预先增加工具。

### `discover` Interface

```json
{
  "mode": "discover",
  "query": "要寻找的资料",
  "depth": "basic | advanced",
  "max_results": 5,
  "topic": "general | news",
  "language": "zh-cn",
  "strict_language": false,
  "time_range": "day | week | month | year | null",
  "include_domains": [],
  "exclude_domains": [],
  "content": "snippets | markdown"
}
```

运行层固定：

- `include_answer=false`，避免引入供应商的额外总结；
- `include_images=false`，正式图片由 Pexels 提供；
- `safe_search=true`；
- `include_published_date=true`；
- `include_usage=true`，只供成本记录。

`content=snippets` 用于广泛发现来源。`content=markdown` 只在结果数量较少且确实需要全文时使用。

### `fetch` Interface

```json
{
  "mode": "fetch",
  "urls": ["https://example.com/page"],
  "focus": "可选，只返回与当前目标相关的片段",
  "depth": "basic | advanced",
  "format": "markdown | text",
  "materialize": true
}
```

首版限制一次最多读取 5 个 URL。Tavily官方允许更多，但较小上限能控制成本和上下文。

当 `materialize=true` 时，Adapter把正文字符串写成当前工作区的 `source` 资源。工具响应返回 `resource_id`，Agent再通过 `workspace(action="read")` 按需读取。这里的“文件化”是 ChapterFlow 的能力，不是 Tavily 的返回格式。

### 统一输出

```json
{
  "sources": [
    {
      "source_id": "stable-source-id",
      "title": "页面标题",
      "url": "https://example.com/page",
      "snippets": ["相关片段一", "相关片段二"],
      "content_preview": "可选的正文开头",
      "content_format": "markdown | text | null",
      "resource_id": "物化后才存在",
      "relevance_score": 0.81,
      "published_at": null
    }
  ],
  "failures": [],
  "provider_meta": {
    "provider": "tavily",
    "provider_request_id": "request-id",
    "credits": 1
  }
}
```

Adapter必须处理 Tavily Extract 的部分成功：HTTP 200 不代表每个 URL 都成功，失败项进入 `failures[]`。

### Tool Description 要点

```text
用于发现资料或读取已知网页。discover 返回候选来源与相关片段；fetch 读取已经选中的 URL。
搜索片段只用于筛选，关键事实应使用 fetch 阅读正文后采用。
普通查询先使用 basic；结果不足或问题复杂时再使用 advanced。
```

### 5.2 `search_images`

### Pexels 实际返回什么

Pexels Photo Search 返回 JSON，不返回图片文件。

响应包含：

- 图片 ID、原始宽高和文字描述；
- Pexels详情页；
- 摄影师姓名及主页；
- `original`、`large`、`landscape`、`portrait`、`tiny` 等多尺寸图片 URL；
- 分页信息。

其中 `url` 是 Pexels详情页，`src.*` 才是图片资源 URL。

[Pexels API 官方文档](https://www.pexels.com/api/documentation/)

### Interface

```json
{
  "query": "现实照片的搜索描述",
  "orientation": "landscape | portrait | square | null",
  "size": "large | medium | small | null",
  "color": "颜色名、十六进制或 null",
  "locale": "zh-CN",
  "page": 1,
  "per_page": 10,
  "include_previews": true
}
```

### 输出

```json
{
  "images": [
    {
      "image_id": "pexels:2014422",
      "page_url": "https://www.pexels.com/photo/...",
      "width": 3024,
      "height": 3024,
      "alt": "图片描述",
      "avg_color": "#978E82",
      "photographer": "Joey Farina",
      "photographer_url": "https://www.pexels.com/@joey",
      "src": {
        "original": "https://images.pexels.com/...",
        "large": "https://images.pexels.com/...",
        "landscape": "https://images.pexels.com/...",
        "portrait": "https://images.pexels.com/...",
        "tiny": "https://images.pexels.com/..."
      },
      "attribution_text": "Photo by Joey Farina on Pexels"
    }
  ],
  "pagination": {
    "page": 1,
    "per_page": 10,
    "total_results": 10000,
    "has_next": true,
    "has_previous": false
  }
}
```

当 `include_previews=true` 时，工具除 JSON 外，还向支持视觉输入的模型附带低分辨率预览。Agent不能只凭 `alt` 判断图片是否适合教学。

### 采用图片

搜索结果不会自动进入正式 Chapter Package。Agent选中后，使用 `workspace(action="write", kind="image_ref")` 保存完整元数据，再使用 `workspace(action="pin")` 固定。

首版 Chapter Package可以保存 Pexels资源 URL与署名信息；是否下载到自有对象存储是后端资源策略，不由Agent决定。

### Tool Description 要点

```text
用于寻找现实人物、物体、地点和情境照片。返回照片预览、不同尺寸 URL、Pexels详情页和摄影师信息。
它不适合流程图、公式图或科学机制示意图。没有教学价值明确的照片时，不必选择图片。
```

## 6. 专用执行工具

### 6.1 `create_chapter_package`

### 职责

创建一份符合 Draft Schema 的最小合法骨架，并登记为 Workspace 中的受保护资源。

它只负责从“不存在”进入“Draft”，每个章节只调用一次。

### Interface

```json
{
  "chapter_id": "本章业务 ID",
  "title": "暂定标题",
  "learning_goal": "本章唯一核心目标",
  "roadmap_node_ids": ["node-id"],
  "estimated_minutes": 25,
  "schema_version": "chapter-package-v1"
}
```

### 返回

```json
{
  "package_id": "chapter-package-id",
  "resource_id": "workspace-resource-id",
  "version": 1,
  "status": "draft",
  "validation": {
    "structurally_valid": true,
    "ready_to_finalize": false,
    "errors": [],
    "remaining_requirements": [
      "尚未添加章节内容块",
      "尚未添加综合任务",
      "尚未生成 Chapter Handoff"
    ]
  }
}
```

Agent随后通过 `workspace(action="read", resource_id=...)` 读取完整草稿。

### 6.2 `edit_chapter_package`

### 职责

这是 Chapter Package 的唯一修改入口。它原子修改元数据、内容块、互动评估、来源和 Handoff，并在同一次调用内校验修改结果。

Agent 不直接手写并输出最终 JSON，也不使用 `workspace` 修改 Chapter Package。`workspace` 只负责读取它以及保存资料、笔记和辅助草稿。

### Interface

```json
{
  "package_id": "chapter-package-id",
  "expected_version": 3,
  "changes": [
    {
      "op": "set_metadata | upsert_block | remove_block | move_block | set_assessment | set_sources | set_handoff",
      "target_id": "按 op 提供",
      "after_id": "move/upsert 时可选",
      "value": {}
    }
  ]
}
```

### 每次修改都在一次调用中校验

执行顺序全部发生在工具内部：

```text
读取 expected_version
→ 在副本上应用全部 changes
→ 校验新的完整草稿
→ 有结构错误：整次修改回滚并返回错误
→ 结构合法：保存新版本并返回检查结果
```

不需要先调用修改工具，再调用校验工具。

草稿阶段允许内容尚未完成，但必须保持结构合法。因此返回两层检查结果：

- **结构错误 `errors`：** 未注册 Block、字段类型错误、重复 ID、引用不存在、json-render Props 不符合 Catalog。修改被拒绝，不增加版本；
- **完成要求 `warnings/remaining_requirements`：** 尚缺综合任务、Handoff、来源或足够互动。修改可以保存，但不能 `finalize`。

### 返回

```json
{
  "package_id": "chapter-package-id",
  "version": 4,
  "applied": true,
  "validation": {
    "structurally_valid": true,
    "ready_to_finalize": false,
    "errors": [],
    "warnings": [],
    "remaining_requirements": [
      "缺少 Chapter Handoff",
      "综合任务尚未关联评估 Rubric"
    ]
  }
}
```

Agent需要查看修改后的完整正文时，继续使用 `workspace(action="read")`，不增加 `read_chapter_package`。

### 6.3 `finalize_chapter_package`

### 职责

将已完成的草稿固定为不可覆盖的正式版本。它不接受内容修改。

### Interface

```json
{
  "package_id": "chapter-package-id",
  "expected_version": 4,
  "review_resource_ids": ["可选的教学质量审查结果"]
}
```

### 行为

工具再次运行与编辑阶段相同的结构校验和完整性检查：

- 通过：生成不可覆盖的正式版本，返回章节 ID、版本和 json-render Spec；
- 失败：保持 Draft 状态，返回精确字段路径与修复提示；
- 不允许保存半个正式版本。

因此不创建 `read_chapter_package`、`validate_chapter` 或 `submit_chapter`。

### 教学质量终审

Schema 校验只能判断“能不能正确解析”，不能判断“是不是一章好教材”。教学质量终审采用两种方式之一：

- Agent 按 System Prompt 的提交前检查自行审阅；
- Agent 使用通用 `subtask` 创建只读审查任务，将审查结果写入工作区，再调用 `edit_chapter_package` 修正。

终审不是独立专用工具，也不能绕过 `finalize_chapter_package` 的机器校验。

- 成功：正式章节 ID、版本和渲染所需的 json-render Spec；
- 失败：字段路径、错误代码和修复提示；
- 单个组件错误不能导致半个正式版本被保存。

### 6.4 `request_replan`

### 职责

当本章任务本身不可执行、缺少关键前置或与 Roadmap 冲突时，请求外层 Graph重新规划。

### Interface

```json
{
  "reason": "一至两句话说明阻塞事实",
  "evidence_resource_ids": ["source-or-history-id"],
  "suggested_change": "建议外层判断的调整方向"
}
```

它不直接修改 Map、Roadmap 或用户状态。

## 7. 暂缓的工具

首版不包含：

- Learning History 搜索与读取；
- 原始命令行；
- 任意网页或 JavaScript执行；
- 沙箱代码组件；
- 音视频生成；
- 独立的 `read_source`；
- 独立的 `read_chapter_package`、`validate_chapter` 与 `submit_chapter`；
- 为 Workspace每个动作创建单独工具。

## 8. 首版工具清单

### 通用工具

- `workspace`
- `statebar`
- `subtask`：保留 Interface，可暂不启用并行实现

### 专用工具

- `search_content`
- `search_images`
- `create_chapter_package`
- `edit_chapter_package`
- `finalize_chapter_package`
- `request_replan`

实际首版启用八个：

```text
workspace
statebar
search_content
search_images
create_chapter_package
edit_chapter_package
finalize_chapter_package
request_replan
```

## 9. 一次典型运行

以下只是可能发生的路径，不是写死的 Workflow：

```text
statebar：建立本章 To-do
→ search_content(discover)：寻找候选来源
→ search_content(fetch)：精读选中的来源并物化到工作区
→ workspace(read)：按需读取材料
→ workspace(write)：保存提纲、笔记或辅助草稿
→ create_chapter_package：创建合法骨架
→ edit_chapter_package：构建章节，每次修改自动校验
→ search_images：寻找现实照片
→ workspace(write/pin)：固定采用的图片与来源
→ statebar：进入检查阶段
→ Agent 自检或 subtask 审查
→ edit_chapter_package：修正审查问题并自动校验
→ finalize_chapter_package：固定最终版本；失败则继续修改
```

ReAct可以跳过任何不需要的动作，也可以在提交前回到搜索和修改。

## 10. 后续验证重点

进入实现前只需要验证四件事：

1. 模型能否稳定区分 `search_content.discover` 与 `fetch`；
2. `statebar` 全量替换是否比 To-do CRUD 更稳定；
3. Pexels预览是否足以让模型正确挑选教学图片；
4. `edit_chapter_package/finalize_chapter_package` 的校验结果是否能让模型自行修复并继续工作。

如果第一项在原型中频繁失败，再把 `fetch` 拆为独立 `read_source`，而不是现在预先增加工具。

## 11. 调研依据

详细返回格式与官方字段记录在：

[Tavily 与 Pexels 工具返回格式调研](../research/2026-09-29-tavily-pexels-tool-payloads.md)

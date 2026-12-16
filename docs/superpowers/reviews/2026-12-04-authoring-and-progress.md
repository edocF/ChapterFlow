# 试用反馈修复

## 已修改

| 问题 | 实现 |
| --- | --- |
| Note 混入正文、研究和工作日志 | Livingbook identity 和 learning reference 明确 ONLY 保存学习者观察、理解判断、不确定性与教学调整。路线、正文和临时研究各归原有文件。 |
| 代码块缺少标识 | RichText 与对话 Markdown 共用代码块渲染：语言、保留缩进、横向滚动、复制及复制失败反馈。 |
| 首次生成很多薄章 | 默认指令与身份要求先完成一章；首次保存校验拒绝多章，并在同一执行中返回修正。提示词要求围绕一个目标展开讲解、推导示例和练习反馈，默认含练习约 20–25 分钟。 |
| 需要 Agent 编写交互内容 | 增加 InteractiveDemo，props 保存 HTML/CSS/JavaScript，与章节一起校验、存库、读取。手动启动，可重置和停止。不新增业务工具。 |
| 无法判断执行到哪 | 订阅已有模型、沙箱、工具及终态事件；补充文件路径、工具成功状态、时间和校验/保存事件。输入框上方固定显示阶段、距上次事件时间、断线提示和最近记录。修复状态 GET 抢先关闭 SSE、丢失回放的竞态。 |

主要位置：`chapterflow/prompts/livingbook-identity.md`、`skills/livingbook/references/`；`agent/graph.py`、`runtime/events.py`、`runtime/runner.py`、`livingbook/completion.py`；界面的 `turn-client.ts`、`use-book-workspace.ts`、`BookWorkspace.tsx`、`ExecutionProgress.tsx`、`CodeBlock.tsx`、`InteractiveDemo.tsx` 与章节 catalog/registry/共享 schema。

## 验证

- Python 全量：255 通过、3 跳过；界面全量：100 通过。
- Pyright、相关 Ruff、TypeScript 构建与契约同步检查通过。
- 独立审查发现 SSE 回放竞态，已修复并增加相应回归测试。
- `python -m checks.check_livingbook_authoring_ui` 使用隔离书库、真实 AgentLoop/HTTP/SQLite 和受控模型，不调用付费 API。
- 实际浏览器验证：Python 围栏代码正确显示；并发滑块从 2 调到 8，结果从 8 秒变成 2 秒；重置、停止有效。执行显示工具路径、校验、保存和完成记录，最终进度卡固定在输入框上方。
- iframe 使用 `sandbox="allow-scripts"`，不启用同源权限，不提供宿主桥接；子文档 CSP 限制资源，应用及 Vite 响应限制外部 frame 导航。浏览器验证闭合 script/style 标签作为文本显示，外部导航被阻止。

## 使用与边界

已构建界面资源。当前 8000 服务仍是旧进程，需在原运行终端停止后重新执行：

```powershell
.\.conda\python.exe -m chapterflow gateway --port 8000
```

随后刷新页面。既有书和 Note 不会自动重写。内容充实程度由教学提示词引导；结构校验不判断教学质量，本轮未额外调用真实模型验证新成品。交互实验执行浏览器 JavaScript，不执行 Python，也不将其内部操作自动记录为作答；正式练习继续使用既有题型组件。iframe 不是进程级 CPU 隔离，不能保证死循环脚本仍可立即停止。进度是 Runtime 保留的最近事件，不另存 SQLite；服务重启后不保留执行日志。

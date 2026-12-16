# Task 8/9 验收与 Review

2026-12-03。已完成，未提交、未推送，未进入 Task 10。

## 关键结果

- 默认真实书架，创建后从聊天和零章节开始；明确点击“生成书本”才请求 book 输出。原演示通过“体验演示”保留，按需加载。
- 真实章节、路线、Note、对话和学习记录均来自书本接口；目标修改带 revision，Note 按需读取。hash 保存书/章定位，阅读位置和答题草稿按书/章/版本隔离。
- 共用 Turn/SSE：刷新核对已有执行，pending 由用户明确恢复。断线不取消、响应不明不重发，最终消息与章节以服务器存储为准。
- 作答/反馈批次按书隔离并保留原 ID 重试，确认后移除。页面区分待同步与已保存；反馈不会自动触发下一章，也不声称已被 Agent 使用。

## 主要入口

| 文件 | 作用 |
| --- | --- |
| `ui/src/services/http.ts`、`turn-client.ts` | 共用请求、错误码、超时、SSE 去重/核对/释放 |
| `ui/src/services/book-service.ts` | 书本读写、章节校验、对话分页和提交不明标记 |
| `ui/src/events/book-event-queue.ts` | 不可变待同步批次及回执检查 |
| `ui/src/reading/use-book-workspace.ts` | 页面请求生命周期、执行恢复和事件同步 |
| `ui/src/pages/BookLibrary.tsx`、`BookWorkspace.tsx` | 真实书架和三栏阅读/对话界面 |
| `ui/src/components/reading/BookRecords.tsx` | 查询已保存的学习记录 |
| `ui/src/app/App.tsx`、`DemoApp.tsx` | 实际入口/定位与原演示分开 |
| `ChapterRenderer.tsx`、`LearningRuntime.tsx` | 正确章序、版本草稿、可恢复的存储错误及提交前大小检查 |

Vite 同源代理增加 `/books`；正式服务仍由原 Gateway 提供界面。本轮未修改 Python 业务接口或增加依赖。

## 验证

- UI **86 项通过**（原有 64 项保留），覆盖真实建书、聊天/生成、恢复、分页对话、按需 Note、事件重试和演示入口。
- TypeScript、production build、contract:check 通过；演示拆为按需加载，最终构建无大块警告。
- 既有书本 HTTP、生成完成与 Gateway 集成：**20 项通过**。本轮没有重跑依赖旧 PostgreSQL 的测试。
- 实际浏览器 + 隔离 SQLite：验证真实建书、零章节、修改目标、正式章阅读、提交答案后查询记录、Note、无模型 503，以及 1440 桌面/390 窄屏。临时浏览器和验收服务已关闭，未改用户书库。
- 生成链路用模拟 HTTP/SSE 与既有受控 provider 集成测试验证，未调用真实模型或 Docker。

## Review 修正

独立审查的 3 个 P2 均已失败复现后修正：草稿存储异常阻断 emit；超长反馈永久堵住事件队列；真实书误标“演示模式”。现在存储失败保留当前页输入并告知用户，超长内容保持可编辑，模式标记按入口区分。

另外补测修正同书旧恢复响应覆盖新完成状态。实际窄屏检查修正正文被侧栏边缘遮挡、对话错误不可见及选择目录后不收起的问题。

Task 10 仍需实现反馈实际交给 Agent 并影响后续章、两章闭环及真实模型质量验收。ask_user 交互协议仍是后续功能；当前使用普通聊天澄清。

# Task 8：客户端服务接入计划

> 实施时使用 superpowers:executing-plans；逐步验证，保留现有工作区，不自动提交或推送。

**状态：已完成。** 与 Task 9 一起验收，见 [Review](../reviews/2026-12-03-livingbook-task8-9.md)。

**目标：** 给界面提供真实书本的读取、执行和事件提交能力，Task 9 可以直接调用。

**实现方式：** 从现有陪读服务抽出共用 HTTP/Turn/SSE，再新增书本服务和待发送事件队列。复用 Task 6 接口，保留演示入口。

**技术：** TypeScript、fetch、EventSource、现有章节校验器、Vitest；不新增依赖。

**依据：** [总计划](2026-12-01-livingbook-local-files.md)、[书本 HTTP 接口](2026-12-02-task6-book-http.md)。

## 本轮边界

Task 8 完成服务能力和测试；页面、阅读布局和真实书本状态展示由本轮同时执行的 Task 9 接入。当前服务器的单活跃 Turn、SQLite 持久化和章节格式沿用。反馈交给 Agent、自动调整下一章与 ask_user 不在本轮增加。

服务类型直接对应现有接口，不建立额外 DTO 转换层。真实书本使用服务器返回的 book_id，不能把演示 taskId 当成书本身份；会话由服务器派生。

## 改哪里

以下路径均相对于项目根目录。

| 文件 | 怎么改 |
| --- | --- |
| 新增 `ui/src/services/http.ts` | 共用 JSON 请求、15 秒超时和取消信号；错误保留 HTTP 状态及服务端 code，取消请求不等于取消 Agent |
| 新增 `ui/src/services/turn-client.ts` | 抽出启动、查询、订阅和取消 Turn；统一事件去重、重连核对与资源释放 |
| 修改 `ui/src/services/live-companion.ts` | 调用共用传输，保留现有导出函数、陪读消息组织和旧缓存兼容 |
| 新增 `ui/src/services/book-service.ts` | 封装书本接口，恢复消息与执行状态；正式章节复用 `parseChapterPackage` 校验 |
| 新增 `ui/src/events/book-event-queue.ts` | 按 book_id 保存未确认的事件批次，确认写入后移除；不改现有演示 eventStore |
| 新增对应测试 | `services/turn-client.test.ts`、`services/book-service.test.ts`、`events/book-event-queue.test.ts`；原陪读测试继续通过 |

## 书本服务提供什么

| 调用 | 对应能力 |
| --- | --- |
| `createBook`、`listBooks`、`getBook` | 创建、书架、目标/路线/Note 索引和正式章节目录 |
| `readBookFile`、`getChapter` | 按需读取 Note/书稿、指定正式章节版本；不预读全部文件 |
| `getMessages`、`getExecution`、`recoverBook` | 分页对话、当前执行、刷新后的恢复核对 |
| `startBookTurn`、`resumeBookTurn`、`cancelBookTurn` | 聊天、生成、明确恢复、取消；继续返回/使用原 Turn 地址 |
| `updateGoal` | 带 expected_revision 保存目标，可明确要求 cancel_active；冲突不自动覆盖 |
| `appendEvents`、`getEvents` | 原格式提交与分页读取作答/反馈；复用现有 LearningEvent 类型 |

共用传输提供 `startTurn(url, body)`、`getTurn`、`listTurns`、`watchTurn`、`cancelTurn`。书本服务调用 `/books/{id}/turns`，旧陪读仍调用 `/turns`；订阅结果均由 `/turns/{id}` 确认。

## 四步实施

每一步先写失败用例，再实现并运行对应测试。

### 1. 抽出共用 HTTP / Turn 传输

- [x] 将现有 request、Turn 查询和 SSE 逻辑迁到上表两个文件，旧陪读改为调用它们。
- [x] `watchTurn` 返回清理函数；离开页面只关闭订阅，只有明确 cancel 才调用取消接口。支持调用方 AbortSignal，并与请求超时组合。
- [x] 同一订阅按 seq 去重；新订阅重放时重建临时进度。遇到 turn_finished、stream_gap 或连接异常，查询真实 Turn；SSE 文本只作进度，不能作为最终书本或成功标志。
- [x] 测试：重复事件只处理一次、清理后无回调、断线不会取消执行、最终结果覆盖临时进度；原 11 项陪读测试继续通过。

### 2. 接入书本接口和恢复

- [x] 实现上表书本调用；校验必要响应字段，章节调用现有校验器。保留空章节、空对话、空目标及 warnings，不拿演示数据补齐真实书本。
- [x] 普通聊天只传 message；生成加 required_output="book"；恢复只传 resume=true，不附新消息或重设交付要求。对话按服务端 message_id 合并去重，不再维护正式聊天副本。
- [x] `recoverBook(bookId)` 读取书本、最近消息及 execution；运行中订阅对应 Turn，pending 只暴露可恢复状态，等待明确 resume。Turn 已过期或服务器重启时，以 checkpoint 消息和书库恢复资料，不假装恢复全部 SSE。
- [x] POST 超时/断线后，先查 execution 和保留的 Turns；可跟随确认属于本书的执行，但无法证明本次提交是否接受时返回“提交未确认”，保留输入，**不自动重发或 resume**。只在浏览器保存核对所需的 book_id、旧/新 turn_id 和提交标记。
- [x] 完成生成后重新读取书本目录与消息；修改目标遇到 409 重新读取 revision，不自动覆盖或改为取消。无模型时资料照常读取，执行错误保留 503。
- [x] 测试：零章节、坏章节拒绝、warnings、分页消息、聊天/生成/resume 请求体、POST 响应丢失、重启无 Turn、pending 不自动执行、旧 revision、无模型，以及释放订阅后旧响应不回写。

### 3. 保存并提交作答/反馈

- [x] 队列提供 `enqueue(bookId, events)` 与 `flush(bookId)`；入队时生成一次 input_id，保存不可变批次。每批最多 100 条；只接收现有六类事件，排除 answer_changed/answer_evaluated。
- [x] chapter_id/version/interaction_id 来自实际正式章节。重试保持 input_id、event_id 和原内容；不会将旧版本答案改挂到新版本。
- [x] `flush` 按书本顺序提交；只有有效回执确认批次/事件后才移除。网络错误留待再次 flush，409/422 保留并返回错误；本地存储失败要明确报错，不能悄悄丢失待提交数据。
- [x] 测试：按书隔离、重启仍在、成功后移除、确认响应丢失后原批重试、冲突不换 ID 重发、旧版本不改写、本地事件不上传及存储失败。

### 4. 组合验收

- [x] 用模拟 HTTP/SSE 跑通“建书 → 聊天 → 生成完成 → 重读正式章 → 提交反馈 → 刷新恢复”，明确断线/取消/重启各自的行为。
- [x] 运行 UI 全部测试、typecheck、build、contract:check；原演示与陪读测试保持通过。服务端协议原则上不改，新增调用形状与现有 HTTP 集成测试核对。

验收命令：`npm --prefix ui run test:run`、`npm --prefix ui run typecheck`、`npm --prefix ui run build`、`npm --prefix ui run contract:check`，均须成功退出。

## 最容易出错的五处

**提交响应丢失时重复执行、重放进度被当成最终回复、过期 Turn 被当成聊天丢失、跨书旧回调覆盖当前书、重试事件换 ID 导致重复保存。** 对应测试分别落在第 1–3 步。

完成标准：Task 9 无需再写 HTTP/SSE 或提交重试逻辑，就能接真实书本；本轮不改页面，也不宣称反馈已被 Agent 使用。

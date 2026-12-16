# Task 6：书本 HTTP 接口

**状态：已实施。验收见 [Task 6 Review](../reviews/2026-12-02-livingbook-task6.md)。未进入 Task 7。**

## 做什么

让客户端通过 book_id 创建/读取书本、聊天或生成、修改目标，并把用户作答和反馈存入 SQLite。继续使用现有 Runtime、Turn 和 SSE。

## 改哪里

| 文件 | 改动 |
| --- | --- |
| 新增 `chapterflow/api/book_routes.py` | 书本 HTTP 路由 |
| 新增 `chapterflow/api/schemas/books.py` | 仅定义创建书本、开始执行、修改目标三个请求输入；学习事件复用已有格式 |
| 新增 `chapterflow/livingbook/service.py` | 合并工作区、正式书库和 checkpoint 的读取，协调目标修改与取消 |
| `chapterflow/livingbook/database.py` | 登记零章节书本，增加事件批次/事件两张表及读写方法 |
| `chapterflow/livingbook/workspace.py` | 创建时支持代码指定 book_id；列表只读身份信息，坏路线不拖垮书架 |
| `chapterflow/api/routes.py` | 抽出共用 Turn 启动/登记逻辑；通用入口也执行相同书本检查 |
| `chapterflow/api/app.py` | 注册路由、初始化存储；无模型时仍可读取书本、保存作答 |

Task 5 已有 required_output、整书完成检查和保存逻辑，本任务直接复用。

## 接口

| 接口 | 用途 |
| --- | --- |
| `POST /books` | 创建工作区和书本身份，返回 book_id；初始允许零章节 |
| `GET /books` | 书架摘要 |
| `GET /books/{id}` | 目标、路线、Note 索引、正式章节目录和版本 |
| `GET /books/{id}/files?path=notes/a.md` | 读取公开书稿及 revision，不开放私人状态或宿主路径 |
| `GET /books/{id}/chapters/{chapter_id}?version=1` | 从数据库读取正式章节，省略 version 取当前版本 |
| `GET /books/{id}/messages` | 从 checkpoint 读取用户和助手对话 |
| `GET /books/{id}/execution` | 查询当前执行与是否有待恢复工作 |
| `POST /books/{id}/turns` | 聊天、生成或恢复；返回原有 SSE/result/cancel 地址 |
| `PATCH /books/{id}/goal` | 带 expected_revision 修改目标，可明确要求先中断当前执行 |
| `POST /books/{id}/events`、`GET /books/{id}/events` | 保存与分页读取用户作答、提示使用、信心和章节反馈 |

开始执行的 session_key 由服务器按 book_id 派生，客户端不能替换。

## 关键行为

- **聊天与生成**：普通聊天不要求产书；生成传 `required_output="book"`，沿用 Task 5 保存成功后才完成的规则。resume 保留原交付要求。
- **消息恢复**：消息继续用现有 checkpoint，不另存聊天副本；过滤工具消息、自动校验报告和未验收助手候选。重启后可查询消息并明确 resume，不承诺恢复全部 SSE 进度。
- **目标修改**：运行中默认返回 409；传 `cancel_active=true` 才先取消本书执行、等待收尾，再按 revision 保存。存在崩溃遗留 pending 时先恢复/结束旧工作；不自动重新生成。
- **作答与反馈**：保存到 library.sqlite，关联真实 book/chapter/version/interaction；允许提交旧正式版本的答案。同批次/事件重试不重复写，ID 相同但内容不同返回 409，整批事务回滚。
- **部分可用**：单本工作区损坏不让整个书架失败；数据库中的正式章仍可读。无模型不影响资料和事件接口，执行接口返回 503。

## 数据与执行范围

| 内容 | 存放位置 |
| --- | --- |
| goal、roadmap、Note、章节源文件 | 现有磁盘工作区 |
| 正式书、章节、作答与反馈 | library.sqlite |
| 对话与执行恢复 | 现有 checkpoints.sqlite |

增加的两张表是 `learning_event_batches` 和 `learning_events`：记录批次去重、事件 ID、书本/章节/版本、互动、原始 payload 和服务器分页游标。复用已有六种学习事件；页面内部的 answer_changed/answer_evaluated 不上传。

保留当前单个活跃 Turn 限制；书本入口和原 /turns 共用控制锁与 SessionGuard，防止开始执行和修改目标互相穿插。取消不撤销已提交的正式书。

本任务完成服务器接口；UI 整体接入仍在 Task 8/9。不增加调度器、发布工具、records 目录或 PostgreSQL 迁移。

## 实施与验收

1. 先完成书本创建/读取和无模型模式，验证零章节、旧工作区登记、损坏隔离。
2. 接入现有 Turn/SSE、消息查询和目标修改，验证取消、revision 冲突、重启恢复及内部消息过滤。
3. 完成作答/反馈事务存储，验证版本关联、重试去重和冲突回滚。
4. 跑通“建书 → 生成并保存 → 读章 → 提交答案/反馈 → 中断并改目标 → 重启读取”的 HTTP 链路，并通过原 Python、Runtime/SSE 与静态检查。

依据：[Livingbook 设计](../specs/2026-12-01-livingbook-agent-design.md)、[Task 5](2026-12-02-task5-publish-chapter.md)。

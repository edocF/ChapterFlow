# Task 6 验收与 Review

2026-12-02。已完成，未提交、未推送，未进入 Task 7。

## 关键结果

- 书本 HTTP 支持建书、书架、书稿、正式章节、消息、执行状态、聊天/生成/恢复、改目标与学习事件。
- 两条执行入口共用原 Runtime、Turn/SSE、控制锁和 SessionGuard；仍只允许一个活跃 Turn。只增加三个书本请求模型，没有新增 Agent 工具或调度器。
- 对话继续读写 checkpoint；对外消息过滤工具、内部校验报告和未验收候选。重启后显式 resume，保留原 book 交付要求。
- 改目标检查 revision；运行中默认 409，明确取消时等本书收尾再保存，不取消其他书。崩溃遗留 pending 阻止改目标和新输入。
- SQLite schema 1 自动升级为 2，保留正式章节；仅新增事件批次和事件两表。事件校验真实书/章/版本/互动，允许旧版本，重试去重、冲突整批回滚。
- 无模型时资料、消息及事件接口可用，执行返回 503。坏工作区/路线以 warning 隔离，正式章节仍可读；登记失败留下的有效 manifest 可自动补登记。

## 代码入口

| 文件 | 作用 |
| --- | --- |
| `chapterflow/api/book_routes.py`、`schemas/books.py` | 书本路由与三个写请求 |
| `chapterflow/livingbook/service.py` | 合并文件/书库/checkpoint，协调开始执行和改目标 |
| `chapterflow/livingbook/database.py` | 空书登记、schema 升级、事件事务与游标 |
| `chapterflow/livingbook/workspace.py` | 指定身份建书、隔离坏目录、返回安全路线节点 |
| `chapterflow/api/app.py`、`routes.py` | 存储生命周期、无模型模式、共用执行与错误码 |

## 验证

- Python 全量：**217 passed，2 skipped**。跳过项为 Windows 链接权限限制；有一项既有 SDK 弃用提示。
- HTTP 集成覆盖：建书 → 聊天 → 生成保存 → 读章 → 提交反馈 → 取消并改目标；另验证真实 SQLite 关闭重开、pending 阻止新输入、显式恢复及消息 ID 稳定。
- 事件测试覆盖旧版本、跨书/未知互动拒绝、重复批次/事件、冲突整批回滚、大小/非有限数/整数边界与 schema 1 升级。
- 原 HTTP/SSE 验收 **10 项通过**；本地 checkpoint 关闭重开恢复检查通过。
- Ruff、Pyright 通过；UI **64 项通过**，TypeScript 与共享契约漂移检查通过。
- 独立 review 的两个 P2 均已失败复现后修正：SQLite int64 越界导致 500；YAML 自引用/深嵌套导致详情序列化失败。

本轮 HTTP 生成测试使用受控 provider 和文件沙箱替身，没有调用真实模型或重跑 Docker 验收。UI 仍使用现有演示数据；整体书本界面接入留在 Task 8/9。没有新增发布工具、书本 records 目录或 PostgreSQL 迁移。

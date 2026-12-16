# Task 5 验收与 Review

2026-12-02；已完成，未提交、未推送，未进入 Task 6。

## 关键结果

- Agent 使用原 read/write/edit/exec 工具编写分文件 book，无新增发布工具、operation_key 或发布回执表。
- 组件候选在保存前检查；编辑使用 preview + 原 patch + 基础 revision，保护原内容和大文件编辑。
- book 生成结束前组装并调用现有 ChapterPackage 契约；错误反馈在当前预算内修复，耗尽预算则失败。
- 正式书与章节在 library.sqlite 整书事务保存后才报告 Turn completed；同内容重试不增版，旧基础版本不能覆盖新结果。
- 普通聊天不要求产书；通用 Agent 的原状态形状、后台助手权限与 SSE wire format 保持。

## 主要代码入口

| 入口 | 作用 |
| --- | --- |
| `chapterflow/livingbook/sources.py` | 文件协议、严格 JSON、组件检查与有界整书快照 |
| `chapterflow/livingbook/files.py` | 现有文件工具后端的校验与预览 CAS |
| `chapterflow/livingbook/database.py` | books/chapters/chapter_versions 三表；整书事务与版本 |
| `chapterflow/livingbook/completion.py` | 捕获、检查、内部修正报告与最终保存 |
| `chapterflow/livingbook/agent.py` | 业务装配，未注册新工具 |
| `chapterflow/agent/graph.py`、`loop.py` | 注入可选完成节点，保留原工具执行图和预算 |
| `chapterflow/runtime/runner.py`、`api/schemas/turns.py` | 可选 required_output；取消与原 Turn/SSE 复用 |
| `chapterflow/skills/livingbook/references/authoring.md` | Agent 按需读取的分文件格式与示例 |

## 验证

- Python 离线回归：**183 passed，2 skipped**。跳过项是 Windows 当前权限不允许创建链接的既有用例；另有 SDK use_server_proxy 弃用提示。
- Ruff、Pyright：通过。
- 原有检查：第 6 课 22 项、第 7 课 20 项、第 8 课 15 项、HTTP 10 项、context preview 3 项通过。
- UI：64 项通过；TypeScript 与共享契约漂移检查通过。阅读器正式协议没有变化。
- 真实 Docker：`checks/check_book_completion.py` 通过。验证正常分文件写入、非法编辑保留原内容、70 KiB 组件小 patch、预览后并发修改、坏书稿不得 completed、整书保存、提交后关闭重开 checkpoint/DB 不重复增版。
- wheel 使用独立构建目录成功；隔离导入验证 source schema 与 authoring Skill 已打包，已移除的 read_context 不在 wheel 内。旧默认 build 暂存有历史元数据冲突，未删除用户目录，采用独立 build/bdist 验证。

真实验收使用受控 provider，没有调用真实模型服务；不证明教材内容质量。测试沙箱与临时业务库/checkpoint 已清理，源书稿 `373439212ec147e29b188353fa8d2334` 保留供检查。先前主链路验收的源书稿 `2cc1068338134fd9b9efdd5d0e2a850d` 也保留。

## 独立审查与修正

reviewer 发现三项 P2，均已失败复现后修正：

1. 大文件小编辑误将完整候选作为 write 输入，触发 64 KiB 限制：改为提交原 edit patch，并保留显式 base_revision。
2. 深层 JSON 的 RecursionError 未返回校验报告：转为 invalid_json，并限制嵌套深度。
3. 解码后的孤立代理项及溢出非有限数通过校验、保存阶段失败：严格检查 Unicode/数值，补 Agent 收到内部报告后在同一预算修复的回归。

复核确认上述项关闭，没有剩余阻碍。另覆盖了预览后的父读取推进缓存不能授权覆盖旧候选，以及取消时数据库队列必须完成回滚/关闭的边界。

## 范围边界

Task 6 书本创建/读取 HTTP、SQLite 学习事件、用户消息查询投影仍未实施；因此没有把内部校验报告暴露成新的用户消息接口。原 `/turns` 仅增加可选 `required_output="book"`，resume 保留 checkpoint 中的交付要求。

CLI 使用 `agent --session "livingbook:<book_id>" --message "生成书本" --output book`；普通聊天省略 --output，恢复使用 --resume。目标/路线/Note 不自动注入，成品不创建 published 归档。

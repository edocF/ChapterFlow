# Task 7 验收与 Review

2026-12-03。已完成，未提交、未推送，未进入 Task 8。

## 关键改动

- `chapterflow/prompts/livingbook-identity.md`：明确自然澄清、教学自主权、请求范围、按需读取入口及生成完成边界，继续用 XML 组织。
- `chapterflow/skills/livingbook/SKILL.md`：扩展现有 Skill 的触发条件，按学习组织/章节创作读取两个参考文件。
- 新增 `references/learning.md`：目标、路线作为 Note 索引、观察与推断、旧版/矛盾反馈、讲解练习对齐及资料读取规则。
- `references/authoring.md`：修正互动题示例缺失必填 explanation；显式给出完整根引用。文档 JSON 示例现在通过真实源文件与整书契约。
- 按 review 意见统一混合格式：XML 划分职责/场景，内部使用 Markdown 标题、列表、代码与链接；关键约束用 MUST、ONLY 等大写词强调。身份 XML、Skill 引用和示例相关 15 项检查通过。
- 回归另发现 `api/book_routes.py` 的事件读取路由误调用 `ressolve`；仅修正为已有 `resolve`，未改变协议。

## 角色边界

Agent 可自主选择讲解顺序、例子和练习；明确请求即可开始，无固定问卷或教学阶段图。重大目标变更需要澄清，续写/重写遵守用户授权范围。

只根据实际提供的反馈归纳 Note，区分用户陈述、答案观察与推断；不复制原始流水，不冒充已读取数据库。当前事件自动递送、ask_user 暂停协议和真实书本 UI 均未在本任务实现。没有新增工具、DTO 或自动上下文注入。

## 验证

- 新示例测试先在旧 assessment 示例上失败，补齐后通过；路线示例也经实际 BookWorkspace 写入和解析，验证共享 Note 引用。
- 示例、身份 XML、实例隔离、无自动书稿注入、整书完成等定向检查：**25 项通过**。
- 离线回归：**204 passed，2 skipped**；跳过项是 Windows 链接权限限制，另有既有 SDK 弃用提示。命令：`python -m pytest -q --ignore=tests/integration/persistence`。
- 全量回归停在旧 PostgreSQL 测试的连接/迁移阶段，已中断；本次不宣称 PostgreSQL 集成验证通过。
- Ruff、Pyright、所改已跟踪文件的 diff 空白检查通过。
- 独立 review 在角色范围内未发现 P1/P2。改动前后演练了模糊目标、旧版错误答案、补写下一章及互动题创作四个场景；基线已能合理处理前三项，没有把它们虚报为行为缺陷。

行为演练是基于提示词的文档模拟，不是真实 provider 质量评测。本轮未调用真实模型或启动 Docker；真实教材质量仍按独立评测方案和 Task 10 验收。

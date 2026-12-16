# Task 7：Livingbook 角色实施计划

> **For agentic workers:** Use superpowers:executing-plans；本轮直接执行，保留现有工作区，不提交或推送。

**Goal:** 让 Livingbook 围绕目标、路线和 Note 自主组织教学，按需读取资料，并根据实际观察调整后续内容。

**Architecture:** 身份提示词保留职责、决策边界和读取入口；现有 livingbook Skill 按学习组织/章节创作两个分支引用细节。不增加运行阶段图、工具、DTO 或上下文注入。

**Tech Stack:** XML 身份提示词、Markdown Skill、现有 ContextBuilder 与章节契约。

**Spec:** [既有 Livingbook 设计](../specs/2026-12-01-livingbook-agent-design.md)、[总计划 Task 7](2026-12-01-livingbook-local-files.md)。用户已要求直接开始，本轮不再等待设计确认。

**状态：已完成。** [验收与 Review](../reviews/2026-12-03-livingbook-task7.md)。

## 边界与改动

| 文件 | 改动 |
| --- | --- |
| `chapterflow/prompts/livingbook-identity.md` | 自然澄清、可自主决定的教学细节、按需读取入口、生成完成规则 |
| `chapterflow/skills/livingbook/SKILL.md` | 覆盖目标/路线/Note/反馈与创作的触发条件，指向两个参考文件 |
| 新增 `references/learning.md` | 目标、路线索引、观察与推断、反馈解释、教学质量和材料读取 |
| `references/authoring.md` | 修正可运行的互动题示例，保留既有源文件协议 |
| `tests/contract/test_livingbook_skill_examples.py` | 将 Skill JSON 示例送入真实源文件与整书契约；验证引用文件可读取 |

常规聊天直接提问；ask_user 的暂停/回答协议另行实现。当前数据库事件尚未自动交给 Agent：只处理请求中实际提供或可访问的反馈，不假装读取 SQLite。用户原始作答/反馈仍留数据库，Note 只保存归纳。新增或重写正式章遵循用户请求范围，不自动推进下一章。

## Review Focus

- 模糊需求：只问影响产物的关键缺口，已有明确请求直接开始。
- 旧版本或矛盾观察：保留来源/不确定性，不把单次答错扩展成整章未掌握。
- 局部修改：保留稳定章节/节点身份、索引中其他章节及有用 Note。
- 材料读取：按相关性展开，身份和目录不自动包含 Note/Skill 正文。
- 创作示例：包含必填 explanation、根引用及合法 assessment，可通过当前契约。

## 执行与验收

- [x] 改动前用既有提示词演练上述场景，记录指导缺口；先运行示例契约测试，观察缺少 explanation 的失败。
- [x] 修改身份、Skill 和参考文件；复用现有加载/挂载机制。
- [x] 示例契约、XML 编译、身份隔离、无自动书稿注入与整书完成测试通过。
- [x] 同场景重演并独立 review；Python 离线回归、Ruff、Pyright 通过后更新文档。旧 PostgreSQL 集成项连接停滞，未宣称全量验证通过。

受控测试只证明协议、加载与完成边界。真实模型的教学质量评测仍按独立评测方案及 Task 10 执行。

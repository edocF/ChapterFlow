# ChapterFlow Contracts

这里保存前端与 Python 后端共同遵守的语言无关协议。

当前已经确定的输入协议包括：

- `start-learning-task.schema.json`：创建学习任务
- `user-message.schema.json`：向学习 Agent 发送自然语言消息
- `learning-event.schema.json`

其中 `LearningEvent` 只表示用户已经做过的、可用于后续学习判断的事实。题目输入过程中的临时变化与前端即时判定不会进入这个协议。

`learning_task_id` 来自 HTTP 路径，不在请求体里重复传递：

- `POST /v1/learning-tasks`
- `POST /v1/learning-tasks/{learning_task_id}/messages`
- `POST /v1/learning-tasks/{learning_task_id}/events`

MVP 暂不引入类型生成器。JSON Schema、Pydantic 模型和 TypeScript 类型由契约测试共同约束；协议稳定后再评估自动生成，避免过早增加构建复杂度。

`chapter-package.schema.json` 仍属于后续 Chapter Package 专项设计，本任务不提前确定它。

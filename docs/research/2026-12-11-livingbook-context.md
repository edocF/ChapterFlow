# Livingbook 续章的上下文与学习反馈

## 当前数据流

1. 做题、提示、重试、自信度和章末难度与评论，都会变成带章节 ID、版本和事件 ID 的学习事件。浏览器通过本地队列重试并提交到 `/books/{id}/events`。服务端校验章节版本和交互 ID，以批次与事件 ID 去重，保存到 SQLite 的 `learning_events` 表。 [事件记录](../../ui/src/chapter/LearningRuntime.tsx#L67) · [浏览器队列](../../ui/src/events/book-event-queue.ts#L25) · [SQLite 事件存储](../../chapterflow/livingbook/database.py#L137)
2. 点击「结合反馈生成下一章」时，前端先同步队列，再读取该章反馈视图。续章请求附带 `chapter_id`、`chapter_version`、`through_seq` 和书本修订号。服务端按同一章节版本和序号上限读取事件，并校验续章所依据的仍是当前最后一章和书本修订版。 [续章入口](../../ui/src/reading/use-book-workspace.ts#L160) · [服务端续章校验](../../chapterflow/livingbook/service.py#L176) · [事件快照](../../chapterflow/livingbook/database.py#L200)
3. 服务端按交互聚合题干、选项、答案及判定、提示和重试次数、最近一次自信度。选择、排序和匹配题按已发布章节的评分定义判断，简答题保留作答并标为未评分。反馈视图最多保留 20 项交互、每项最近 3 次提交、最近 5 条章末反馈，最终附件上限 32 KiB，并记录省略范围。 [反馈聚合和附件预算](../../chapterflow/livingbook/feedback.py)
4. 反馈视图渲染为 `<learning_feedback source="program_data">` 内的转义 JSON，随用户消息保存在 `chapterflow_request.context_attachment`。每次父 Agent 推理都把当前请求的附件临时拼到该用户消息。恢复运行复用同一请求和附件。过去的对话、模型消息和工具结果也随已保存历史传入，历史中较早的反馈附件仍存在元数据中，构造模型输入时只展开当前请求的附件。 [保存请求元数据](../../chapterflow/agent/loop.py#L390) · [构造模型输入](../../chapterflow/agent/context.py#L165) · [恢复执行](../../chapterflow/agent/loop.py#L435)

## 第二章实际用量

从第二章已保存的检查点读取。当前请求前有 38 条历史消息，含 1 条用户消息、15 条 AI 消息和 22 条工具结果。历史消息文本为 78,750 字符，工具参数 JSON 另有 25,569 字符，主要来自第一章的研究结果、工具回执和成书脚本。第一章正式章节包可按需读取，已有的脚本、工具参数和回执会随历史进入输入。

第二章父 Agent 有 12 次模型响应带用量记录。供应商报告首次输入为 39,068 token，最后一次为 71,679 token，均包含缓存命中 token。学习反馈附件为 3,768 字符（4,614 个 UTF-8 字节），事件序号上限为 23，包含 4 次提交答案、3 次自信度记录和 1 次章末反馈，共 8 条事件，未触发截断。

## 选择性注入方案

- 为 `append_one` 在模型输入层建立独立视图，保留完整的检查点、聊天记录、书稿和事件。章级输入可包含当前明确的续章要求、书本目标和路线相关段落、前一章的标题和交接摘要，以及与续章有用的反馈。旧章正文与搜索原文可以按需读取。 [模型输入构造](../../chapterflow/agent/context.py#L165) · [续章交付校验](../../chapterflow/livingbook/completion.py)
- 开始续章时固定当时的章节版本、反馈游标和输入选择。保留本轮已执行的工具调用和对应结果，以及待执行工具和询问，恢复时沿用这份输入。反馈优先保留错误或不熟练的具体作答、求助痕迹和用户评论。以模型每次调用的输入用量、续章能否正确针对作答、以及恢复后能否继续原任务来验证。 [回合开始与恢复](../../chapterflow/agent/loop.py#L390) · [工具消息顺序](../../chapterflow/agent/graph.py)

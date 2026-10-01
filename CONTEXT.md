# ChapterFlow 学习上下文

ChapterFlow 通过连续生成章节和吸收用户反馈，帮助一个学习者逐步达成明确的学习目标。

## Language

**学习任务（Learning Task）**:
围绕一个主题和学习目标展开的一次可暂停、可恢复的长期学习过程。
_Avoid_: 课程实例、会话

**学习目标（Learning Goal）**:
学习者希望最终具备的可描述能力，是判断学习任务是否完成的依据。
_Avoid_: Topic、章节目标

**学习者状态（Learner State）**:
系统当前对学习者已有认知、掌握程度和困难点的判断，包含可读总结与结构化能力项。
_Avoid_: 用户画像、答题结果

**能力项（Competency）**:
学习目标中一个可单独判断掌握程度的能力。
_Avoid_: 章节、知识点

**学习证据（Evidence）**:
支持某项学习判断的用户表达或行为事实，并带有来源和判断置信度。
_Avoid_: 日志、模型结论

**路线图（Roadmap）**:
从当前学习者状态通往学习目标的全局能力结构；它可以随新证据产生新版本。
_Avoid_: 目录、固定教学大纲

**路线节点（Roadmap Node）**:
路线图中的一个能力阶段，描述主题、预期能力、前置关系以及当前内容与掌握状态。
_Avoid_: 章节

**章节（Chapter）**:
围绕当前路线节点生成的一次完整学习体验，具有足够的讲解内容和至少一种互动反馈。
_Avoid_: Roadmap Node、页面

**学习事件（Learning Event）**:
用户在章节中已经发生、且可作为后续学习判断输入的行为事实。
_Avoid_: 前端临时状态、即时判题结果、Event Sourcing 事件

**Agent 对话消息（Agent Message）**:
学习者与 Agent 之间用于判断状态、提问或表达内容偏好的自然语言消息。
_Avoid_: diagnostic_answer、表单答案

**规划结果（Planning Result）**:
一次规划结束后对下一步的明确结论：准备生成下一章、学习任务完成，或规划失败。
_Avoid_: Agent 回复、Roadmap

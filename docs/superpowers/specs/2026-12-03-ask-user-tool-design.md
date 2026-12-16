# ask_user：Codex 风格的提问工具

**状态：已实现，2026-12-04。** 补在现有 Harness 和真实书本界面中，不替代 Task 10。

## 先看关键决定

- Agent 调用一个 `ask_user` 工具；界面显示提问卡，用户选择或填写后点击“提交并继续”。
- 一次优先问 1 题，最多 3 题；每题可给 2–3 个选项，界面始终允许自己填写。推荐项可以预选，**只有提交才算回答**。
- 提问会持久暂停当前任务，回答后沿用原目标、书稿、交付要求和预算继续。等待不是生成成功，也不是新增教学阶段。
- 问题和回答保存在现有 SQLite checkpoint，不放进 Markdown，不新增问题数据库或后台调度器。
- 第一版支持主 Agent、单选/自由输入和网页回答；子 Agent 不提问。暂不做多选、文件上传、秘密输入或边提问边继续生成。

## 借鉴 Codex 哪些地方

公开 Codex 工具使用 questions、id/header/question、label/description，并把用户回答按 question id 返回到原工具调用；选项建议 2–3 个、问题最多 3 个，“其他”由客户端提供。[工具定义](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/handlers/request_user_input_spec.rs)、[返回协议](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/request_user_input.rs)

这里借鉴提问交互和调用配对。ChapterFlow 另允许省略 options 只填文字，不引入 Codex 的模式限制；公开实现不等于桌面应用全部内部细节。[调用处理](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/handlers/request_user_input.rs)

## 工具输入与结果

模型只填写问题，不生成 request_id、turn_id 或书本身份：

```json
{
  "questions": [{
    "id": "learning_depth",
    "header": "学习深度",
    "question": "这本书主要希望帮助你做到什么？",
    "options": [
      {"label": "能写出实用程序（推荐）", "description": "围绕例子和练习组织内容。"},
      {"label": "深入理解运行机制", "description": "增加原理、边界条件和调度细节。"}
    ]
  }]
}
```

- `id` 是本组内唯一的 snake_case 标识；header 最多 12 个字符，question 最多 600 字符。
- options 省略或为空表示自由输入；有选项时限定 2–3 个且 label 不重复。label 最多 80 字符，description 最多 240 字符。
- 客户端提供“自己填写”，模型不重复添加 Other。第一版每题提交一个非空字符串，最多 4000 字符；一组问题一起提交。
- 工具结果沿用 Codex 风格，选项使用原 label，自填使用用户原文：

```json
{"answers":{"learning_depth":{"answers":["能写出实用程序（推荐）"]}}}
```

问题定义和回答只需两组输入结构及嵌套字段模型；不增加过程 DTO。服务器验证题目 ID 完整匹配，不从普通聊天猜测答案。

## 怎么暂停和继续

建议用 **LangGraph interrupt/checkpoint**。另一种是让工具一直 await 一个内存 Future，但它会占用运行任务且重启难恢复，不作为本次方案。

1. 主 Agent 产生 ask_user 调用，图进入独立的 `ask_user` 节点，跳过沙箱准备。
2. 节点只校验问题并调用 `interrupt`，问题跟随 checkpoint 保存。客户端使用该 interrupt 的稳定 id 作为 `request_id`。
3. 当前后台执行退出到 `waiting`，释放运行槽和 SessionGuard；通过现有 Turn/SSE 告知界面。等待期间不调用模型，其他书仍可执行。
4. 用户提交后，服务器只恢复这个提问节点，写入对应 `tool_call_id` 的 ToolMessage，再立即停在下一模型调用之前。
5. 服务器确认回答保存后，界面执行既有 resume。这个动作属于用户点击“提交并继续”，**不是刷新时自动恢复**。
6. 后续继续沿用原 required_output、基础版本与 iterations；只有整书验收保存成功，生成才会 completed。

底层恢复可以使用新的进程内 Turn ID；对用户始终是同一份书稿和同一次任务的继续，不因此拆分学习流程。

### 必须处理的运行细节

- LangGraph 恢复会从节点开头重跑，因此提问节点内 **ONLY** 做提问/回答落盘，不执行文件或命令。混合调用 ask_user 和其他工具时，整组先返回工具错误，所有调用都有对应回执，未执行任何副作用。
- 当前 ToolRegistry 会把 Exception 转成字符串，本地安装的 GraphInterrupt 也属于 Exception。提问节点必须直接分派控制工具，让中断传播到图；不能经过这个普通错误转换。普通工具执行签名不改。
- 还有未领取的子任务结果时，先让父 Agent 用已有 wait_subagent 收尾；否则返回工具错误，不进入暂停，避免退出 RunContext 时丢失后台工作。
- AgentLoop 在 `_final_content` 前识别提问中断，以内部等待信号交给 Runtime；不能当成 book 未完成错误，也不能当普通成功结束。
- 等待中的无回答 resume 返回 409；只有提交答案才给 interrupt 注入值。取消/等待不重置预算，等待本身不消耗模型调用。

## 保存回答与防重复

不新建表，使用现有 checkpoint 和 ToolMessage：

- 未回答：从 checkpoint 的 interrupt 读取 request_id、tool_call_id 和 questions；刷新/重启不需要旧 Turn 仍在内存。
- 回答提交：在现有控制锁与会话锁内验证归属，用 `Command(resume={request_id: reply})`，配合 `interrupt_after=["ask_user"]`、同步持久化，只执行到回答回执落盘。
- ToolMessage 内容是上面的 answers；元数据保留 request_id、answered/cancelled 和标准化 JSON 的回答 hash。它用于请求重试，也用于重建已回答的卡片。
- 相同 request_id、相同答案重试返回“已保存”；答案不同返回 409。已取消、题目过期或不属于本书也返回 409，不覆盖旧回答。
- 幂等判断同时检查稳定 checkpoint 和 pending writes 中已有的 resume 输入/回答回执；已有答案只补齐保存，不再次注入不同答案。
- 回答保存不依赖模型；若当前忙或无模型，仍可保存，界面提示稍后继续。只有 can_resume 为真，首次提交成功才衔接 resume。
- 提交后衔接的 resume 携带 `resume_question_id`；服务器在既有控制锁与会话锁内验证当前待继续工作仍属于该问题，防止另一标签页已经推进后，旧页面恢复了后续任务。手动点击恢复仍沿用原入口。
- 回答确认响应丢失时先查询状态，不重复注入答案或重跑生成；若在保存后、继续前崩溃，重启显示“回答已保存，可继续”。

上述 interrupt/resume 与 interrupt_after 能力已核对项目当前安装的 LangGraph。实施时须用真实 SQLite 关闭重开验证保存边界，不能只验证内存 Future。

**必须覆盖中途崩溃：** LangGraph 会先提交节点 writes，再提交后继 checkpoint。成功回执必须确认“ask_user 已完成、下一步为 agent”的稳定 checkpoint，不能只看到 ToolMessage 就认为已完成交接。若重启/重试发现只有 pending writes，先用禁止进入 agent 的恢复调用补齐这一步，不重放文件操作、不重新注入答案、不调用模型。execution 的 pending/can_resume 也须识别这种待收尾状态，不能只看 snapshot.next；明确 resume 时先完成稳定化，再走原恢复入口。

## 接口与界面

| 入口 | 改动 |
| --- | --- |
| `GET /books/{id}/execution` | 增加 pending_question；can_resume 在等待回答时为 false，已保存回答后按原执行条件计算 |
| `POST /books/{id}/questions/{request_id}/answer` | 接收 answers，返回保存状态和 replayed；只保存，不在这个接口里调用模型 |
| `POST /books/{id}/questions/{request_id}/cancel` | 明确结束当前任务，关闭该问题和待执行工作；保留已有书稿，不回滚已保存书 |
| 现有 Turn/SSE | 新增 waiting 状态和 user_input_requested 结构化事件；事件丢失时依靠 execution 恢复 |
| 现有消息接口 | 识别 ask_user 的调用/回执，额外返回 question 类型的历史条目；普通消息保持原形状，工具记录不再一律隐藏 |

右侧 Livingbook 显示提问卡：短标题、完整问题、选项及影响说明、自由填写、“提交并继续”和“结束本次任务”。多题可逐题切换，本地草稿按 book_id/request_id 隔离。

等待时普通输入框不再发送新任务，回答走卡片；可继续读章节或查看 Note。提交失败保留所填内容；等待没有自动超时答案。历史卡片标记已回答/已结束，不伪造额外 HumanMessage。

用户修改目标时，默认 409；明确要求 cancel_active 才结束待回答任务再按 revision 保存。旧问题不能在新目标下继续生效。等待的旧 Turn 仅代表上一次执行停在提问处；问题已处理后，execution 不把该历史 waiting Turn 当成当前待答状态。

取消前先校验 `expected_revision`；过期的目标编辑请求不能先结束当前任务再返回冲突。

## 改哪里

| 文件 | 修改 |
| --- | --- |
| 新增 `chapterflow/agent/tools/ask_user.py` | 问题输入、工具定义和控制工具逻辑；不是 SandboxTool |
| `agent/graph.py`、`agent/loop.py` | 独立提问节点、混合调用拒绝、等待识别、只落回答的恢复入口与取消收尾 |
| `agent/factory.py`、`livingbook/agent.py`、`api/app.py` | 显式启用交互能力；首版仅 HTTP 主 Agent 注册，CLI/子 Agent 不宣称支持 |
| `runtime/runner.py`、`runtime/events.py`、`api/schemas/turns.py` | waiting 与结构化提问通知，不把它当 completed/failed |
| `livingbook/service.py`、`api/book_routes.py` | checkpoint 问题查询、答案幂等保存、取消/目标修改协调和历史卡片投影 |
| `ui/src/services/book-service.ts`、`turn-client.ts` | 问题与回答请求、waiting 识别、确认后继续及刷新恢复 |
| 新增提问卡 + `BookWorkspace`、`use-book-workspace` | 选项/自由输入、草稿、提交、防重复与已回答历史 |
| 共用提示词与 Livingbook Skill | Markdown + XML；强调 ONLY 在缺失决策影响结果时提问，MUST 等实际提交，不把它当固定问卷 |

## 实施验收

先工具输入与独立暂停节点，再答案保存/取消/重启，最后卡片和历史。重点测试：混合工具不写文件、无 Docker 可提问、book 生成中暂停不完成、重启仍见问题、重复回答不重跑、提交后崩溃可继续、取消后旧答案无效、其他书可运行、无模型可保存答案，以及多题/自由输入/刷新不自动提交。故障注入必须包含“resume 输入已存”“回答节点 writes 已存但后继 checkpoint 未存”，验证重试不改答案、恢复仍可到达下一模型调用。

SQLite 关闭重开、两处故障注入、无模型保存、HTTP 与卡片交互已有离线测试；浏览器验收使用真实 SQLite 和受控模型。真实模型行为验收仍随 Task 10 单独进行。

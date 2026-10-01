# Jev 用于 sidecar 工具调用安全审查：适配性判断

调研日期：2026-09-29。范围：TypeSafe AI 的官方文档、官网与评测，以及 OWASP GenAI 项目的官方风险说明。本文的“sidecar”指在 Agent 真正执行工具前，独立检查拟执行的工具名、参数和上下文的服务；这不是 TypeSafe 宣称提供的一种部署产品。

## 结论

**Jev 适合做附加的语义风险分类器和人工复核分流器，不适合单独充当工具调用的授权边界。** 它可以判断“这段外部内容是否疑似诱导 Agent 改变任务”“拟发送的内容是否可能含有敏感信息”“这个动作与用户意图是否相符”等有歧义的问题，再由 sidecar 代码根据结果分流。工具是否存在、参数是否合法、资源是否属于当前用户、目标地址是否允许、调用是否需要用户批准，必须由确定性代码和下游系统权限强制执行。TypeSafe 自己将 Jev 定义为返回概率判断的模型，并在 guardrail 示例中由应用代码设定阈值和执行策略；OWASP 则要求对工具调用做最小权限和完整的下游授权校验。[TypeSafe：Jev 简介](https://docs.typesafe.ai/introduction) · [TypeSafe：LLM guardrails](https://docs.typesafe.ai/cookbooks/llm_guardrails) · [OWASP：Excessive Agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/)

## Jev 实际是什么

Jev 是 TypeSafe 的第一个 **System One 决策模型**，不是聊天、代码生成或会调用工具的 LLM，也不是自带规则执行、授权或拦截功能的策略引擎。请求把 `state` 和一组问题送给模型；问题有 `Noul`（某判断为真的 0–1 值）、`Choice`（从预定义选项中选择，并给各项概率和置信度）、`Score`（按预定义等级评分，并给概率和置信度）三种。它不生成理由或自由文本。Noul 没有单独的 `confidence` 字段；Choice/Score 的 `confidence` 是从分布计算的，不能当作“本次判断必然正确”。[TypeSafe：Jev 与 coding agents](https://docs.typesafe.ai/introduction/coding-agents) · [TypeSafe：System One](https://docs.typesafe.ai/concepts/system-one) · [TypeSafe：Confidence](https://docs.typesafe.ai/confidence)

输入目前仅限文本：字符串、JSON 对象或文本数组；图片、音频、视频和二进制数据需要先在应用侧转成文本或结构化字段。HTTP 接口是带 API key 的 `POST https://api.typesafe.ai/v1/systemone`，另有 Python/JavaScript SDK 和 Playground。当前文档列出 `jev-1.13.0`，`jev-latest` 是会迁移的别名；调阈值时应固定版本并记录响应中的实际模型 ID。文档给出 64k 总 token / 32k `state` 加最长问题的限制。公开协议描述的是 TypeSafe 托管的 API/控制台；未发现公开的本地权重或自托管 sidecar 部署方式，因此本地 sidecar 集成意味着向 TypeSafe API 发送所选文本。企业客户可洽谈零数据保留，但应先核对数据处理条款。[TypeSafe：API](https://docs.typesafe.ai/api) · [TypeSafe：Models](https://docs.typesafe.ai/models) · [TypeSafe：客户协议](https://typesafe.ai/legal/mca) · [TypeSafe：Legal](https://docs.typesafe.ai/legal)

## 对工具安全审查的覆盖与缺口

| 审查项 | Jev 可做什么 | 必须由其他层保证 |
|---|---|---|
| 提示注入、诱导越权、可疑意图 | 将用户/检索/工具输出和拟调用动作作为明确标注来源的 `state`，对每种危害提一个窄问题；按本地阈值拦截或送人工。TypeSafe 给出了输入/输出危害筛查示例。 | 不可信内容仍可影响 Jev。TypeSafe 明说 `jev-1.13` **不会默认把 state 当作敌对内容**，注入或误导性措辞能移动答案；须做对抗样本测试，不能把一次“安全”评分当许可。[TypeSafe：guardrails](https://docs.typesafe.ai/cookbooks/llm_guardrails) · [TypeSafe：Jev 1.13 局限](https://docs.typesafe.ai/model-jaggedness/jev-1.13) |
| 具体工具调用是否获授权 | 可作为“是否看起来符合用户要求”“是否可能泄露隐私”等模糊判断的附加信号。 | 工具 allowlist、参数 schema、路径/URL/账户范围、用户身份和权限、可逆性、预算/速率、重要操作的审批，以及在真正执行处再次校验。OWASP 特别要求下游完整授权，不依赖模型决定许可。[OWASP：Excessive Agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/) |
| 复杂或大体量调用 | 先裁出与一个问题相关的事实，再分别提问；算术、计数、日期和精确比较留给代码。 | 长而无关的状态会降低准确率；多跳推理、数字精度和矛盾条件是厂商列明的弱点。中文/CJK 可输入，但厂商称准确度低于英语，需用 ChapterFlow 的真实中英文调用验证。[TypeSafe：Jev 1.13 局限](https://docs.typesafe.ai/model-jaggedness/jev-1.13) · [TypeSafe：Models](https://docs.typesafe.ai/models) |

TypeSafe 展示了一个“Agent Trace Observability”工作流：读取**已完成**的客服 Agent 运行、每次工具调用及返回，再判断是否需要人工处理；其中也检查不可逆动作是否获许可。这说明 Jev 的问题形式与审计接近，但不是工具执行前 sidecar 的误放行率证明。该官网评测以其他大模型答案的共识作参考标签，并假设工作流代码正确；它不是独立的安全攻防评测。[TypeSafe：Agent Trace Observability](https://evals.typesafe.ai/agent_trace_observability) · [TypeSafe：评测方法](https://evals.typesafe.ai/)

## 建议的接入与验收

先把 sidecar 的硬约束写成代码：标准化工具名和参数，拒绝不在 allowlist 的调用；按当前用户、资源和工具逐项授权；对外部 URL、文件路径、输出去向、敏感字段和高影响写操作做精确检查。仅在这些规则通过后，把**最少必要且脱敏的**用户意图、拟调用参数、触发它的不可信文本片段和来源标签交给 Jev，问少量单一的风险问题；按版本固定的阈值决定放行、复核或拦截。超时、429、API 不可用或模型低确定性时，高影响动作进入复核/拒绝路径。执行点仍重新检查权限，避免审查后参数被替换。这个划分符合 TypeSafe 的“模型评估、应用决定”模式和 OWASP 的完整授权原则。[TypeSafe：guardrails](https://docs.typesafe.ai/cookbooks/llm_guardrails) · [TypeSafe：Confidence](https://docs.typesafe.ai/confidence) · [OWASP：Excessive Agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/)

上线前用 ChapterFlow 的真实工具调用建立带人工标签的集合，尤其覆盖中文、外部网页提示注入、跨用户资源访问、数据外传、正常高风险请求和权限撤销后的重试。分别统计误放行与误拦截，按工具和风险等级调阈值；若达不到高影响工具的误放行目标，则仅用于审计/人工分流，不用于自动放行。TypeSafe 也要求针对自身流量设定阈值并测试边界案例；OWASP 建议对提示注入做对抗测试。[TypeSafe：guardrails](https://docs.typesafe.ai/cookbooks/llm_guardrails) · [TypeSafe：Jev 1.13 局限](https://docs.typesafe.ai/model-jaggedness/jev-1.13) · [OWASP：Prompt Injection](https://genai.owasp.org/llmrisk/llm01-prompt-injection/)

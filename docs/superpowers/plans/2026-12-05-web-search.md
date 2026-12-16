# 文字与图片搜索接入计划

> 实施依据：用户已要求直接拓宽搜索工具并接入文字、图片搜索 API。沿用现有 Tavily/Pexels 调研，API 选择和接口参数为本次实施选择。

目标：一个 `web_search` 入口完成网页、网络图片和图库照片搜索，复用现有工具调用、进度与章节组件。

## 设计

- `web_search(query, kind="web", limit=5, include_content=false)`；kind 为 web/images/photos。网页和网络图片调用 Tavily，图库照片调用 Pexels。include_content 只用于网页，表示附带有界正文。
- 搜索返回规范化 JSON：查询、类型、提供方、结果和截断标记。网页有标题、来源链接、片段；图片有可显示 URL、说明和可获得的来源；图库另含作者、作者链接、Pexels 图片页与署名。
- 新增搜索是带凭据的客户端 API 工具，只访问写死的官方端点，禁止重定向；凭据不进入沙箱、模型参数或工具结果。网页读取继续用原 web_fetch 与沙箱域名规则。
- 无 Key 时不注册搜索工具；部分配置时在工具描述中列出可用类型，不自动偷偷切换提供方。不新增公开 DTO、调度器或搜索历史表。
- 备选是只接 Tavily：配置少，但没有图库作者/尺寸信息；本次保留 Pexels 可选入口。多个独立工具会增加模型选择成本，因此合并入口。

## 文件与步骤

1. `config/schema.py` 增加 WebSearchConfig，复用 httpx；`.env.example`、README 给出两个 Key 的变量。配置密钥采用现有沙箱凭据的隐藏/排除导出方式。
2. `agent/tools/search.py` 封装请求、类型路由、响应校验、字段裁剪、来源和安全错误。单次限 1–10 个结果、超时，限制响应体大小与最终 JSON 大小；保留合法 JSON 和截断信息。
3. `agent/loop.py` 注册已配置的搜索；只读子 Agent 可复用同一受控搜索工具，更新其能力描述。`ExecutionProgress.tsx` 显示“搜索资料”。不因搜索准备沙箱。
4. 身份/Skill 说明正文与片段的区别、来源引用、图片候选与署名；图片直接使用现有 Image 和 SourceList，不新增渲染结构。
5. 先写 HTTP Mock 测试并观察失败，再实现；覆盖三个模式、鉴权、未配置、401/429/超时、畸形结果、超大响应、取消、URL 过滤、输出预算、配置加载、注册与真实图调用。无 Key 不进行真实付费搜索。
6. 跑相关测试、Python 回归、类型检查及界面构建，独立审查凭据边界与错误处理。若 Key 可用再做一次最小实际搜索验收。

## API 来源

- [Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search)
- [Pexels API](https://www.pexels.com/api/documentation/)

原始网络图片结果不提供统一授权结论，工具不编造来源、署名或许可。Pexels 使用现有字段展示署名，并通过 SourceList 链接图片来源。不同提供方的图片内容范围不同，由 kind 明确选择。

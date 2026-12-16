# 文字与图片搜索接入结果

已实现一个 `web_search(query, kind, limit, include_content)`：

- `web`：Tavily 网页搜索，返回来源、标题、片段；可附带有界正文。
- `images`：Tavily 网络配图，优先保留网页内图片的真实来源关系，合并重复 URL。
- `photos`：Pexels 图库，返回显示图片 URL、原图片页、作者、作者页和署名。

主 Agent 和只读子 Agent 可用同一搜索工具；没有搜索 Key 时不注册，部分配置时只声明已配置的类型。搜索使用固定客户端 API 端点，不更改沙箱网络策略，也不在宿主抓取结果 URL。现有 `web_fetch` 保留。

配置位置：项目 `.env` 已留好两行：

```dotenv
CHAPTERFLOW_TOOLS__WEB__SEARCH__TAVILY_API_KEY=
CHAPTERFLOW_TOOLS__WEB__SEARCH__PEXELS_API_KEY=
```

只填 Tavily 即可启用网页和网络图片；Pexels 是可选图库。填写后重启服务。Key 不进入模型工具参数、沙箱或导出配置。图片仍使用现有 Image/SourceList；创作参考补充来源、署名和资料使用说明。执行界面新增“搜索资料”“读取网页”名称。

## 验证

- 新增 26 个搜索相关测试，覆盖 Mock HTTP、三个模式、鉴权、额度/限流、超时取消、错误脱敏、超大/畸形响应、JSON 输出预算、图片来源与署名、部分配置、父子 Agent 和真实执行图进度。
- 客户端核心回归：`pytest tests -q --ignore=tests/integration/persistence`，274 通过、3 跳过。
- 默认全量首次运行另有 16 个旧 PostgreSQL 用例因连接超时未通过；未更改这组可选数据库配置。核心验证采用 README 已有的排除方式。
- Pyright、相关 Ruff、界面 8 项工作区测试和构建通过。
- 独立审查未发现 Important 问题，并使用合成 Key 验证实际 LangChain 回调和序列化工具数据不包含搜索凭据。
- 当前两家搜索 Key 均为空，未进行真实 API 请求或付费模型调用，真实提供方验收待配置 Key 后完成。

## 实现位置

`chapterflow/agent/tools/search.py` 封装请求和结果处理；`config/schema.py` 增加搜索配置；`agent/loop.py` 和 `subagent.py` 注册及共享；`.env.example`、README、提示词和创作参考说明使用方式。

官方 API 依据：[Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search)、[Pexels](https://www.pexels.com/api/documentation/)。

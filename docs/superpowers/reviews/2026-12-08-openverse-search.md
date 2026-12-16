# 图库服务替换为 Openverse

Pexels 已明确暂停新 API Key 发放，上次接入选择漏看了这个限制。[官方说明](https://help.pexels.com/hc/en-us/articles/900004904026-How-do-I-get-an-API-key)

图库 `kind=photos` 已替换为 Openverse，支持匿名调用，不需要图库 Key；Tavily 的网页和网络图片搜索保持原有方式。Openverse 官方 API 支持匿名与注册用户，返回作者、原始来源和许可字段。[API](https://api.openverse.org/v1/)

选择比较：Pixabay 要求 API 请求缓存，并要求长期使用图片时下载到自己的存储；Unsplash 提供应用注册，但采用照片时有下载跟踪要求。Openverse 能直接复用目前的来源/署名和远程配图机制，不新增下载工具或业务状态。[Pixabay](https://pixabay.com/api/docs/)、[Unsplash](https://unsplash.com/documentation)

## 实现

- 配置删除 Pexels Key，增加默认开启的 `openverse_enabled`。关闭它且未配置 Tavily 时，不注册搜索工具。
- 只调用固定 Openverse 搜索端点；不携带 Tavily 凭据，不跟随重定向。搜索词限 200 字符，选择 photograph 类别及 cc0/pdm/by 元数据。
- 结果保留图片 URL、原始来源页、标题、作者/作者页、许可类型/版本/链接；缺少来源或许可的候选过滤掉。创作参考要求保留署名、来源和许可链接，不能编造权利信息。
- README、`.env.example` 和项目 `.env` 已更新。`.env` 只移除空的旧 Pexels 行，保留其他已有值。
- 现有 Image 和 SourceList 直接使用结果；界面没有新增组件。

## 验证

- 30 项搜索相关测试通过；客户端核心 278 通过、3 跳过（按既有说明排除可选 PostgreSQL 用例）。Pyright 无错误，相关 Ruff 通过。
- 独立审查未发现 Important 问题；Mock 验证匿名 Openverse 请求没有 Authorization，也不转发 Tavily Key。
- 真实工具调用 `web_search(query="forest", kind="photos", limit=1)` 成功：返回《Path in the forest》、原图 URL、Flickr 来源、作者 Lauri P. Photography 与 Public Domain Mark 1.0 链接。
- 验证期间也遇到一次连接错误和一次 5xx，后续调用成功；工具明确返回错误，不自动重试或改用另一家服务。未调用付费模型。

重启服务后即可使用免 Key 图库搜索。可在 `.env` 中通过 `CHAPTERFLOW_TOOLS__WEB__SEARCH__OPENVERSE_ENABLED=false` 关闭；旧 `PEXELS_API_KEY` 配置不再使用。

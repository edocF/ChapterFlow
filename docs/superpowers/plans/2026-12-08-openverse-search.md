# 图库搜索改用 Openverse

用户要求替换停止发新 Key 的 Pexels。Openverse 官方 API 支持匿名搜索，已用公开关键词 forest、单条结果完成一次 HTTP 200 实测，返回照片、作者和许可元数据。选择它复用现有远程配图方式；Pixabay 要求长期使用图片先落地存储，Unsplash 采用图片时需接入下载跟踪，本次不增加这些额外流程。

- 保留 `web_search` 参数，`photos` 改为匿名 Openverse `GET /v1/images/`，文字与网络图片仍用 Tavily。
- 删除当前代码中的 Pexels 配置，增加默认开启的 `openverse_enabled` 开关。不需要图库 Key；同时关闭 Openverse 且未配 Tavily 时不注册搜索工具。
- 固定官方端点，不转发 Tavily 密钥；查询超过 Openverse 200 字符限制时明确返回错误。
- 请求照片类别、默认筛选 cc0/pdm/by，保留原始来源页、作者、许可类型/版本/URL，署名保留标题；使用 Image 和 SourceList 展示来源及许可，不新增业务工具或章节 DTO。
- 更新当前 README、`.env.example`、实际 `.env` 的空旧配置和 Agent 创作说明；历史调研/验收文档保留，并注明替代记录。
- 用 Mock HTTP 验证匿名调用、许可字段、畸形数据、禁用配置、错误脱敏和 Tavily 回归；再用实际工具做一次小搜索、跑客户端核心测试及类型检查。既有只读子 Agent 共享工具不变。

依据：[Pexels 停发说明](https://help.pexels.com/hc/en-us/articles/900004904026-How-do-I-get-an-API-key)、[Openverse API](https://api.openverse.org/v1/)、[Pixabay](https://pixabay.com/api/docs/)、[Unsplash](https://unsplash.com/documentation)。

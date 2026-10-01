# ChapterFlow Contracts

这里保存前端与 Python 后端共同遵守的语言无关协议。

计划中的正式协议包括：

- `chapter-package.schema.json`
- `learning-event.schema.json`
- 后端 HTTP 接口的 OpenAPI 文档

当前前端纵切仍使用 `frontend/src/chapter/package-schema.ts` 验证样例数据。Python 后端开始实现前，应先把稳定字段迁移为这里的 JSON Schema，并由它生成 TypeScript 与 Python 类型，避免手工维护两套协议。

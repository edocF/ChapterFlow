# ChapterFlow

ChapterFlow 是逐章生成、自适应调整的交互式学习产品。

## 仓库结构

- `frontend/`：React、json-render 组件目录和浏览器交互；
- `backend/`：未来的 Python Agent、工具、学习状态和持久化；
- `contracts/`：前后端共享的 JSON Schema 与 OpenAPI；
- `docs/`：产品、研究、设计和实施文档；
- `prompts/`：Agent 提示词。

当前实现范围只有前端。进入前端目录后运行：

```text
npm run dev
npm run test:run
npm run build
```

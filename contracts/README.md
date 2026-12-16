# ChapterFlow Contracts

这些文件描述客户端各部分共同使用的数据格式。

## 章节契约

`chapter-package.schema.json` 从现有 UI 的 Zod/Catalog 自动导出，包内副本是 `chapterflow/livingbook/chapter-package.schema.json`。禁止手改生成文件。

```powershell
npm --prefix ui run contract:export
npm --prefix ui run contract:check
.\.conda\python.exe -m pytest tests/contract/test_chapter_package.py -q
```

导出器不调用模型；`--check` 不写文件，两份输出必须与来源一致。fixtures/chapters 同时供 Python 和 UI 测试。

第一版渲染元素明确支持 `type/props/children`，render_spec 支持 `root/elements`。未接入的 visible/repeat/slots 等结构字段拒绝，而不是让 Python 发布后再由 UI 失败或抛异常。后续接入这些能力时需同时扩展共享 schema、两端语义检查与 fixtures。

结构检查包括根节点、引用、循环、孤立元素和实际输入控件的互动 ID 唯一。SynthesisTask 是容器，不与内部 ShortAnswer 争用互动身份；Hint 引用已有互动。配对题沿用当前组件的多对一语义，答案覆盖左侧且目标必须存在。选择与排序检查项目引用。短答不自动生成分数。

Python 显式注册 URI 校验，使用已有 Pydantic URL 解析器；共用样例包含错误 URL 与 Unicode URL，不能依赖可选的 jsonschema format 附件是否碰巧安装。契约只保证结构与互动可用，不证明教学事实正确。

## 分文件创作契约

`chapter-source.schema.json` 与包内同名资源由同一导出器生成，包含 book 索引、章节元信息、单个渲染组件与 assessment 的源文件规则。组件 props 直接复用 Catalog 定义；文件级允许暂时缺少跨文件引用，整书完成检查再调用正式 ChapterPackage 契约。`contract:check` 同时检查两类契约的共享文件与包内文件，不手工维护另一份组件规则。

## 原有输入契约

`start-learning-task.schema.json`、`user-message.schema.json`、`learning-event.schema.json` 保留用于旧产品数据维护。它们描述旧 learning_task_id 路径，新 Livingbook 入口后续统一使用 book_id；本轮不新增另一组 DTO 或输入业务模型。

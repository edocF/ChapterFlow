# Agent harness 如何把图片交给模型

核对日期：2026-12-14。依据公开源码和官方文档，源码链接指向当日检查的默认分支。

| Harness | 工具入口 | 模型怎样收到图片 |
|---|---|---|
| Codex | `view_image(path)` 读取执行环境里的图片文件 | 读取、检查图像后，用 data URL 封装为 `function_call_output` 中的 `InputImage`，保留原工具调用 ID。图像详情可受模型和会话设置影响。日志记录省略图像 data URL 的提示，而工具结果仍有图片。 [读取与检查](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/handlers/view_image.rs#L162-L205) · [输出类型与日志](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/handlers/view_image.rs#L222-L250) |
| Claude Code | 通用 `Read` 也支持 PNG、JPEG、GIF 和 WebP | 同一个工具按文件类型返回内容。图片作为可供 Claude 查看的一类视觉内容，大图会先缩放与重编码。官方工具文档描述了输入体验。 [Read 行为](https://code.claude.com/docs/en/tools-reference#read-tool-behavior) |
| Gemini CLI | 通用 `read_file` | 文件读取工具调用文件处理器，后者将图片编码成包含 MIME 类型和 Base64 数据的 `inlineData`。运行时再按当前模型支持的格式，把二进制内容保存在函数结果内或放在同条消息的相邻内容块。 [工具调用](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/tools/read-file.ts) · [文件处理](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/utils/fileUtils.ts) · [回传适配](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/utils/generateContentResponseUtilities.ts) |
| OpenClaw | `view_image`；浏览器截图也可进入同一类视觉流程 | 主模型支持视觉时，工具可把载入并检查的图像块直接交给它。主模型为纯文本时，工具调用配置的视觉模型分析，再返回文字。浏览器截图也能按配置返回图像块或分析文本。 [路由配置](https://docs.openclaw.ai/gateway/config-agents/models) · [图片工具源码](https://github.com/openclaw/openclaw/blob/main/src/agents/tools/image-tool.ts#L464-L513) · [截图路径](https://docs.openclaw.ai/tools/browser/configuration#screenshot-vision-text-only-model-support) |

MCP 也有独立的图片结果类型。`tools/call` 的 `content` 可包含 `type: "image"`、Base64 `data`、`mimeType` 和可选 `annotations`。MCP 定义的是工具与宿主间的格式，宿主仍负责把图片适配到目标模型的消息协议。 [MCP 工具规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#image-content)

## 对 ChapterFlow 的启发

- `web_search` 先返回候选图片的 URL、标题和许可。现有 `description` 来自标题，模型当前收到文本工具结果。新工具可接受已搜到的候选项，让 Agent 按需查看少量图片，再决定是否采用以及怎样写 `alt`，并继续保留出处、许可和署名。 [搜图结果](../../chapterflow/agent/tools/search.py#L184) · [模型调用](../../chapterflow/providers/openai_compat_provider.py#L90)
- 适配原生视觉有两种可行入口。当前默认的 `deepseek-flash` 支持图像输入，官方 Chat Completions 文档允许图像块放在 `tool` 消息里，Responses 也可将 `input_image` 放进函数结果。可以先验证现有 LangChain 消息到 DeepSeek 请求的序列化，再决定沿用 Chat Completions 还是改走 Responses。若选用纯文本主模型，可让视觉模型先分析候选，再回传简短结论。JPEG、PNG、GIF 和 WebP 属于官方列出的支持格式，SVG 可以为视觉请求准备栅格预览。 [DeepSeek Vision](https://api-docs.deepseek.com/guides/vision/) · [Responses 图片输入](https://api-docs.deepseek.com/guides/responses_api/#image-input) · [默认模型](../../chapterflow/config/schema.py#L41)
- 续章可默认只保留所选图片引用、许可和简要观察，需要复查细节时再载入图片。OpenClaw 的文档也指出，图片反复出现在后续模型请求中可能产生额外输入成本，视觉描述会丢失可复查的像素细节。 [OpenClaw 图片上下文与重放](https://docs.openclaw.ai/nodes/media-understanding#vision-models-and-image-replay-cost)

本地核对发现，工具注册表当前把返回值转成字符串，图执行层随后组装 `ToolMessage`。已安装的 LangChain 能序列化手工构造的多模态 `ToolMessage` 并保留 `tool_call_id`。直接调用官方 DeepSeek Chat Completions 的实测中，合成的双色 PNG 分别放进用户消息和带工具调用对应关系的工具消息，两次都收到 HTTP 200 和正确的颜色顺序。实测使用 `deepseek-flash`、关闭思考，工具消息用例声明了工具。该实验验证的是协议，生产工具链仍需接入。 [工具注册表](../../chapterflow/agent/tools/registry.py#L35) · [图执行结果](../../chapterflow/agent/graph.py#L166)

如果首期只服务章节配图，可先做独立 `inspect_image`，按需送少量候选给视觉模型并返回简短观察，让现有章节 Agent 结合原图来源与许可选图。若之后要支持网页截图、图表和反复视觉检查，再让通用工具返回有类型的图像块，由模型适配层传递原生图像，checkpoint 记录可重载引用。

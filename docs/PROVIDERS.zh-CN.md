# Provider 与模型能力指南

AI Core 注册了 26 个模型 Provider。注册仅表示有通用适配配置，不代表账号已登录、模型可用或调用免费。正式请求通过固定 Provider ID 路由，不接受请求任意指定的上游 URL。

## 新增 Provider 路线

| Provider ID | 模型目录与推理端点 | 认证与发现 |
|---|---|---|
| `opencode-zen` | `https://opencode.ai/inference/v1/models`；OpenAI 兼容聊天基址 `https://opencode.ai/inference/openai/v1` | 可免密读取目录；推理需要 `OPENCODE_API_KEY` |
| `opencode-go` | `https://opencode.ai/inference/go/v1/models`；聊天基址 `https://opencode.ai/inference/go/openai/v1` | `OPENCODE_API_KEY`；每个调用传稳定 `session_id`，网关映射到 `x-opencode-session` |
| `command-code` | [官方 Provider API](https://commandcode.ai/docs/provider#session-id) | `CMD_API_KEY`；仅 Chat Completions，须显式启用；同一会话复用 `session_id`。 |
| `ollama-cloud` | `https://ollama.com/api/tags` 与 `/api/chat` | `OLLAMA_API_KEY`；云模型可能计费。它与本机 `ollama-local` 分开统计和选择 |
| `deepseek` | `https://api.deepseek.com/models` 与 `/chat/completions` | `DEEPSEEK_API_KEY`；目录返回模型支持的思考级别 |
| `volcengine-ark` | `https://ark.cn-beijing.volces.com/api/v3/models` 与 OpenAI 兼容 `/chat/completions` | `ARK_API_KEY`；使用账号所在区域及目录公开的模型能力 |
| `tencent-tokenhub` | `https://tokenhub.tencentmaas.com/v1/models` 与 `/chat/completions`；国际区使用 `https://tokenhub-intl.tencentmaas.com/v1` | `TENCENT_TOKENHUB_API_KEY`；混元与合作模型使用 TokenHub，按账号区域选择 |
| `github-copilot-cli` | 调用本机安装的官方 `copilot` CLI，没有 Copilot HTTP 或模型列表 API | 官方 CLI 登录/keychain，或显式设置 `COPILOT_GITHUB_TOKEN`；模型 ID 从官方 CLI 模型选择器手动填写 |
| `agy` | 调用官方 Google Antigravity `agy` CLI，仅接受 Gemini 模型 slug；与 Gemini API Provider 分开 | 隔离临时 HOME，仅支持 CLI 原生 OS keyring 登录；明确请求时调用 `agy models` |

GitHub Copilot 与已退役的 GitHub Models 是两项不同服务。AI Core 不模拟 Copilot 内部接口。CLI 使用独立临时 `COPILOT_HOME` 和空工作目录，将对话正文通过 stdin 输入；available-tools 仅保留 `ask_user` 并同时禁用它，再显式拒绝 read/write/shell/URL/memory；另禁用内置 MCP、项目自定义指令和客户端遥测，不提供流式能力。AI Core 只将专用 `COPILOT_GITHUB_TOKEN` 传给子进程，不转发 `GH_TOKEN`、`GITHUB_TOKEN` 或其他模型密钥；未设置该变量时 CLI 可使用用户的官方 Copilot 登录/keychain。CLI 支持的 effort 仍取决于手动选定的模型。

`agy` 通过官方 Antigravity CLI 的 headless 模式调用 Gemini，不是 Gemini API。它使用临时 HOME 和空工作目录，且只传递操作系统 keyring 所需的会话变量；AI Core 不读取或传递 `GEMINI_API_KEY`、其他 API Key、HOME 中的登录文件或用户配置。该隔离方式需要官方 CLI 的 OS keyring 登录可用；只依赖 HOME 凭据文件或环境 Key 的登录不受支持。它不进入免费/默认路由，推理需要显式提高 AI Core 日限额。`ai-core models --provider agy` 才会运行 `agy models`；仅识别官方文本中的 Gemini slug，缓存模型目录，格式无法识别或 CLI 不可用时退回手动填入精确 ID。多模型 Orchestrator 和 Claude 等合作方条目不纳入 `agy` Gemini Provider。对话只支持文本、单次非流式输出；文件、命令、网页和 MCP 工具均被拒绝。

## 模型发现与缓存

调用 `GET /v1/models?provider=<id>` 时才读取该 Provider 的目录。`agy` 只在明确请求目录时运行隔离的官方 CLI，并保守解析 Gemini slug。结果按租户、Provider、区域和凭据指纹缓存；同时刷新的请求合并为一次上游读取。上游失败时短暂退避，并返回最近一次成功的云端目录；本地空列表只短暂缓存，且不会用陈旧结果掩盖本地运行时不可用。需要强制刷新时传 `refresh=1`。用户可手动填写精确模型 ID，目录条目不代表账号拥有调用权限。

调用 `GET /v1/providers/<id>/capabilities?model=<id>` 可读取单个模型能力。Ollama 本机目录 `/api/tags` 不包含 thinking 级别；选定模型后，能力请求才调用一次 `/api/show` 并缓存其 `thinking.values`。普通 `reasoning_effort=auto` 对话不会重复查询详情。

## 思考强度

现有请求保持兼容；`reasoning_effort` 默认 `auto`，表示不发送强度覆盖。AI Core 仅在目录或明确的官方模型规则给出能力时发送强度；不支持的值会被拒绝。

- DeepSeek 当前模型目录提供 `low/high/max`；适配器为该厂商补充官方支持的 `none` 关闭开关，并把 `minimal → low`、`medium/xhigh → high`。
- Ollama Local 使用 `/api/show` 公布的每模型 `thinking.values`，并通过原生 `think` 字段发送精确值；仅当该模型公开 `false` 时才支持 `none`。
- Ark、OpenCode 及其他 OpenAI 兼容服务使用模型目录公布的强度，不跨厂商猜测 `none` 或其他档位。
- Copilot CLI 的 `--effort` 是官方 CLI 参数，但实际档位受手动选择模型限制；能力端点会明确标记这点。
- `agy` 仅在缓存目录或官方 Gemini 型号文档确认了模型档位时才发送 `--effort`；能力未确认或强度不匹配时，会在预留预算前拒绝。

## 额度与客户端

`AI_CORE_LLM_DAILY_LIMIT=0` 默认关闭需要计入云端日限额的推理；明确调高后，普通云端 Provider 共用同一个预算。固定 `openrouter/free` 使用单独的 `AI_CORE_FREE_CLOUD_DAILY_LIMIT`。本机 Ollama/LM Studio 仅在确认不是 Ollama 云端代理时视为本地免费。计数为本地派发数，不是厂商账单。

`/v1/chat/completions` 可选接收 `reasoning_effort`、`session_id` 和 `region`。Python、TypeScript、Swift、Kotlin 客户端均提供相应可选参数，并新增 Provider 能力查询方法；已有调用方式及 v1 响应保持兼容。

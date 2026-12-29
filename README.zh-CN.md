# AI Core

[![Version](https://img.shields.io/github/v/release/blackkcold/ai-core?label=version)](https://github.com/blackkcold/ai-core/releases/latest)
[![CI](https://github.com/blackkcold/ai-core/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/blackkcold/ai-core/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
[![MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-green)](LICENSE)

[English](README.md) · **简体中文**

基于 MITNC-1.0 许可的轻量级、跨应用 AI 统一能力内核：提供可嵌入 Python SDK、本地 MCP Server、CLI 和 REST 模型网关，可用于多模型对话、网络搜索和生图能力接入。

## 按你的使用场景接入

- **为现有软件接入 AI，不额外运行服务**：在 Python 进程中嵌入 `aicore.Core`，参见[集成指南](docs/INTEGRATION.md#embed-the-python-runtime-no-http-server)。
- **给已有 Agent 增加搜索工具或模型发现能力**：连接[本地 MCP stdio](docs/INTEGRATION.md#local-mcp-for-agents)（[Codex / OpenCode v2 接入配置](docs/INTEGRATION.md#host-specific-local-mcp-configuration)），也可一次性使用 CLI。Provider 清单可离线读取；实际网络搜索需联网并受来源额度限制。
- **需要本地推理与成本约束**：本地 Ollama / LM Studio 配合[项目虚拟额度](docs/BUDGETS.md)、[参考价格](docs/PRICING.md)和[能力配方](docs/BUNDLES.md)。已列出的模型 ID 或免费档标签并不代表账户一定可用、免费或能够调用。

这是能力库和运行时，不是代运营模型平台或强制管理后台。不会代你安装模型、打开付费推理或执行模型提议的工具。

## 核心能力

- 26 个模型 Provider 配置、按需官方模型发现与免费模型发现
- 统一对话、工具调用、流式输出、按模型映射思考强度及多协议适配
- 19 个搜索来源：免密钥公共数据源、可选 API、自建搜索
- REST、MCP、安全网页读取、身份认证、缓存与用量管理
- Python、TypeScript、Swift、Kotlin 客户端
- Ollama / LM Studio 本地免费模型优先；可选 OpenRouter 免费模型路由
- 可内嵌 Python `Core`，无需独立 HTTP 服务即可对话、发现模型、搜索和接收流式事件
- 可选 Command Code Chat Completions，会话级 Session ID；可选 Ed25519 签名模型目录在线更新
- 可选 `agy` 接入官方 Antigravity CLI Gemini 模型，与 `GEMINI_API_KEY` API Provider 分开

## 安装

使用 Python 3.11 及以上版本，从 [blackkcold/ai-core 的 GitHub Releases](https://github.com/blackkcold/ai-core/releases/latest) 下载 wheel，[核对校验和后安装](docs/DISTRIBUTIONS.md#offline-checks)。

**请核对包名**。发行包名为 `blackkcold-ai-core`，Python 导入名为 `aicore`，命令行为 `ai-core`，MCP 标准输入输出入口为 `ai-core-mcp`。当前工作流不向 PyPI 发布。请勿运行 `pip install ai-core`，PyPI 上的同名包属于其他项目。安装[可选的签名目录依赖](docs/DISTRIBUTIONS.md#signed-catalog-extra)时也请使用已验证的本地 wheel。

开发者可按以下步骤从源码安装。

```bash
git clone https://github.com/blackkcold/ai-core.git
cd ai-core
python -m pip install -e .
ai-core serve
```

默认地址：`http://127.0.0.1:8765`。**启动服务及默认公共搜索不需要厂商 API Key**。

## 无 API Key 的免费模型

先安装 [Ollama](https://ollama.com/download)，再执行：

```bash
ai-core setup-free                   # 下载 qwen3:0.6b（约 523 MB）
ai-core chat --prompt "你好"         # 自动发现并调用已安装的本地模型
ai-core free-models                  # 查看本地就绪状态与免费额度模型
```

也可以使用已启动并加载模型的 LM Studio。**未安装本地推理服务和模型时，无法保证无 Key 的在线大模型调用**。OpenRouter 等云端免费模型仍需要账户 Key；付费云模型默认关闭。

运行 `ai-core free-models --offline` 查看[使用条件和官方来源](docs/ACCESS.md)。
`ai-core free-models --provider openrouter --doctor` 离线检查凭据是否设置及资料时效。
这两条命令都不会发出推理请求，也不能确认账户资格或剩余额度。

## 能力配置预览

通过[宿主适配示例](docs/PRIVATE-SDK.md)让 OpenAI Python 和 Ollama Python 共用本地聊天额度与防重放记录。

[用一个文件组合聊天、搜索和图片能力](docs/BUNDLES.md)。运行 `ai-core capsule bundle-example --model llama3.2:latest` 生成示例。可离线检查，权限和额度由宿主分别绑定。

用 [chat.private 配方](docs/CAPSULE.md) 在 Python 或 CLI 离线检查能力，再显式绑定已有的本地 Ollama 项目额度。执行回执不含提示词或回复。

[独立搜索英文维基百科](docs/SEARCH-CAPSULE.md)，无需聊天模型。可离线检查配方，明确授权后才发送公开查询，返回去重来源与证据 ID。

## 离线报价与影子核算

通过 [项目虚拟额度](docs/BUDGETS.md) 可为本地 Ollama 的独立非流式调用设置硬上限。使用 `ai-core budget --help` 管理。普通聊天入口保持原有行为。

运行 `ai-core pricing catalog` 离线查看[候选价格](docs/PRICING.md#candidate-review)、来源和核查日期。直连与路由价分列。每日报告供复核，不自动改价或启用模型。

运行 `ai-core pricing list` 查看复核过的价格。[接入指南](docs/PRICING.md) 包含报价、按项目记录影子用量及可选的 OpenRouter 批量刷新。报价不联网，不扣款。默认不写入影子账本。

操作者可设置 `AI_CORE_CAPTURE_OPENROUTER_USAGE=1`，从[已有 OpenRouter 聊天响应](docs/PRICING.md#openrouter-observation)记录用量。平台 credits 和上游报告值分开保存，原有额度不变。

## 图片生成

[让文本模型提出生图建议](docs/IMAGE-CAPSULE.md)，宿主复核并明确授权后才可提交。图片请求独立计次，按项目和请求 ID 防止重复派发。

运行 `ai-core image capabilities` 离线查看支持范围。生图默认关闭，仅限 Python 和命令行。
[接入指南](docs/IMAGES.md) 说明独立额度、单次付费授权和工具提议审核。聊天不会自动执行工具。

## 本地模型配置

在新目录的 UTF-8 终端运行 `ai-core profile example > profile.json`。
Windows PowerShell 5.1 请使用 `ai-core profile example | Set-Content -Encoding utf8 profile.json`。
然后用
`ai-core profile validate profile.json` 离线校验。示例默认关闭。
[指定本地模型、检查额度并进行单次调用](docs/PROFILES.md)。

## 搜索

可用 Python `Core.search`、`Core.search_events` 或 HTTP 客户端接入[搜索内核](docs/SEARCH_CORE.md)。运行 `python -m examples.embedded_search` 可离线体验。

```bash
ai-core search "Python"
ai-core search "论文检索" --provider openalex
ai-core search "科技新闻" --provider hackernews
```

默认通用搜索使用 You.com 官方无密钥 MCP 免费档（服务商公布每日 100 次），研究、新闻和资料来源使用专门数据源。额度及可用性由服务商控制。REST/MCP 可使用 `category=research|news|developer|books` 指定检索类别。

## Docker

```bash
cp .env.example .env
export AI_CORE_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
docker compose up -d --build
# 可选本地推理：自动拉取约 523 MB 免费模型
docker compose --profile local-llm up -d --build
```

密钥、付费权限及预算需显式配置；容器内无法自动访问宿主机的本地模型服务。

## 文档

[Provider 指南](docs/PROVIDERS.zh-CN.md) · [Antigravity Gemini](docs/AGY_GEMINI.md) · [集成部署](docs/INTEGRATION.md) · [兼容性](docs/COMPATIBILITY.md) · [维护指南](docs/MAINTENANCE.md) · [安全说明](docs/SECURITY.md)

## 许可证

本仓库原创项目内容采用 [MITNC-1.0](LICENSE)（`LicenseRef-MITNC-1.0`），属于源码可用（source-available），并非 OSI 认可的开源许可。历史版本保留其原有许可；第三方组件和独立授权材料继续适用其原许可。

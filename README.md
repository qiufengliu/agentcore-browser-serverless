# agent-browser-serverless

AI 浏览器智能体的 **Serverless 全托管**参考实现：以 [browser-use](https://github.com/browser-use/browser-use) 作为「智能体大脑」，托管在 [Bedrock AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/) 上；浏览器使用 AWS 托管的 AgentCore Browser（会话隔离 + Live View）；前端、API、任务存储全部使用 AWS 托管服务，通过 **CDK 一键部署**。

> 本仓库不含任何账号信息或密钥。所有资源标识（账号、ARN、域名）均在你自己的账号部署时生成。

## 架构（方案 2 · Serverless）

```
用户浏览器
   ├─ 静态页面 ─► CloudFront + S3 (demo-ui)
   ├─ REST     ─► API Gateway (HTTP API)
   │                 └─► API Lambda ──► DynamoDB（任务状态 / session 注册表）
   │                        └─(异步)─► Worker Lambda
   │                                     └─► InvokeAgentRuntime
   │                                           ▼
   │              AgentCore Runtime 容器（browser-use 大脑）
   │                 ├─► AgentCore Browser（托管浏览器, CDP over SigV4 WSS）
   │                 │      └─ 会话启动时把 session_id 写回 DynamoDB
   │                 └─► Amazon Bedrock LLM
   │
   └─ Live View ─► DCV WSS 直连 AgentCore Browser
                   （预签名 URL 由 API Lambda 按 DynamoDB 里的 session_id 现签，约 5 分钟有效）
```

关键设计：

- **异步任务模型**：浏览器任务动辄数分钟，`POST /tasks` 立即返回 `task_id`，前端轮询 `GET /tasks/{id}`；Worker Lambda（15 分钟超时）同步等待 Runtime 返回并回写结果
- **Live View 跨组件打通**：浏览器会话在 Runtime 容器内启动，外部本拿不到 `session_id` —— Runtime 在 `on_session` 回调里把 session 信息写入 DynamoDB，API Lambda 据此签发新鲜的 DCV 预签名 URL
- **容器内无 Chrome**：大脑容器只装 Python 依赖，浏览器完全托管，镜像小、无沙箱问题

## 目录结构

```
├── infra/                      # CDK 应用（Python）
│   ├── app.py
│   └── stacks/serverless_stack.py
├── lambdas/
│   ├── api/handler.py          # 任务 CRUD + Live View 签名
│   └── worker/handler.py       # InvokeAgentRuntime + 结果回写
├── agentcore_runtime.py        # Runtime 容器入口（/invocations + /ping）
├── Dockerfile                  # Runtime 镜像（ARM64，由 CDK 构建推送）
├── src/agent_browser/          # browser-use 装配（LLM + 可插拔浏览器后端）
│   ├── runner.py / config.py / cli.py / api.py
│   └── backends/{local,browserless,agentcore}.py
├── demo-ui/                    # 前端（原生 HTML/JS + DCV Web SDK，SDK 需自行下载，见「部署 · 前置条件」）
└── examples/                   # AgentCore Browser 直连示例
```

## 部署

### 前置条件

- AWS 凭证已配置（`aws configure` / SSO），目标区域建议 `us-west-2`
- Bedrock 已开通所用模型访问（默认 `us.anthropic.claude-sonnet-5`，可在 `infra/cdk.json` 改 `bedrockModelId`）
- Node.js ≥ 20（CDK CLI）、Python ≥ 3.11、**Docker 运行中**（构建 Runtime 镜像 + Lambda 依赖打包）
- 账号首次使用 CDK 需 bootstrap：`cdk bootstrap aws://<account-id>/<region>`
- **下载 Amazon DCV Web Client SDK**（Live View 实时画面依赖，因 EULA 限制本仓库不包含）：
  1. 从 [Amazon DCV 官方下载站](https://d1uj6qtbmh3dt5.cloudfront.net/) 下载 Web Client SDK 压缩包（文档见 [Web Client SDK Guide](https://docs.aws.amazon.com/dcv/latest/websdkguide/)）
  2. 解压后将其中的 UMD 版本目录（`dcvjs-umd/`，旧版本可能直接名为 `dcvjs/`）复制到本仓库的 `demo-ui/dcvjs/`
  3. 确认 `demo-ui/dcvjs/dcv.js` 文件存在（前端通过 `<script src="dcvjs/dcv.js">` 加载）

### 一键部署

```bash
cd infra
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cdk synth      # 可选：先看生成的 CloudFormation 模板
cdk deploy     # 构建镜像 → 推 ECR → 创建全部资源
```

部署完成后输出：

| Output | 说明 |
|---|---|
| `FrontendUrl` | CloudFront 前端地址，打开即用 |
| `ApiEndpoint` | HTTP API 地址 |
| `AgentRuntimeArn` | AgentCore Runtime ARN |
| `TasksTableName` | DynamoDB 任务表 |

### 验证

```bash
# 提交任务
curl -X POST "$API_ENDPOINT/tasks" -H 'Content-Type: application/json' \
  -d '{"task": "打开 example.com 并告诉我页面标题", "max_steps": 10}'

# 轮询结果
curl "$API_ENDPOINT/tasks/<task_id>"
```

或直接打开 `FrontendUrl`，输入指令，任务运行时画面会通过 Live View 实时显示。

### 清理

```bash
cd infra && cdk destroy
```

> 日常运维（查日志、Live View、常见问题排障、更新部署）见 [`docs/operations.md`](docs/operations.md)。

## API

| Method | Path | 说明 |
|---|---|---|
| POST | `/tasks` | 提交任务 `{"task": "...", "max_steps": 20}`，立即返回 `task_id` |
| GET | `/tasks/{id}` | 查询状态：`pending → running → completed / failed` |
| GET | `/tasks` | 列出任务 |
| GET | `/tasks/{id}/live-view` | 为运行中的任务签发 Live View 预签名 URL（约 5 分钟有效） |
| DELETE | `/tasks/{id}` | 删除任务记录 |

## 安全注意事项（对外使用前必读）

| 项 | 现状（demo 默认） | 生产建议 |
|---|---|---|
| API 鉴权 | ⚠️ 无鉴权 | 加 Cognito JWT authorizer（`serverless_stack.py` 中已留注释位） |
| CORS | ⚠️ `*` | `infra/cdk.json` 的 `allowedOrigins` 收紧为 CloudFront 域名 |
| Prompt Injection | 无域名限制 | 用 browser-use 的 `allowed_domains` 限制可访问站点 |
| Live View | 预签名 URL 即通行证 | `/live-view` 必须置于鉴权之后；URL 5 分钟过期已内置 |
| 出站网络 | Runtime `PUBLIC` 模式 | 可访问范围可预期时改用 VPC 网络模式 |
| IAM | 浏览器权限已限定 `browser*` 资源 | 保持最小权限；`bedrock:InvokeModel` 可按模型 ARN 收紧 |

其他内置防护：Runtime 入口固定 `backend=agentcore`（不接受调用方覆盖）；任务文本长度与 `max_steps` 上限校验；浏览器会话在 `finally` 中必定 `stop()`（避免孤儿会话计费）；DynamoDB 任务记录 24h TTL 自动过期；前端任务文本用 `textContent` 渲染（防 XSS）。

## 本地开发

不部署也可以在本地跑（使用本机 AWS 凭证）：

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env

# CLI 单次任务（local/browserless/agentcore 三种后端可选）
agent-browser run "打开 news.ycombinator.com 总结前 5 条新闻" --backend agentcore

# 或启动本地 FastAPI + 前端（http://localhost:8000）
uvicorn agent_browser.api:app --reload --port 8000
```

> **默认模型说明**：本地与云端的默认模型是两套配置——
> 本地默认 `us.anthropic.claude-sonnet-5`（改 `.env` 的 `BEDROCK_MODEL_ID`）；
> 云端默认同为 `us.anthropic.claude-sonnet-5`（改 `infra/cdk.json` 的 `bedrockModelId` 后重新 `cdk deploy`）。
> 无论哪套，都需先在 Bedrock Console 开通对应模型的访问权限。
> 实测提示：Nova Pro 在复杂页面上常无法输出 browser-use 需要的结构化动作（任务会失败），浏览器智能体场景建议使用 Claude 系列。

## 费用构成

主要成本 = Bedrock token 费 + AgentCore Browser 会话时长费（任务结束自动停止）。Lambda / API Gateway / DynamoDB / CloudFront 在 demo 用量下接近于零；闲置时整套架构基本不产生费用（仅 ECR 镜像存储和日志的小额费用）。

## 许可说明

本仓库**不包含** Amazon DCV Web Client SDK——该 SDK 受其 EULA 约束（仅限内部使用、不可再分发），需按「部署 · 前置条件」自行从官方渠道下载并放入 `demo-ui/dcvjs/`（该目录已在 `.gitignore` 中排除）。使用 SDK 前请阅读并同意其随附的 EULA。

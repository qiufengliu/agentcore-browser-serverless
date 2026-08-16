# 运维手册

部署后（栈名 `AgentBrowserServerless`）的日常运维、排障与清理。本文不含任何账号特定信息，命令中的 `<placeholder>` 请替换为你自己部署的输出值。

## 1. 部署了哪些资源

所有资源由一个 CloudFormation 栈统一管理：Console → CloudFormation → `AgentBrowserServerless` → Resources，或：

```bash
aws cloudformation describe-stack-resources --stack-name AgentBrowserServerless \
  --query 'StackResources[].[ResourceType,PhysicalResourceId]' --output table
```

| 资源 | 用途 | 计费特征 |
|---|---|---|
| AgentCore Runtime | 托管 browser-use 大脑容器 | 按调用时的资源秒数计费，闲置不收钱 |
| AgentCore Browser（内置工具） | 每任务临时开一个托管浏览器 | 按会话时长，任务结束自动停止 |
| ECR 仓库（CDK asset） | Runtime 镜像 | 存储费，每月几美分级 |
| Lambda ×2（api / worker） | 任务 CRUD / 调用 Runtime | 按调用 |
| API Gateway (HTTP API) | REST 入口 | 按请求 |
| DynamoDB（按需模式） | 任务状态 + session 注册表，24h TTL | 按读写 |
| S3 + CloudFront | 前端静态页面 | 按流量，demo 用量接近零 |
| CloudWatch 日志组 | 各组件日志 | 按日志量 |

**主要成本 = Bedrock token 费 + 浏览器会话时长费**，其余在 demo 用量下可忽略。

## 2. 查日志

```bash
# 部署输出里拿 Runtime ARN，最后一段是 runtime id（形如 name-xxxxxxxxxx）
# Runtime 容器日志（agent 每一步的决策和浏览器动作都在这里）
aws logs tail /aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT --since 30m --follow

# Worker Lambda 日志（InvokeAgentRuntime 调用层面的错误）
aws logs tail /aws/lambda/<worker-function-name> --since 30m --follow

# API Lambda 日志（HTTP 层错误、Live View 签名失败）
aws logs tail /aws/lambda/<api-function-name> --since 30m --follow
```

Lambda 函数名可在 CloudFormation Resources 或 `aws lambda list-functions` 中找到（前缀 `AgentBrowserServerless-`）。

## 3. 实时观看浏览器（Live View）

- **前端内置**：任务进入 running 且会话启动后，页面自动接入 DCV 画面
- **Console 方式**:AWS Console → Bedrock AgentCore → Built-in tools → Browser → Active session → View live session

## 4. 常见问题排障

| 现象 | 排查方向 |
|---|---|
| 任务一直 `pending` | worker Lambda 日志：多半是 `InvokeAgentRuntime` 权限或 Runtime ARN 环境变量问题 |
| `AccessDeniedException: StartBrowserSession` | Runtime 执行角色缺浏览器权限。CDK 栈已内置（`BrowserTool` 语句）；如果你改过角色，对照 `infra/stacks/serverless_stack.py` 恢复 |
| LLM 报 `AWS credentials not found` | `runner.py` 必须显式传 `session=boto3.Session()`（仓库已内置该修复，勿删） |
| LLM 报模型访问错误 | Bedrock Console → Model access 开通 `bedrockModelId` 指定的模型（区域要对） |
| 任务 `failed` 且 error 含超时 | 任务超过 worker Lambda 15 分钟上限：调小任务复杂度或 `max_steps` |
| `/live-view` 返回 409 | 正常现象：会话尚未启动或已结束。前端会在下一次轮询自动重试 |
| 前端画面黑屏/不出画面 | 预签名 URL 已过期（约 5 分钟）：前端每次连接前会取新 URL，若仍失败查 api Lambda 日志的签名报错 |
| 浏览器打不开某些站点 | 目标站点反爬/风控，或任务 prompt 不够明确；查 Runtime 日志里每步的动作 |
| CORS 报错 | `infra/cdk.json` 的 `allowedOrigins` 是否包含前端域名（默认 `*`） |

## 5. 更新与重新部署

```bash
cd infra && source .venv/bin/activate
cdk diff       # 预览变更
cdk deploy     # 代码或镜像有改动会自动重建推送
```

改动 `agentcore_runtime.py` / `src/` / `Dockerfile` / `requirements.txt` 会触发镜像重建；改动 `lambdas/` 会重新打包对应 Lambda；改动 `demo-ui/` 会重新同步 S3 并失效 CloudFront 缓存。

## 6. 彻底清理

```bash
cd infra && cdk destroy
```

栈删除后：DynamoDB 表、S3 桶（含对象）随栈删除（demo 配置为 DESTROY）；CDK asset 的 ECR 镜像和 bootstrap 资源是账号级共享的，不随栈删除，如需清理请到 ECR / CloudFormation（`CDKToolkit` 栈）单独处理。

## 7. 上生产前检查单

对照 README「安全注意事项」逐项收紧：API 鉴权（Cognito JWT）、CORS 白名单、`allowed_domains` 防 prompt injection、Runtime VPC 网络模式、`bedrock:InvokeModel` 资源收紧。另外建议：CloudWatch 告警（worker 失败率、Lambda 超时）、DynamoDB 表按需备份、CloudTrail 审计浏览器会话操作。

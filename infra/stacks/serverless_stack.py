"""方案 2 · Serverless 全托管架构.

用户浏览器
   ├─ 静态页面: S3 + CloudFront (demo-ui)
   ├─ REST:    API Gateway (HTTP API) ─► API Lambda ─► DynamoDB
   │                                        └─(异步)─► Worker Lambda ─► InvokeAgentRuntime
   └─ Live View: DCV WSS 直连 AgentCore Browser（预签名 URL 由 API Lambda 签发）

AgentCore Runtime 容器（本仓库根目录 Dockerfile 构建）
   ├─► AgentCore Browser（托管浏览器，session 信息写回 DynamoDB）
   └─► Amazon Bedrock LLM
"""

import os

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    aws_apigatewayv2 as apigwv2,
    aws_apigatewayv2_integrations as apigwv2_integrations,
    aws_bedrockagentcore as agentcore,
    aws_cloudfront as cloudfront,
    aws_cloudfront_origins as origins,
    aws_dynamodb as dynamodb,
    aws_ecr_assets as ecr_assets,
    aws_iam as iam,
    aws_lambda as _lambda,
    aws_s3 as s3,
    aws_s3_deployment as s3deploy,
)
from constructs import Construct

# 仓库根目录（Dockerfile / demo-ui / lambdas 都相对它定位）
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


class ServerlessBrowserAgentStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        model_id = self.node.try_get_context("bedrockModelId") or "us.amazon.nova-pro-v1:0"
        allowed_origins = self.node.try_get_context("allowedOrigins") or ["*"]

        # ── 1. DynamoDB：任务状态 + 浏览器 session 注册表 ──────────────
        tasks_table = dynamodb.Table(
            self,
            "TasksTable",
            partition_key=dynamodb.Attribute(name="task_id", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="expires_at",
            removal_policy=RemovalPolicy.DESTROY,  # demo：删栈即删表
        )

        # ── 2. Runtime 容器镜像（CDK 本地构建并推送 ECR，ARM64） ────────
        runtime_image = ecr_assets.DockerImageAsset(
            self,
            "RuntimeImage",
            directory=PROJECT_ROOT,
            file="Dockerfile",
            platform=ecr_assets.Platform.LINUX_ARM64,
        )

        # ── 3. Runtime 执行角色 ───────────────────────────────────────
        runtime_role = iam.Role(
            self,
            "RuntimeExecutionRole",
            assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
            description="Execution role for browser-use agent on AgentCore Runtime",
        )
        runtime_image.repository.grant_pull(runtime_role)
        runtime_role.add_to_policy(
            iam.PolicyStatement(
                sid="Logs",
                actions=[
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:DescribeLogGroups",
                    "logs:DescribeLogStreams",
                ],
                resources=[f"arn:aws:logs:{self.region}:{self.account}:log-group:/aws/bedrock-agentcore/*"],
            )
        )
        runtime_role.add_to_policy(
            iam.PolicyStatement(
                sid="BedrockLLM",
                actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                resources=["*"],  # inference profile 会跨 region 路由，收紧时按模型 ARN 列举
            )
        )
        # 关键权限：托管浏览器（部署工具默认不给，缺了必报 AccessDenied）
        runtime_role.add_to_policy(
            iam.PolicyStatement(
                sid="BrowserTool",
                actions=[
                    "bedrock-agentcore:StartBrowserSession",
                    "bedrock-agentcore:StopBrowserSession",
                    "bedrock-agentcore:GetBrowserSession",
                    "bedrock-agentcore:ConnectBrowserAutomationStream",
                ],
                resources=[
                    f"arn:aws:bedrock-agentcore:{self.region}:aws:browser*",
                    f"arn:aws:bedrock-agentcore:{self.region}:{self.account}:browser*",
                ],
            )
        )
        runtime_role.add_to_policy(
            iam.PolicyStatement(
                sid="WorkloadIdentity",
                actions=["bedrock-agentcore:GetWorkloadAccessToken"],
                resources=[
                    f"arn:aws:bedrock-agentcore:{self.region}:{self.account}:workload-identity-directory/*"
                ],
            )
        )
        tasks_table.grant_write_data(runtime_role)  # session 注册表回写

        # ── 4. AgentCore Runtime ─────────────────────────────────────
        runtime = agentcore.CfnRuntime(
            self,
            "AgentRuntime",
            agent_runtime_name="agent_browser_serverless",
            agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                container_configuration=agentcore.CfnRuntime.ContainerConfigurationProperty(
                    container_uri=runtime_image.image_uri,
                ),
            ),
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(
                network_mode="PUBLIC",
            ),
            protocol_configuration="HTTP",
            role_arn=runtime_role.role_arn,
            environment_variables={
                "BROWSER_BACKEND": "agentcore",
                "BEDROCK_MODEL_ID": model_id,
                "AGENTCORE_REGION": self.region,
                "TASKS_TABLE": tasks_table.table_name,
            },
        )
        runtime.node.add_dependency(runtime_role)

        # ── 5. Worker Lambda：调用 Runtime 并回写结果 ─────────────────
        worker_fn = _lambda.Function(
            self,
            "WorkerFn",
            runtime=_lambda.Runtime.PYTHON_3_12,
            handler="handler.handler",
            architecture=_lambda.Architecture.ARM_64,
            code=_lambda.Code.from_asset(os.path.join(PROJECT_ROOT, "lambdas", "worker")),
            timeout=Duration.minutes(15),  # 浏览器任务动辄数分钟
            memory_size=256,
            environment={
                "TASKS_TABLE": tasks_table.table_name,
                "AGENT_RUNTIME_ARN": runtime.attr_agent_runtime_arn,
            },
        )
        tasks_table.grant_read_write_data(worker_fn)
        worker_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["bedrock-agentcore:InvokeAgentRuntime"],
                resources=[
                    runtime.attr_agent_runtime_arn,
                    f"{runtime.attr_agent_runtime_arn}/*",
                ],
            )
        )

        # ── 6. API Lambda：任务 CRUD + Live View 签名 ─────────────────
        # bundling 用 Docker 把 bedrock-agentcore SDK 打进部署包
        api_fn = _lambda.Function(
            self,
            "ApiFn",
            runtime=_lambda.Runtime.PYTHON_3_12,
            handler="handler.handler",
            # ARM64：与本地打包环境（Apple Silicon 上的 arm64 bundling 镜像）保持一致，
            # 避免 pydantic_core 等编译扩展的架构不匹配
            architecture=_lambda.Architecture.ARM_64,
            code=_lambda.Code.from_asset(
                os.path.join(PROJECT_ROOT, "lambdas", "api"),
                bundling={
                    "image": _lambda.Runtime.PYTHON_3_12.bundling_image,
                    "command": [
                        "bash",
                        "-c",
                        "pip install -r requirements.txt -t /asset-output && cp handler.py /asset-output/",
                    ],
                },
            ),
            timeout=Duration.seconds(29),
            memory_size=256,
            environment={
                "TASKS_TABLE": tasks_table.table_name,
                "WORKER_FN": worker_fn.function_name,
            },
        )
        tasks_table.grant_read_write_data(api_fn)
        worker_fn.grant_invoke(api_fn)
        # Live View 预签名：URL 以 API Lambda 的身份签出，用户浏览器凭它直连 DCV 流
        api_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "bedrock-agentcore:GetBrowserSession",
                    "bedrock-agentcore:ConnectBrowserLiveViewStream",
                ],
                resources=[
                    f"arn:aws:bedrock-agentcore:{self.region}:aws:browser*",
                    f"arn:aws:bedrock-agentcore:{self.region}:{self.account}:browser*",
                ],
            )
        )

        # ── 7. HTTP API ──────────────────────────────────────────────
        # ⚠️ demo 默认无鉴权、CORS 全开。对外使用前务必：
        #    1) 把 cdk.json 的 allowedOrigins 收紧为 CloudFront 域名
        #    2) 加 JWT authorizer（Cognito User Pool）：
        #       from aws_cdk import aws_apigatewayv2_authorizers as authorizers
        #       authorizer = authorizers.HttpJwtAuthorizer(...)  # 传给 add_routes
        http_api = apigwv2.HttpApi(
            self,
            "TasksApi",
            cors_preflight=apigwv2.CorsPreflightOptions(
                allow_origins=allowed_origins,
                allow_methods=[
                    apigwv2.CorsHttpMethod.GET,
                    apigwv2.CorsHttpMethod.POST,
                    apigwv2.CorsHttpMethod.DELETE,
                ],
                allow_headers=["Content-Type", "Authorization"],
            ),
        )
        integration = apigwv2_integrations.HttpLambdaIntegration("ApiIntegration", api_fn)
        http_api.add_routes(path="/tasks", methods=[apigwv2.HttpMethod.POST, apigwv2.HttpMethod.GET], integration=integration)
        http_api.add_routes(path="/tasks/{id}", methods=[apigwv2.HttpMethod.GET, apigwv2.HttpMethod.DELETE], integration=integration)
        http_api.add_routes(path="/tasks/{id}/live-view", methods=[apigwv2.HttpMethod.GET], integration=integration)

        # ── 8. 前端：S3 + CloudFront ─────────────────────────────────
        site_bucket = s3.Bucket(
            self,
            "SiteBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )
        distribution = cloudfront.Distribution(
            self,
            "SiteDistribution",
            default_root_object="index.html",
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(site_bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
            ),
        )
        s3deploy.BucketDeployment(
            self,
            "SiteDeployment",
            destination_bucket=site_bucket,
            distribution=distribution,  # 部署后自动失效缓存
            sources=[
                s3deploy.Source.asset(os.path.join(PROJECT_ROOT, "demo-ui")),
                # 前端运行时配置：把 API 地址注入 config.js（index.html 会加载它）
                s3deploy.Source.data(
                    "config.js",
                    f'window.APP_CONFIG = {{ apiBase: "{http_api.api_endpoint}" }};',
                ),
            ],
        )

        # ── Outputs ──────────────────────────────────────────────────
        CfnOutput(self, "FrontendUrl", value=f"https://{distribution.distribution_domain_name}")
        CfnOutput(self, "ApiEndpoint", value=http_api.api_endpoint)
        CfnOutput(self, "AgentRuntimeArn", value=runtime.attr_agent_runtime_arn)
        CfnOutput(self, "TasksTableName", value=tasks_table.table_name)

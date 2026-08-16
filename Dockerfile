# AgentCore Runtime 容器镜像（由 CDK DockerImageAsset 构建，linux/arm64）
# 容器内只跑 browser-use「大脑」，浏览器走托管的 AgentCore Browser，无需安装 Chrome。
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
WORKDIR /app

ENV UV_SYSTEM_PYTHON=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_PROGRESS=1 \
    PYTHONUNBUFFERED=1 \
    DOCKER_CONTAINER=1

COPY requirements.txt requirements.txt
RUN uv pip install -r requirements.txt

# 非 root 运行
RUN useradd -m -u 1000 bedrock_agentcore

# 只拷贝运行必需的代码（.dockerignore 排除 infra/lambdas/demo-ui 等）
COPY agentcore_runtime.py ./
COPY src/ ./src/

USER bedrock_agentcore
EXPOSE 8080

CMD ["python", "-m", "agentcore_runtime"]

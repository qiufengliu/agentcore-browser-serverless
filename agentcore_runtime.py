"""AgentCore Runtime entrypoint: browser-use agent hosted on Bedrock AgentCore Runtime.

架构（方案 2 · Serverless 全托管）：
    前端 (S3 + CloudFront)
        └─► API Gateway ─► Lambda (api)   ── 任务 CRUD / Live View 签名（读 DynamoDB）
                              └─► Lambda (worker, 异步)
                                    └─► invoke_agent_runtime ─► 本文件
                                          └─► browser-use Agent (大脑)
                                                ├─► AgentCore Browser (托管浏览器, CDP over SigV4 WSS)
                                                └─► Amazon Bedrock LLM

Live View 关键设计：
    浏览器会话在本 Runtime 容器内启动，外部 Lambda 无法直接拿到 session_id。
    因此本文件在会话启动的瞬间（on_session 回调）把
    {task_id → session_id, identifier, region} 写入 DynamoDB（TASKS_TABLE），
    API Lambda 据此为前端签发 DCV Live View 预签名 URL。

Payload 格式:
    {"prompt": "打开 example.com 并总结内容", "max_steps": 40, "task_id": "abc12345"}

本地测试:
    python agentcore_runtime.py          # 监听 :8080
    curl -X POST localhost:8080/invocations -d '{"prompt": "..."}'
"""

import logging
import os
import sys

# 让 src/ 布局的包无需安装即可导入（容器内直接以脚本方式运行本文件）
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp

from agent_browser.config import Settings
from agent_browser.runner import run_task

logger = logging.getLogger(__name__)

app = BedrockAgentCoreApp()

# DynamoDB 任务表（由 CDK 注入环境变量；不设置则跳过 session 注册，退化为纯问答模式）
TASKS_TABLE = os.getenv("TASKS_TABLE", "")
_ddb = boto3.resource("dynamodb") if TASKS_TABLE else None


def _register_session(task_id: str, client) -> None:
    """把浏览器 session 信息写入 DynamoDB，供 API Lambda 签发 Live View URL。"""
    if not (_ddb and task_id):
        return
    try:
        _ddb.Table(TASKS_TABLE).update_item(
            Key={"task_id": task_id},
            UpdateExpression=(
                "SET session_id = :sid, session_identifier = :ident, "
                "session_region = :region, #st = :running"
            ),
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":sid": client.session_id,
                ":ident": client.identifier,
                ":region": client.region,
                ":running": "running",
            },
        )
        logger.info("Session registered  task_id=%s session_id=%s", task_id, client.session_id)
    except Exception as exc:  # session 注册失败不能影响任务本身
        logger.warning("Failed to register session for task %s: %s", task_id, exc)


def _clear_session(task_id: str) -> None:
    """任务结束后清除 session 信息（会话已 stop，Live View URL 不再有效）。"""
    if not (_ddb and task_id):
        return
    try:
        _ddb.Table(TASKS_TABLE).update_item(
            Key={"task_id": task_id},
            UpdateExpression="REMOVE session_id, session_identifier, session_region",
        )
    except Exception as exc:
        logger.warning("Failed to clear session for task %s: %s", task_id, exc)


@app.entrypoint
async def invoke(payload: dict, context=None) -> dict:
    """执行一个自然语言浏览器任务并返回结果。"""
    task = payload.get("prompt") or payload.get("task")
    if not task:
        return {"error": "payload 需要包含 'prompt' 或 'task' 字段"}

    task_id = str(payload.get("task_id") or "")
    max_steps = int(payload.get("max_steps", 40))

    settings = Settings()
    # Runtime 内固定使用 AgentCore Browser（托管浏览器）。
    # 安全考虑：不接受 payload 覆盖 backend，防止调用方切到 local/browserless。
    settings.backend = "agentcore"

    try:
        history = await run_task(
            task,
            settings=settings,
            headless=True,
            max_steps=max_steps,
            on_session=lambda client: _register_session(task_id, client),
        )
    finally:
        _clear_session(task_id)

    return {
        "task_id": task_id,
        "result": history.final_result(),
        "success": history.is_successful(),
        "steps": len(history.history),
        "backend": settings.backend,
        "model": settings.model_id,
    }


if __name__ == "__main__":
    app.run()

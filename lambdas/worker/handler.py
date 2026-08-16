"""Worker Lambda: 同步调用 AgentCore Runtime 并把结果回写 DynamoDB.

被 API Lambda 以 InvocationType=Event（异步）触发，事件格式：
    {"task_id": "abc12345", "prompt": "...", "max_steps": 20}

浏览器任务通常运行数分钟，本函数超时应设为 15 分钟（Lambda 上限）。
Runtime 容器会在浏览器会话启动时自行把 session_id 写入 DynamoDB（Live View 用），
本函数只负责：状态流转（running → completed/failed）+ 最终结果落库。

环境变量（由 CDK 注入）：
    TASKS_TABLE        DynamoDB 表名
    AGENT_RUNTIME_ARN  AgentCore Runtime 的 ARN
"""

import json
import os
import uuid
from datetime import datetime, timezone

import boto3

TASKS_TABLE = os.environ["TASKS_TABLE"]
AGENT_RUNTIME_ARN = os.environ["AGENT_RUNTIME_ARN"]

_table = boto3.resource("dynamodb").Table(TASKS_TABLE)
_agentcore = boto3.client("bedrock-agentcore")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _update(task_id: str, **attrs) -> None:
    names = {f"#k{i}": k for i, k in enumerate(attrs)}
    values = {f":v{i}": v for i, v in enumerate(attrs.values())}
    expr = ", ".join(f"#k{i} = :v{i}" for i in range(len(attrs)))
    _table.update_item(
        Key={"task_id": task_id},
        UpdateExpression=f"SET {expr}",
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def handler(event, context):
    task_id = event["task_id"]
    prompt = event["prompt"]
    max_steps = int(event.get("max_steps", 20))

    _update(task_id, status="running")

    try:
        resp = _agentcore.invoke_agent_runtime(
            agentRuntimeArn=AGENT_RUNTIME_ARN,
            # runtimeSessionId 要求 ≥33 字符；每个任务独立会话，互不串上下文
            runtimeSessionId=f"task-{task_id}-{uuid.uuid4().hex}",
            payload=json.dumps(
                {"prompt": prompt, "max_steps": max_steps, "task_id": task_id}
            ).encode(),
        )
        raw = resp["response"].read()
        result = json.loads(raw)

        if result.get("error"):
            _update(task_id, status="failed", error=str(result["error"]), completed_at=_now())
        elif not result.get("result") and not result.get("success"):
            # agent 中止（如 LLM 连续失败）：无结果且 success=False，按失败处理
            _update(
                task_id,
                status="failed",
                error="Agent 未能完成任务（可能是模型无法处理该页面，可换更强模型或简化任务）",
                steps=int(result.get("steps", 0)),
                completed_at=_now(),
            )
        else:
            _update(
                task_id,
                status="completed",
                result=result.get("result") or "",
                steps=int(result.get("steps", 0)),
                completed_at=_now(),
            )
    except Exception as e:  # noqa: BLE001 — 失败必须落库，否则前端永远 pending
        print(f"ERROR task={task_id}: {e}")
        _update(task_id, status="failed", error=str(e)[:1000], completed_at=_now())

    return {"task_id": task_id}

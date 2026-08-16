"""API Lambda: 任务 CRUD + Live View 预签名 URL.

由 API Gateway (HTTP API) 以 proxy 方式调用：
    POST   /tasks                 提交任务（写 DynamoDB + 异步触发 worker Lambda）
    GET    /tasks                 列出任务
    GET    /tasks/{id}            查询任务状态和结果
    GET    /tasks/{id}/live-view  为运行中的任务签发新鲜的 DCV Live View 预签名 URL
    DELETE /tasks/{id}            删除任务记录

环境变量（由 CDK 注入）：
    TASKS_TABLE   DynamoDB 表名
    WORKER_FN     worker Lambda 函数名
"""

import json
import os
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import boto3

TASKS_TABLE = os.environ["TASKS_TABLE"]
WORKER_FN = os.environ["WORKER_FN"]

MAX_STEPS_LIMIT = 60
TASK_TTL_SECONDS = 24 * 3600  # 任务记录保留 24 小时（DynamoDB TTL）

_ddb = boto3.resource("dynamodb")
_table = _ddb.Table(TASKS_TABLE)
_lambda = boto3.client("lambda")


def _resp(status: int, body: dict | list) -> dict:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, ensure_ascii=False, default=_json_default),
    }


def _json_default(o):
    if isinstance(o, Decimal):
        return int(o) if o == int(o) else float(o)
    raise TypeError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Route handlers ──────────────────────────────────────────────

def create_task(body: dict) -> dict:
    task_text = (body.get("task") or body.get("prompt") or "").strip()
    if not task_text:
        return _resp(400, {"detail": "body 需要包含 'task' 字段"})
    if len(task_text) > 2000:
        return _resp(400, {"detail": "任务描述过长（上限 2000 字符）"})

    max_steps = min(int(body.get("max_steps", 20)), MAX_STEPS_LIMIT)
    task_id = uuid.uuid4().hex[:8]

    item = {
        "task_id": task_id,
        "task": task_text,
        "status": "pending",
        "backend": "agentcore",
        "max_steps": max_steps,
        "created_at": _now(),
        "expires_at": int(time.time()) + TASK_TTL_SECONDS,
    }
    _table.put_item(Item=item)

    # 异步触发 worker（fire-and-forget），本请求立即返回
    _lambda.invoke(
        FunctionName=WORKER_FN,
        InvocationType="Event",
        Payload=json.dumps(
            {"task_id": task_id, "prompt": task_text, "max_steps": max_steps}
        ).encode(),
    )
    return _resp(200, _public_view(item))


def get_task(task_id: str) -> dict:
    item = _table.get_item(Key={"task_id": task_id}).get("Item")
    if not item:
        return _resp(404, {"detail": "Task not found"})
    return _resp(200, _public_view(item))


def list_tasks() -> dict:
    items = _table.scan(Limit=50).get("Items", [])
    items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return _resp(200, [_public_view(i) for i in items])


def live_view(task_id: str) -> dict:
    """签发新鲜的 Live View 预签名 URL（约 5 分钟有效，前端每次连接前调用）。"""
    item = _table.get_item(Key={"task_id": task_id}).get("Item")
    if not item:
        return _resp(404, {"detail": "Task not found"})

    session_id = item.get("session_id")
    identifier = item.get("session_identifier")
    region = item.get("session_region")
    if not (session_id and identifier and region):
        return _resp(409, {"detail": "该任务当前没有活跃的浏览器会话（尚未启动或已结束）"})

    from bedrock_agentcore.tools.browser_client import BrowserClient

    client = BrowserClient(region=region)
    client.identifier = identifier
    client.session_id = session_id
    try:
        url = client.generate_live_view_url(expires=300)
    except Exception as e:
        return _resp(500, {"detail": f"Failed to sign live view URL: {e}"})
    return _resp(200, {"url": url, "session_id": session_id, "expires_in": 300})


def delete_task(task_id: str) -> dict:
    _table.delete_item(Key={"task_id": task_id})
    return _resp(200, {"detail": "deleted"})


def _public_view(item: dict) -> dict:
    """对外返回的字段（隐藏内部 session 细节，Live View 统一走签名接口）。"""
    return {
        "id": item["task_id"],
        "task": item.get("task"),
        "status": item.get("status"),
        "result": item.get("result"),
        "error": item.get("error"),
        "backend": item.get("backend"),
        "session_id": item.get("session_id"),
        "created_at": item.get("created_at"),
        "completed_at": item.get("completed_at"),
    }


# ── Entry point (HTTP API payload v2) ───────────────────────────

def handler(event, context):
    route = event.get("routeKey", "")
    path_params = event.get("pathParameters") or {}
    task_id = path_params.get("id", "")

    try:
        if route == "POST /tasks":
            body = json.loads(event.get("body") or "{}")
            return create_task(body)
        if route == "GET /tasks":
            return list_tasks()
        if route == "GET /tasks/{id}":
            return get_task(task_id)
        if route == "GET /tasks/{id}/live-view":
            return live_view(task_id)
        if route == "DELETE /tasks/{id}":
            return delete_task(task_id)
        return _resp(404, {"detail": f"Unknown route: {route}"})
    except json.JSONDecodeError:
        return _resp(400, {"detail": "Invalid JSON body"})
    except Exception as e:  # noqa: BLE001 — demo 级兜底
        print(f"ERROR: {e}")
        return _resp(500, {"detail": "Internal error"})

"""
Demo API: 模拟电视端调用 AI Browser Agent

Endpoints:
    POST /tasks          - 提交浏览器任务（异步）
    GET  /tasks/{id}     - 查询任务状态和结果
    GET  /tasks          - 列出所有任务
    DELETE /tasks/{id}   - 取消任务

启动:
    uvicorn agent_browser.api:app --reload --port 8000
"""

import asyncio
import uuid
from datetime import datetime
from enum import Enum
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .config import Settings
from .runner import run_task

app = FastAPI(
    title="AI Browser Agent API",
    description="电视端云端浏览器智能体 API",
    version="0.1.0",
)

# Allow cross-origin for demo UI
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Models ──────────────────────────────────────────────────────

class TaskStatus(str, Enum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"


class TaskCreate(BaseModel):
    task: str
    max_steps: int = 20
    backend: Optional[str] = None  # override BROWSER_BACKEND


class TaskResponse(BaseModel):
    id: str
    task: str
    status: TaskStatus
    result: Optional[str] = None
    error: Optional[str] = None
    backend: Optional[str] = None
    session_id: Optional[str] = None
    live_view_url: Optional[str] = None
    created_at: str
    completed_at: Optional[str] = None


# ── In-memory task store (demo only) ────────────────────────────

tasks_store: dict[str, TaskResponse] = {}

# Active AgentCore browser sessions per task (for Live View URL refresh).
# Presigned live-view URLs expire in <=300s, so the UI fetches a fresh one
# from GET /tasks/{id}/live-view right before connecting.
_live_sessions: dict[str, dict] = {}


# ── Background task runner ──────────────────────────────────────

async def _execute_task(task_id: str, task_text: str, settings: Settings, max_steps: int):
    """Run browser-use agent in background and update task store."""
    tasks_store[task_id].status = TaskStatus.running

    def _on_session(client):
        """Called by the agentcore backend once the browser session starts."""
        _live_sessions[task_id] = {
            "region": client.region,
            "identifier": client.identifier,
            "session_id": client.session_id,
        }
        tasks_store[task_id].session_id = client.session_id
        try:
            tasks_store[task_id].live_view_url = client.generate_live_view_url(expires=300)
        except Exception:
            pass  # live view is best-effort; the task itself must not fail

    try:
        history = await run_task(
            task_text,
            settings=settings,
            headless=True,
            max_steps=max_steps,
            on_session=_on_session,
        )
        tasks_store[task_id].status = TaskStatus.completed
        tasks_store[task_id].result = history.final_result()
        tasks_store[task_id].completed_at = datetime.now().isoformat()
    except Exception as e:
        tasks_store[task_id].status = TaskStatus.failed
        tasks_store[task_id].error = str(e)
        tasks_store[task_id].completed_at = datetime.now().isoformat()
    finally:
        # Session is stopped by the backend context manager; URL is now dead.
        _live_sessions.pop(task_id, None)
        tasks_store[task_id].live_view_url = None


# ── Endpoints ───────────────────────────────────────────────────

@app.post("/tasks", response_model=TaskResponse)
async def create_task(body: TaskCreate):
    """提交一个浏览器任务（异步执行）"""
    task_id = str(uuid.uuid4())[:8]
    settings = Settings()
    if body.backend:
        settings.backend = body.backend

    task_resp = TaskResponse(
        id=task_id,
        task=body.task,
        status=TaskStatus.pending,
        backend=settings.backend,
        created_at=datetime.now().isoformat(),
    )
    tasks_store[task_id] = task_resp

    # Fire and forget
    asyncio.create_task(_execute_task(task_id, body.task, settings, body.max_steps))

    return task_resp


@app.get("/tasks/{task_id}", response_model=TaskResponse)
async def get_task(task_id: str):
    """查询任务状态和结果"""
    if task_id not in tasks_store:
        raise HTTPException(status_code=404, detail="Task not found")
    return tasks_store[task_id]


@app.get("/tasks", response_model=list[TaskResponse])
async def list_tasks():
    """列出所有任务"""
    return list(tasks_store.values())


@app.get("/tasks/{task_id}/live-view")
async def get_live_view_url(task_id: str):
    """为运行中的 agentcore 任务生成一个新的 Live View 预签名 URL（约 5 分钟有效）。

    前端应在建立 DCV 连接前调用此接口获取新鲜 URL，而不是复用旧的。
    """
    if task_id not in tasks_store:
        raise HTTPException(status_code=404, detail="Task not found")
    session = _live_sessions.get(task_id)
    if not session:
        raise HTTPException(
            status_code=409,
            detail="No active AgentCore browser session for this task "
            "(task finished, or backend is not 'agentcore')",
        )

    from bedrock_agentcore.tools.browser_client import BrowserClient

    client = BrowserClient(region=session["region"])
    client.identifier = session["identifier"]
    client.session_id = session["session_id"]
    try:
        url = client.generate_live_view_url(expires=300)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to sign live view URL: {e}")
    return {"url": url, "session_id": session["session_id"], "expires_in": 300}


@app.delete("/tasks/{task_id}")
async def delete_task(task_id: str):
    """删除任务记录"""
    if task_id not in tasks_store:
        raise HTTPException(status_code=404, detail="Task not found")
    del tasks_store[task_id]
    return {"detail": "deleted"}


# ── Serve Demo UI ──────────────────────────────────────────────

import os

_demo_dir = os.path.join(os.path.dirname(__file__), "..", "..", "demo-ui")
if os.path.isdir(_demo_dir):
    app.mount("/demo", StaticFiles(directory=_demo_dir, html=True), name="demo-ui")


@app.get("/")
async def root():
    """Redirect to demo UI or return API info"""
    if os.path.isdir(_demo_dir):
        # 重定向到 /demo/，保证 index.html 里的相对路径（dcvjs/、config.js）正确解析
        from fastapi.responses import RedirectResponse

        return RedirectResponse(url="/demo/")
    return {"message": "AI Browser Agent API", "docs": "/docs"}

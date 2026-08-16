"""AWS Bedrock AgentCore Browser backend (managed, isolated cloud browser).

Lifecycle:
    1. BrowserClient(region) → 创建客户端
    2. client.start(session_timeout_seconds=...) → 启动会话（AWS 分配一个沙箱 Chrome）
    3. client.generate_ws_headers() → 获取 SigV4 签名的 WSS URL + headers
    4. Browser(cdp_url=ws_url, headers=headers) → browser-use 通过 CDP 直连
    5. Agent 运行 ...
    6. client.stop() → 释放会话，避免持续计费

Live View:
    会话运行期间可在 AWS Console 实时观看：
    AgentCore Console → Built-in tools → Browser → 找到 Active session → View live session

所需 IAM 权限:
    bedrock-agentcore:StartBrowserSession
    bedrock-agentcore:StopBrowserSession
    bedrock-agentcore:ConnectBrowserAutomationStream
    bedrock-agentcore:ConnectBrowserLiveViewStream  (Live View)
    bedrock:InvokeModel  (LLM 调用)
"""

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator, Callable, Optional

from bedrock_agentcore.tools.browser_client import BrowserClient
from browser_use import Browser

from ..config import Settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def agentcore_browser(
    settings: Settings,
    on_session: Optional[Callable[[BrowserClient], None]] = None,
) -> AsyncIterator[Browser]:
    """Start an AgentCore Browser session and yield a configured browser-use Browser.

    The session is always stopped on exit (success or failure) to avoid
    orphan sessions accumulating charges.

    Args:
        settings: Runtime settings (region, timeout).
        on_session: Optional callback invoked right after the session starts,
            receiving the ``BrowserClient``. Useful to surface ``session_id``
            or a Live View presigned URL (``client.generate_live_view_url()``)
            to a UI while the agent is running.
    """
    client = BrowserClient(region=settings.agentcore_region)

    # Start the managed browser session
    client.start(session_timeout_seconds=settings.agentcore_session_timeout)
    logger.info(
        "AgentCore Browser session started  session_id=%s  region=%s  timeout=%ds",
        client.session_id,
        settings.agentcore_region,
        settings.agentcore_session_timeout,
    )

    if on_session is not None:
        try:
            on_session(client)
        except Exception as exc:  # never let UI plumbing break the task
            logger.warning("on_session callback failed: %s", exc)

    try:
        # Generate SigV4-signed WebSocket URL + auth headers for CDP connection
        ws_url, headers = client.generate_ws_headers()
        logger.debug("CDP endpoint: %s", ws_url)

        # Construct browser-use Browser pointing at remote AgentCore Chrome
        browser = Browser(
            cdp_url=ws_url,
            headers=headers,
            # is_local=False tells browser-use not to attempt launching Chromium
        )
        try:
            yield browser
        finally:
            # Disconnect from the CDP session
            try:
                await browser.kill()
            except Exception:
                pass
    finally:
        # Always stop the AgentCore session to release cloud resources
        try:
            client.stop()
            logger.info("AgentCore Browser session stopped  session_id=%s", client.session_id)
        except Exception as exc:
            logger.warning("Failed to stop AgentCore session: %s", exc)

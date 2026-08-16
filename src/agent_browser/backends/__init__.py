"""Pluggable browser backends.

Each backend is an async context manager that yields a configured
``browser_use.Browser`` and tears down any remote session on exit.
"""

from contextlib import AbstractAsyncContextManager
from typing import Callable, Optional

from browser_use import Browser

from ..config import Settings
from .agentcore import agentcore_browser
from .browserless import browserless_browser
from .local import local_browser

__all__ = ["open_browser", "local_browser", "browserless_browser", "agentcore_browser"]


def open_browser(
    settings: Settings,
    headless: bool = True,
    on_session: Optional[Callable] = None,
) -> AbstractAsyncContextManager[Browser]:
    """Return the browser context manager for the configured backend.

    ``on_session`` is only meaningful for the ``agentcore`` backend (it receives
    the BrowserClient after the managed session starts); other backends ignore it.
    """
    backend = settings.backend.lower()
    if backend == "local":
        return local_browser(headless=headless)
    if backend == "browserless":
        return browserless_browser(settings)
    if backend == "agentcore":
        return agentcore_browser(settings, on_session=on_session)
    raise ValueError(
        f"Unknown BROWSER_BACKEND={settings.backend!r} "
        "(expected: local | browserless | agentcore)"
    )

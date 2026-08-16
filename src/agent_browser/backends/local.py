"""Local Chromium backend (dev / debugging).

browser-use launches and manages a local Chromium itself.
"""

from contextlib import asynccontextmanager
from typing import AsyncIterator

from browser_use import Browser


@asynccontextmanager
async def local_browser(headless: bool = True) -> AsyncIterator[Browser]:
    browser = Browser(headless=headless)
    try:
        yield browser
    finally:
        try:
            await browser.kill()
        except Exception:
            pass

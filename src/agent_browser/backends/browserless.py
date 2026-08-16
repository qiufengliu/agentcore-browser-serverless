"""browserless backend (self-hosted browser fleet).

Connects over CDP WebSocket to a browserless instance
(see docker-compose.yml: ``docker compose up -d``).
"""

from contextlib import asynccontextmanager
from typing import AsyncIterator
from urllib.parse import urlencode

from browser_use import Browser

from ..config import Settings


@asynccontextmanager
async def browserless_browser(settings: Settings) -> AsyncIterator[Browser]:
    cdp_url = settings.browserless_url
    if settings.browserless_token:
        sep = "&" if "?" in cdp_url else "?"
        cdp_url = f"{cdp_url}{sep}{urlencode({'token': settings.browserless_token})}"

    browser = Browser(cdp_url=cdp_url, is_local=False)
    try:
        yield browser
    finally:
        try:
            await browser.kill()
        except Exception:
            pass

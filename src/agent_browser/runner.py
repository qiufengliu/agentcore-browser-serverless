"""Agent runner: wires the LLM + browser backend into a browser-use Agent."""

import logging

import boto3
from browser_use import Agent
from browser_use.llm import ChatAWSBedrock

from .backends import open_browser
from .config import Settings

logger = logging.getLogger(__name__)


async def run_task(
    task: str,
    settings: Settings | None = None,
    headless: bool = True,
    max_steps: int = 40,
    on_session=None,
):
    """Run a natural-language browser task and return the agent history.

    ``on_session`` (agentcore backend only): callback receiving the
    BrowserClient once the managed browser session starts — lets callers
    expose session_id / Live View URL to a UI.
    """
    settings = settings or Settings()

    # Explicit boto3 session so the full default credential chain works
    # (env vars / profile / SSO / IAM role / container credentials on
    # AgentCore Runtime — ChatAWSBedrock alone only checks env var keys).
    llm = ChatAWSBedrock(
        model=settings.model_id,
        aws_region=settings.aws_region,
        session=boto3.Session(region_name=settings.aws_region),
    )

    logger.info("Backend=%s model=%s", settings.backend, settings.model_id)

    async with open_browser(settings, headless=headless, on_session=on_session) as browser:
        agent = Agent(task=task, llm=llm, browser=browser)
        history = await agent.run(max_steps=max_steps)

    return history

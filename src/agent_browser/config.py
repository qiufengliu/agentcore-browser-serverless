"""Configuration loaded from environment / .env file."""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


@dataclass
class Settings:
    # Which browser backend to use: local | browserless | agentcore
    backend: str = field(default_factory=lambda: os.getenv("BROWSER_BACKEND", "local"))

    # LLM (Amazon Bedrock)
    model_id: str = field(
        default_factory=lambda: os.getenv(
            "BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-5"
        )
    )
    aws_region: str = field(default_factory=lambda: os.getenv("AWS_REGION", "us-west-2"))

    # browserless backend
    browserless_url: str = field(
        default_factory=lambda: os.getenv("BROWSERLESS_URL", "ws://localhost:3000")
    )
    browserless_token: str = field(
        default_factory=lambda: os.getenv("BROWSERLESS_TOKEN", "")
    )

    # AWS AgentCore Browser backend
    agentcore_region: str = field(
        default_factory=lambda: os.getenv("AGENTCORE_REGION", "us-west-2")
    )
    agentcore_session_timeout: int = field(
        default_factory=lambda: int(os.getenv("AGENTCORE_SESSION_TIMEOUT", "3600"))
    )

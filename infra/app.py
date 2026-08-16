#!/usr/bin/env python3
"""CDK app: browser-use on AgentCore Runtime — Serverless 全托管架构（方案 2）."""

import os

import aws_cdk as cdk

from stacks.serverless_stack import ServerlessBrowserAgentStack

app = cdk.App()

ServerlessBrowserAgentStack(
    app,
    "AgentBrowserServerless",
    env=cdk.Environment(
        account=os.getenv("CDK_DEFAULT_ACCOUNT"),
        region=os.getenv("CDK_DEFAULT_REGION", "us-west-2"),
    ),
    description="browser-use agent on Bedrock AgentCore Runtime "
    "(S3+CloudFront frontend, API Gateway + Lambda + DynamoDB)",
)

app.synth()

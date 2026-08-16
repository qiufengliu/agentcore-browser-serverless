"""
browser-use 调用 AgentCore Browser 完整示例

前置条件:
    1. pip install browser-use[aws] bedrock-agentcore boto3
    2. AWS 凭证已配置 (aws configure / SSO / IAM Role)
    3. Bedrock 已开通 Claude Sonnet 4 模型访问
    4. IAM 权限包含:
       - bedrock-agentcore:StartBrowserSession
       - bedrock-agentcore:StopBrowserSession
       - bedrock-agentcore:ConnectBrowserAutomationStream
       - bedrock:InvokeModel

运行:
    python examples/agentcore_example.py
"""

import asyncio
from bedrock_agentcore.tools.browser_client import BrowserClient
from browser_use import Agent, Browser
from browser_use.llm import ChatAWSBedrock


async def main():
    # ============================================================
    # 1. 配置 LLM（Amazon Bedrock Claude）
    # ============================================================
    llm = ChatAWSBedrock(
        model="us.anthropic.claude-sonnet-5",
        aws_region="us-west-2",
    )

    # ============================================================
    # 2. 启动 AgentCore Browser 会话
    # ============================================================
    client = BrowserClient(region="us-west-2")
    client.start(session_timeout_seconds=900)  # 15 分钟超时
    print(f"✅ Browser session started: {client.session_id}")

    try:
        # ============================================================
        # 3. 获取 SigV4 签名的 WebSocket URL + Headers
        # ============================================================
        ws_url, headers = client.generate_ws_headers()
        # ws_url 形如: wss://bedrock-agentcore.us-west-2.amazonaws.com/browser-streams/...
        # headers 包含 SigV4 签名认证信息

        # ============================================================
        # 4. 用 CDP URL 创建 browser-use Browser 实例
        # ============================================================
        browser = Browser(
            cdp_url=ws_url,    # AgentCore Browser 的 WebSocket 端点
            headers=headers,   # SigV4 认证 headers
        )

        # ============================================================
        # 5. 创建 Agent 并执行任务
        # ============================================================
        agent = Agent(
            task="打开 https://news.ycombinator.com，总结今天前 3 条新闻的标题",
            llm=llm,
            browser=browser,
        )

        history = await agent.run(max_steps=20)

        # ============================================================
        # 6. 获取结果
        # ============================================================
        result = history.final_result()
        print(f"\n📋 Agent 结果:\n{result}")

    finally:
        # ============================================================
        # 7. 停止会话（释放资源，停止计费）
        # ============================================================
        client.stop()
        print(f"\n🛑 Browser session stopped")


if __name__ == "__main__":
    asyncio.run(main())

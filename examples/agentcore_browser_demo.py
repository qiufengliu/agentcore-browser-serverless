"""
AgentCore Browser Demo
功能：连接云端浏览器 → 访问网站 → 截图 → 提供 Live View URL
"""

import time
from playwright.sync_api import sync_playwright
from bedrock_agentcore.tools.browser_client import browser_session


REGION = "us-west-2"


def main():
    print("🚀 Step 1: 启动 Browser Session...")
    
    with browser_session(REGION, viewport={'width': 1920, 'height': 1080}) as client:
        ws_url, headers = client.generate_ws_headers()
        
        print(f"   Session 已启动")
        live_view_url = client.generate_live_view_url()
        print(f"\n{'='*60}")
        print(f"📺 Live View URL：")
        print(f"   {live_view_url}")
        print(f"{'='*60}\n")
        
        print("🎭 Step 2: Playwright 连接浏览器...")
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(ws_url, headers=headers)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else context.new_page()
            
            # 直接通过 URL 搜索（最可靠的方式）
            print("🌐 导航到 Wikipedia - Michael Jordan 页面...")
            page.goto("https://en.wikipedia.org/wiki/Michael_Jordan", timeout=30000)
            title = page.title()
            print(f"   Page title: {title}")
            
            print("📸 截图保存...")
            page.screenshot(path="wiki_jordan.png")
            print("✅ 截图已保存为 wiki_jordan.png")
            
            # 再访问一个页面
            print("\n🌐 导航到 AWS 文档...")
            page.goto("https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html", timeout=30000)
            title = page.title()
            print(f"   Page title: {title}")
            
            print("📸 截图保存...")
            page.screenshot(path="aws_docs.png")
            print("✅ 截图已保存为 aws_docs.png")
            
            print("\n👀 保持 5 秒供 Live View 观看...")
            time.sleep(5)
            
            browser.close()
    
    print("\n🎉 Demo 完成！Session 已自动关闭")


if __name__ == "__main__":
    main()

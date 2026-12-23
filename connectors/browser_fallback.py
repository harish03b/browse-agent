from dotenv import load_dotenv
from browser_use import Agent, Browser
from browser_use_sdk.v4 import BrowserUse

load_dotenv()

with BrowserUse() as client:
    # timeout is in minutes before the cloud browser auto-stops
    session = client.browsers.create(timeout=10)
    try:
        if not session.cdp_url:
            raise RuntimeError("Missing CDP URL")

        browser = Browser(cdp_url=session.cdp_url)
        agent = Agent(
            "Open https://example.com and return only the page title.",
            browser=browser,
        )
        result = agent.run_sync()

        if not result.is_done() or result.is_successful() is False:
            raise RuntimeError("The agent could not read the page")

        print("Result:", result.final_result())
    finally:
        client.browsers.stop(session.id)
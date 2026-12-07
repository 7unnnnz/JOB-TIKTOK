import sys
import asyncio

# Ensure Windows uses ProactorEventLoop for Playwright & Camoufox subprocess execution
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import os
import uvicorn

if __name__ == "__main__":
    loop_target = "asyncio.windows_events:ProactorEventLoop" if sys.platform == "win32" else "auto"
    enable_reload = os.environ.get("APP_RELOAD", "").strip() in ("1", "true", "True")
    if os.environ.get("APP_NO_RELOAD", "").strip() in ("1", "true", "True"):
        enable_reload = False
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8001,
        reload=enable_reload,
        loop=loop_target
    )


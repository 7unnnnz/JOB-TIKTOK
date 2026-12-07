import sys
import asyncio

# Critical for Windows: Playwright and Camoufox require ProactorEventLoop for subprocesses
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.logging import logger
from app.db.session import init_sqlite_wal
from app.api.v1.accounts import router as accounts_router
from app.api.v1.proxies import router as proxies_router
from app.api.v1.niches import router as niches_router
from app.api.v1.videos import router as videos_router
from app.api.v1.system import router as system_router
from app.api.v1.settings import router as settings_router, hydrate_runtime_settings_from_db
from app.api.v1.antidetect import router as antidetect_router
from app.api.v1.scheduler import router as scheduler_router
from app.api.v1.publish import router as publish_router
from app.api.v1.analytics import router as analytics_router
from app.api.v1.checker import router as checker_router
from app.services.resource_guard import check_nvenc_available
from app.workers.scheduler import start_scheduler, scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Khởi động hệ thống TikTok Local Automation...")

    # Windows event loop check for Playwright / Camoufox subprocess compatibility
    if sys.platform == "win32":
        try:
            from asyncio.windows_events import _WindowsSelectorEventLoop
            running_loop = asyncio.get_running_loop()
            if isinstance(running_loop, _WindowsSelectorEventLoop):
                logger.warning(
                    "[WINDOWS LOOP WARNING] Backend đang chạy trên SelectorEventLoop! "
                    "Playwright và Camoufox bắt buộc dùng ProactorEventLoop để khởi tạo trình duyệt. "
                    "Hãy khởi động bằng 'start.bat' hoặc 'python run.py' để đảm bảo ổn định 100%."
                )
        except Exception:
            pass

    await init_sqlite_wal()
    logger.info("SQLite WAL mode đã được kích hoạt thành công.")

    # Nạp lại AppSetting từ SQLite trước khi chạy scheduler/worker (và migrate secret plaintext -> enc:)
    try:
        await hydrate_runtime_settings_from_db()
    except Exception as e:
        logger.warning(f"Không thể hydrate app_settings lúc startup: {type(e).__name__}")

    # Nạp lại Proxy cooldown đã lưu trong SQLite (sống sót sau restart)
    try:
        from app.services.proxy_coordinator import proxy_coordinator
        await proxy_coordinator.hydrate_from_db()
    except Exception as e:
        logger.warning(f"Không thể hydrate proxy_leases lúc startup: {type(e).__name__}")

    nvenc_ok = check_nvenc_available()
    if nvenc_ok:
        logger.info("NVIDIA NVENC khả dụng cho FFmpeg video acceleration.")
    else:
        logger.warning("NVIDIA NVENC không tìm thấy. Sẽ fallback sang libx264.")

    await start_scheduler()

    yield
    logger.info("Hệ thống TikTok Local Automation đang tắt...")

    try:
        from app.services.sync_service import window_sync_service
        await window_sync_service.stop()
    except Exception:
        pass
    try:
        from app.services.batch_publish_service import batch_publish_manager
        await batch_publish_manager.shutdown()
    except Exception:
        pass
    try:
        from app.services.antidetect_service import AntidetectService
        await AntidetectService.close_all_sessions()
    except Exception:
        pass
    try:
        from app.services.session_service import ACTIVE_MANUAL_SESSIONS, SessionService
        for acc_id in list(ACTIVE_MANUAL_SESSIONS.keys()):
            try:
                await SessionService.close_manual_takeover(acc_id)
            except Exception:
                pass
    except Exception:
        pass
    try:
        from app.services.video_checker_service import ACTIVE_CHECKER_MANUAL_SESSIONS, VideoCheckerService
        for cid in list(ACTIVE_CHECKER_MANUAL_SESSIONS.keys()):
            try:
                await VideoCheckerService.save_and_close_manual_browser(cid)
            except Exception:
                pass
    except Exception:
        pass
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    lifespan=lifespan,
)

# CORS Middleware for Next.js Frontend (chặn "*" khi allow_credentials=True)
_raw_origins = [o.strip() for o in (settings.ALLOWED_ORIGINS or "").split(",") if o.strip()]
_allowed_origins = [o for o in _raw_origins if o != "*"]
if not _allowed_origins:
    _allowed_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key", "Authorization", "Accept"],
)

_NO_STORE_SUFFIXES = (
    "/accounts/vault",
    "/accounts/export",
    "/handover",
    "/export-zip",
    "/proxies/export-raw-list",
    "/system/backup",
)


def _apply_security_headers(response, path: str) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if any(path.endswith(s) or s in path for s in _NO_STORE_SUFFIXES):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"


@app.middleware("http")
async def security_and_optional_token_middleware(request, call_next):
    import secrets as _secrets
    from fastapi.responses import JSONResponse

    path = request.url.path
    expected_token = (settings.LOCAL_API_TOKEN or "").strip()
    protected = path.startswith("/api/v1/") or path in ("/docs", "/redoc", "/openapi.json")
    if expected_token and protected and request.method != "OPTIONS":
        # Chỉ chấp nhận X-API-Key ở HTTP header (không nhận query_params để tránh lộ vào access log/history)
        provided = (request.headers.get("x-api-key") or "").strip()
        if not provided or not _secrets.compare_digest(provided, expected_token):
            resp = JSONResponse(status_code=401, content={"detail": "Unauthorized: invalid or missing X-API-Key"})
            _apply_security_headers(resp, path)
            return resp

    response = await call_next(request)
    _apply_security_headers(response, path)
    return response


# Mount API routers
app.include_router(accounts_router, prefix="/api/v1")
app.include_router(proxies_router, prefix="/api/v1")
app.include_router(niches_router, prefix="/api/v1")
app.include_router(videos_router, prefix="/api/v1")
app.include_router(system_router, prefix="/api/v1")
app.include_router(settings_router, prefix="/api/v1")
app.include_router(antidetect_router, prefix="/api/v1")
app.include_router(scheduler_router, prefix="/api/v1")
app.include_router(publish_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1")
app.include_router(checker_router, prefix="/api/v1")


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "app_name": settings.APP_NAME,
        "env": settings.APP_ENV,
        "dry_run": settings.DRY_RUN,
        "auth_required": bool((settings.LOCAL_API_TOKEN or "").strip()),
    }


# WebSocket Manager for Real-time Log Streaming to Frontend
_MAX_WS_CONNECTIONS = 20
_MAX_WS_MESSAGE_BYTES = 4096


class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> bool:
        if len(self.active_connections) >= _MAX_WS_CONNECTIONS:
            await websocket.close(code=1013)
            return False
        await websocket.accept()
        self.active_connections.append(websocket)
        return True

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        dead: list[WebSocket] = []
        for connection in list(self.active_connections):
            try:
                await connection.send_json(message)
            except Exception:
                dead.append(connection)
        for conn in dead:
            self.disconnect(conn)


ws_manager = ConnectionManager()


@app.websocket("/api/v1/ws")
async def websocket_endpoint(websocket: WebSocket):
    import secrets as _secrets

    origin = (websocket.headers.get("origin") or "").strip()
    if origin not in _allowed_origins:
        await websocket.close(code=1008)
        return
    expected_token = (settings.LOCAL_API_TOKEN or "").strip()
    if expected_token:
        provided = (websocket.headers.get("x-api-key") or "").strip()
        if not provided or not _secrets.compare_digest(provided, expected_token):
            await websocket.close(code=1008)
            return

    if not await ws_manager.connect(websocket):
        return
    try:
        while True:
            data = await websocket.receive_text()
            if len(data.encode("utf-8")) > _MAX_WS_MESSAGE_BYTES:
                await websocket.close(code=1009)
                return
            await websocket.send_json({"event": "pong", "data": data})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        ws_manager.disconnect(websocket)

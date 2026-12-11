import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from app.config import settings
from app.db import init_db
from app.dashboard import router as dashboard_router
from app.health import router as health_router, operational_monitor_loop
from app.discord_bot import bot
from app.scanner import scanner_loop
from app.security import is_same_origin_request, apply_security_headers

class _BelowErrorFilter(logging.Filter):
    def filter(self, record):
        return record.levelno < logging.ERROR


stdout_handler = logging.StreamHandler(sys.stdout)
stdout_handler.addFilter(_BelowErrorFilter())
stderr_handler = logging.StreamHandler(sys.stderr)
stderr_handler.setLevel(logging.ERROR)
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[stdout_handler, stderr_handler],
    force=True,
)
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    scanner_task = asyncio.create_task(scanner_loop(), name="steam-scanner")
    operations_task = asyncio.create_task(operational_monitor_loop(), name="operational-monitor")
    discord_task = None
    if settings.discord_token:
        discord_task = asyncio.create_task(bot.start(settings.discord_token), name="discord-bot")
    else:
        log.warning("DISCORD_TOKEN ausente: painel ativo, bot Discord desligado.")
    yield
    operations_task.cancel()
    try:
        await operations_task
    except asyncio.CancelledError:
        pass
    scanner_task.cancel()
    try:
        await scanner_task
    except asyncio.CancelledError:
        pass
    if discord_task:
        await bot.close()
        discord_task.cancel()
        try:
            await discord_task
        except BaseException:
            pass


app = FastAPI(title="Steam Deals Bot", version="2.0.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    same_site="strict",
    https_only=settings.cookie_secure,
    max_age=12 * 60 * 60,
    session_cookie="steam_deals_session",
)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list,
)


@app.middleware("http")
async def protect_state_changing_requests(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if not is_same_origin_request(
            request.headers.get("origin"), request.headers.get("referer"), request.headers.get("host")
        ):
            return JSONResponse({"error": "cross_origin_request_blocked"}, status_code=403)
    return await call_next(request)


app.include_router(dashboard_router)
app.include_router(health_router)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    return apply_security_headers(response)

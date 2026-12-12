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


async def _supervise_background_task(name: str, task_factory, initial_retry_seconds: float = 5.0):
    """Restart a long-lived service task after unexpected exit with bounded backoff."""
    retry_seconds = initial_retry_seconds
    while True:
        try:
            await task_factory()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Tarefa %s encerrou com erro; nova tentativa em %.1fs.", name, retry_seconds)
        else:
            log.error("Tarefa %s terminou inesperadamente; nova tentativa em %.1fs.", name, retry_seconds)
        await asyncio.sleep(retry_seconds)
        retry_seconds = min(retry_seconds * 2, 60.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    background_tasks = [
        asyncio.create_task(
            _supervise_background_task("steam-scanner", scanner_loop),
            name="steam-scanner-supervisor",
        ),
        asyncio.create_task(
            _supervise_background_task("operational-monitor", operational_monitor_loop),
            name="operational-monitor-supervisor",
        ),
    ]
    if settings.discord_token:
        background_tasks.append(asyncio.create_task(
            _supervise_background_task(
                "discord-bot", lambda: bot.start(settings.discord_token)
            ),
            name="discord-bot-supervisor",
        ))
    else:
        log.warning("DISCORD_TOKEN ausente: painel ativo, bot Discord desligado.")
    try:
        yield
    finally:
        # Stop supervisors before closing the Discord client so a normal
        # bot shutdown cannot be mistaken for an unexpected task exit.
        for task in background_tasks:
            task.cancel()
        if settings.discord_token:
            await bot.close()
        await asyncio.gather(*background_tasks, return_exceptions=True)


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

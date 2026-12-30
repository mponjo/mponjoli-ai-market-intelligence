"""FastAPI application factory."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.config import PROJECT_ROOT
from app.core.context import AppContext
from app.core.logging_setup import setup_logging
from app.services.monitor import LiveMonitor

log = logging.getLogger("app")
FRONTEND = PROJECT_ROOT / "frontend"
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "testserver"}


def create_app(ctx: AppContext | None = None, start_monitor: bool = True) -> FastAPI:
    setup_logging(to_file=start_monitor)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        c: AppContext = app.state.ctx
        import asyncio
        await asyncio.to_thread(c.market.provider.connect, True)
        if not c.market.provider.connected:
            log.warning("MT5 not connected at start-up: %s (will keep retrying)", c.market.provider.last_error)
        await asyncio.to_thread(c.resolve_watchlist)
        log.info("watchlist: %s", ", ".join(c.watchlist) or "(none resolved yet)")
        if start_monitor:
            c.monitor = LiveMonitor(c)
            c.monitor.start()
        log.info("dashboard ready at http://127.0.0.1:%s/", c.settings.port)
        yield
        if c.monitor:
            await c.monitor.stop()
        await asyncio.to_thread(c.market.provider.shutdown)

    app = FastAPI(title="MPONJOLI AI Market Intelligence", version="1.0.0", lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None)
    app.state.ctx = ctx or AppContext()

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # DNS-rebinding protection: only accept requests addressed to this machine.
        host = (request.headers.get("host") or "").split(":")[0].strip("[]").lower()
        if host not in ALLOWED_HOSTS and host != "::1":
            return PlainTextResponse("Forbidden host", status_code=403)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
        return resp

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse({"detail": f"Internal error: {type(exc).__name__}: {exc}"}, status_code=500)

    app.include_router(router)
    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(FRONTEND / "index.html")

    return app

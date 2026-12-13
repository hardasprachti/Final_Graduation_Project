import logging
from contextlib import asynccontextmanager
from urllib.parse import unquote_plus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import NoResultFound
from starlette.formparsers import MultiPartParser

from backend.api import (
    auth,
    routes_actions,
    routes_explainers,
    routes_queue,
    routes_runs,
    routes_sources,
    routes_weekly,
)
from backend.safety.logfilter import PiiLogFilter
from backend.safety.pii import scrub
from backend.settings import ROOT

MAX_UPLOAD_REQUEST = routes_weekly.MAX_UPLOAD + 64 * 1024  # the file and its multipart framing
# Uploads stay in memory: a reviews file holds names and personal numbers until it is scrubbed.
MultiPartParser.spool_max_size = MAX_UPLOAD_REQUEST


def protect_logs() -> None:
    """Scrub every handler. Access logs are off: they would record query strings."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("uvicorn.access").disabled = True
    loggers = [logging.getLogger(), *map(logging.getLogger, list(logging.root.manager.loggerDict))]
    handlers = [h for logger in loggers for h in logger.handlers] + [logging.lastResort]
    for handler in handlers:
        if not any(isinstance(f, PiiLogFilter) for f in handler.filters):
            handler.addFilter(PiiLogFilter())


@asynccontextmanager
async def _lifespan(app: FastAPI):
    protect_logs()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Groww Support and Feedback Loop",
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.failures = {}

    @app.middleware("http")
    async def bounded_uploads(request: Request, call_next):
        if request.headers.get("content-type", "").lower().startswith("multipart/"):
            length = request.headers.get("content-length", "")
            if not length.isdigit() or int(length) > MAX_UPLOAD_REQUEST:
                return JSONResponse({"detail": "uploads are limited to 10 MB"}, status_code=413)
        return await call_next(request)

    @app.middleware("http")
    async def no_pii_in_urls(request: Request, call_next):
        if scrub(unquote_plus(request.url.query)).findings:
            return JSONResponse({"detail": "do not put personal data in the address"}, status_code=400)
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        # The default handler echoes the input back; report only where and why.
        detail = [
            {"loc": [str(scrub(str(part)).text) for part in e["loc"]], "msg": str(scrub(e["msg"]).text)}
            for e in error.errors()
        ]
        return JSONResponse({"detail": detail}, status_code=422)

    @app.exception_handler(NoResultFound)
    async def missing(request: Request, error: NoResultFound):
        return JSONResponse({"detail": "not found"}, status_code=404)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    for module in (
        auth,
        routes_queue,
        routes_weekly,
        routes_sources,
        routes_actions,
        routes_explainers,
        routes_runs,
    ):
        app.include_router(module.router)

    frontend = ROOT / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


app = create_app()

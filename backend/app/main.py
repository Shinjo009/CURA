import logging
import time
from contextlib import asynccontextmanager
import uuid
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.api.routes.chat import compat_router as chat_compat_router
from app.core.config import settings
from app.core.metrics import HTTP_LATENCY, HTTP_REQUESTS
from app.core.request_controls import request_controls
from app.core.metrics import render as render_metrics
from app.core.errors import CuraError, cura_error_handler, http_error_handler
from app.core.invariants import assert_production_config, assert_safe_auth_health_pairing
from app.core.logging import configure_logging
from app.db.session import init_db
from fastapi import HTTPException

configure_logging()
assert_safe_auth_health_pairing(settings)
assert_production_config(settings)
init_db()
try:
    from app.documents.jobs import drain_pending_document_jobs

    if not settings.document_workers_external():
        drain_pending_document_jobs()
except Exception:
    logging.getLogger("cura").warning("pending_document_job_drain_failed")

def client_ip(request: Request) -> str:
    """Client address; X-Forwarded-For is honoured only when TRUST_PROXY_HEADERS is set."""
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


@asynccontextmanager
async def lifespan(_app):
    # Chat handlers are sync and wait on Jev and the model in a worker thread. Size the
    # pool deliberately instead of relying on the ~40 thread default (plan 5.3).
    import anyio.to_thread

    anyio.to_thread.current_default_thread_limiter().total_tokens = max(8, int(settings.worker_threads))
    yield


_docs_enabled = settings.is_development
app = FastAPI(
    title="Cura",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router)
app.include_router(chat_compat_router)
app.add_exception_handler(CuraError, cura_error_handler)
app.add_exception_handler(HTTPException, http_error_handler)


@app.exception_handler(Exception)
async def unhandled_error(_request: Request, exc: Exception):
    if isinstance(exc, CuraError):
        return await cura_error_handler(_request, exc)
    logging.getLogger("cura").exception("unhandled")
    from fastapi.responses import JSONResponse

    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "Something went wrong. Please try again.",
                "details": {},
            }
        },
    )


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    started = time.perf_counter()
    request.state.request_id = request.headers.get("X-Request-Id") or str(uuid.uuid4())
    if request.url.path.startswith(("/api/", "/cura/")):
        try:
            request_controls.check_ip_limit(client_ip(request))
        except CuraError as exc:
            return await cura_error_handler(request, exc)
        cookie = (request.cookies.get("cura_session") or "").strip()
        bearer = request.headers.get("Authorization", "").lower().startswith("bearer ")
        if cookie and not bearer and request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = (request.headers.get("Origin") or "").strip()
            allowed = {o.strip() for o in settings.cors_origins.split(",") if o.strip()}
            if not origin or origin not in allowed:
                from app.core.errors import ForbiddenError

                return await cura_error_handler(request, ForbiddenError("Cross-site session requests are not allowed"))
    try:
        response = await call_next(request)
    except Exception:
        logging.getLogger("cura").exception(
            "request_failed request_id=%s method=%s path=%s",
            request.state.request_id,
            request.method,
            request.url.path,
        )
        raise
    response.headers["X-Request-Id"] = request.state.request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    route = getattr(request.scope.get("route"), "path", "unmatched")
    HTTP_REQUESTS.labels(request.method, route, str(response.status_code)).inc()
    HTTP_LATENCY.labels(request.method, route).observe(time.perf_counter() - started)
    logging.getLogger("cura").info(
        "request request_id=%s method=%s path=%s status=%s latency_ms=%s",
        request.state.request_id,
        request.method,
        request.url.path,
        response.status_code,
        int((time.perf_counter() - started) * 1000),
    )
    return response


@app.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    from fastapi.responses import Response

    token = (settings.metrics_token or "").strip()
    if not settings.is_development and not token:
        return Response(status_code=401)
    if token and request.headers.get("Authorization", "") != f"Bearer {token}":
        return Response(status_code=401)
    body, content_type = render_metrics()
    return Response(content=body, media_type=content_type)


def _health_payload(*, ready: bool = False) -> dict:
    if not settings.is_development:
        return {"status": "ok"}
    from integrations.supershyft.db import probe_supershyft

    ss = probe_supershyft()
    body = {
        "status": "ok",
        "supershyft_db_configured": ss.configured,
        "supershyft": ss.public_dict(),
        "cura_db": "sqlite" if settings.cura_database_is_sqlite() else "external",
    }
    if ready:
        body.update(
            {
                "health_provider": settings.health_provider,
                "llm_enabled": settings.enable_llm,
                "jev_enabled": settings.jev_enabled,
            }
        )
    return body


@app.get("/health")
def health():
    return _health_payload()


@app.get("/health/live")
def health_live():
    return {"status": "ok"}


@app.get("/health/ready")
def health_ready():
    return _health_payload(ready=True)

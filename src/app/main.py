import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from app.api.auth import router as auth_router
from app.api.jobs import router as jobs_router
from app.api.library import router as library_router
from app.api.pdf import router as pdf_router
from app.api.sections import router as sections_router
from app.api.setlists import router as setlists_router
from app.models import setlist as _setlist_models  # noqa: F401
from app.api.routes import router
from app.core.config import settings
from app.core.database import engine, ensure_schema, get_db
from app.core.observability import (
    configure_logging,
    correlation,
    get_logger,
    health_snapshot,
)
from app.models import Track  # noqa: F401
from app.worker.celery_app import celery_app

# Logging JSON estruturado (issue #26), uma vez na subida do processo.
configure_logging()
logger = get_logger("api")


class RequestIdMiddleware:
    """Middleware ASGI puro: request_id por request + log de acesso.

    ASGI puro (não BaseHTTPMiddleware) para o contextvar de correlação
    valer de verdade dentro dos endpoints. Reaproveita o header
    ``X-Request-Id`` do cliente quando presente; devolve o id na resposta
    para cruzar com o log. O log de acesso leva método, caminho (sem query
    string, que pode carregar token), status e duração.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        request_id = headers.get(b"x-request-id", b"").decode("latin-1") or uuid.uuid4().hex
        status_code: int | None = None

        async def send_with_request_id(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                message.setdefault("headers", []).append(
                    (b"x-request-id", request_id.encode("latin-1"))
                )
            await send(message)

        started = time.monotonic()
        with correlation(request_id=request_id):
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception:
                logger.exception(
                    "request falhou",
                    extra={
                        "method": scope.get("method"),
                        "path": scope.get("path"),
                        "duration_ms": round((time.monotonic() - started) * 1000, 1),
                    },
                )
                raise
            logger.info(
                "request",
                extra={
                    "method": scope.get("method"),
                    "path": scope.get("path"),
                    "status_code": status_code,
                    "duration_ms": round((time.monotonic() - started) * 1000, 1),
                },
            )


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_schema()
    logger.info("api pronta")
    yield


app = FastAPI(title="TabFlow MIR Pipeline", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    https_only=settings.session_https_only,
)
# Último add_middleware = mais externo: request_id cobre também a sessão.
app.add_middleware(RequestIdMiddleware)
app.include_router(router, prefix="/api")
app.include_router(jobs_router, prefix="/api", tags=["jobs"])
app.include_router(library_router, prefix="/api")
app.include_router(setlists_router, prefix="/api")
app.include_router(sections_router, prefix="/api")
app.include_router(pdf_router, prefix="/api")
app.include_router(auth_router, prefix="/api/auth", tags=["auth"])


@app.get("/health", include_in_schema=False)
def health(db: Session = Depends(get_db)) -> JSONResponse:
    """Health detalhado (#26): banco, broker, fila, última falha, métricas.

    503 só quando o banco está fora (``down``); broker sem worker é
    ``degraded`` com 200, para o monitor não derrubar a API à toa.
    """
    snapshot = health_snapshot(db, celery_app)
    status_code = 503 if snapshot["status"] == "down" else 200
    return JSONResponse(snapshot, status_code=status_code)


STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

import re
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
from app.core.access_control import (
    AccessControlMiddleware,
    CloudflareAccessValidator,
)
from app.core.config import settings
from app.core.database import engine, ensure_schema, get_db
from app.core.rate_limit import RateLimitMiddleware
from app.core.observability import (
    configure_logging,
    correlation,
    get_logger,
    health_snapshot,
    record_http_request,
)
from app.models import Track  # noqa: F401
from app.worker.celery_app import celery_app

# Logging JSON estruturado (issue #26), uma vez na subida do processo.
configure_logging()
logger = get_logger("api")


_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")

# CSP compatível com o HTML atual (script/style inline em index.html):
# 'unsafe-inline' só para script/style da própria origem; todo o resto
# fechado em 'self', sem object/embed, sem frame de terceiros.
_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
# Swagger UI (/docs, /redoc) carrega assets do jsDelivr; CSP própria só
# nessas rotas para não quebrar a documentação interativa local.
_DOCS_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)
_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


class SecurityHeadersMiddleware:
    """Headers de segurança em toda resposta HTTP (ASGI puro).

    Não sobrescreve header que o endpoint já definiu. ``Cache-Control:
    no-store`` em ``/api`` e ``/health``: resposta de API/health não pode
    ficar em cache de navegador/proxy (carrega estado e URLs do Google).
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {name.lower() for name, _ in headers}
                csp = (
                    _DOCS_CONTENT_SECURITY_POLICY
                    if path.startswith(_DOCS_PATHS)
                    else _CONTENT_SECURITY_POLICY
                )
                additions = [
                    (b"content-security-policy", csp.encode("latin-1")),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (
                        b"permissions-policy",
                        b"camera=(), microphone=(), geolocation=(), payment=()",
                    ),
                ]
                if path.startswith("/api") or path == "/health":
                    additions.append((b"cache-control", b"no-store"))
                for name, value in additions:
                    if name not in present:
                        headers.append((name, value))
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _route_template(scope) -> str | None:
    """Template completo da rota casada, com o prefixo do router.

    ``scope["route"].path`` vem sem o prefixo de inclusão (``/tracks/...``
    em vez de ``/api/tracks/...``); o prefixo é recuperado alinhando os
    segmentos do template ao fim do caminho real — os segmentos que
    sobram na frente são o prefixo estático. Nunca devolve caminho cru:
    se o alinhamento não fechar, devolve o template como veio."""
    route = scope.get("route")
    template = getattr(route, "path", None)
    if not template:
        return None
    path_segments = [seg for seg in (scope.get("path") or "").split("/") if seg]
    template_segments = [seg for seg in template.split("/") if seg]
    if len(path_segments) <= len(template_segments):
        return template
    tail = path_segments[-len(template_segments):] if template_segments else []
    for real, templ in zip(tail, template_segments):
        if not templ.startswith("{") and real != templ:
            return template
    prefix = path_segments[: len(path_segments) - len(template_segments)]
    return "/" + "/".join(prefix + template_segments)


class RequestIdMiddleware:
    """Middleware ASGI puro: request_id por request + evento RED.

    ASGI puro (não BaseHTTPMiddleware) para o contextvar de correlação
    valer de verdade dentro dos endpoints. Reaproveita o header
    ``X-Request-Id`` do cliente quando presente; devolve o id na resposta
    para cruzar com o log. Um único evento largo por requisição
    (``event=http_request``, issue #74): método, **rota-template** (nunca
    o caminho cru, que carrega id e pode carregar dado), status e
    duração — os mesmos rótulos alimentam as métricas RED. Query string
    e payload nunca entram no log.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        # X-Request-Id do cliente só é reaproveitado se for curto e sem
        # caracteres de controle/espaço (vai para log e header de resposta);
        # qualquer outra coisa é substituída por um id gerado aqui.
        candidate = headers.get(b"x-request-id", b"").decode("latin-1")
        request_id = (
            candidate
            if _REQUEST_ID_PATTERN.fullmatch(candidate)
            else uuid.uuid4().hex
        )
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
            error: Exception | None = None
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception as exc:
                error = exc
                if status_code is None:
                    status_code = 500
                raise
            finally:
                duration = time.monotonic() - started
                # Rota-template que o FastAPI casou (scope["route"]); sem
                # casamento (404/static) vira "unmatched" nas métricas.
                route = _route_template(scope)
                method, safe_route = record_http_request(
                    scope.get("method"), route, status_code, duration
                )
                extra = {
                    "event": "http_request",
                    "method": method,
                    "route": safe_route,
                    "status_code": status_code,
                    "duration_ms": round(duration * 1000, 1),
                }
                if error is not None:
                    extra["error_category"] = type(error).__name__
                    logger.error(
                        "request falhou",
                        extra=extra,
                        exc_info=(type(error), error, error.__traceback__),
                    )
                else:
                    logger.info("request", extra=extra)


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_schema()
    logger.info("api pronta")
    yield


# /docs, /redoc e /openapi.json só com DOCS_ENABLED=true (#64): a
# documentação interativa não fica exposta por padrão; quando ligada
# atrás do Access, o JWT protege essas rotas como qualquer outra.
app = FastAPI(
    title="TabFlow MIR Pipeline",
    lifespan=lifespan,
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url="/redoc" if settings.docs_enabled else None,
    openapi_url="/openapi.json" if settings.docs_enabled else None,
)
# Rate limit (#65) é o middleware mais interno: a resposta 429 ainda
# passa pelos headers de segurança e pelo request-id, que são externos.
app.add_middleware(
    RateLimitMiddleware,
    mutating_limit=settings.rate_limit_mutating_per_window,
    expensive_limit=settings.rate_limit_expensive_per_window,
    window_seconds=settings.rate_limit_window_seconds,
)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    https_only=settings.session_https_only,
    same_site="lax",
)
# Controle de acesso na origem (#64): TrustedHost + CSRF sempre; JWT
# do Cloudflare Access em toda rota quando configurado. Fica dentro
# dos headers de segurança (recusa também sai com headers) e fora da
# sessão/rate limit (recusa não consome cota nem cria sessão).
app.add_middleware(
    AccessControlMiddleware,
    trusted_hosts=settings.trusted_host_list,
    allowed_origins=settings.allowed_origin_list,
    validator=(
        CloudflareAccessValidator(
            team_domain=settings.cf_access_team_domain,
            audience=settings.cf_access_aud,
            allowed_emails=settings.cf_access_allowed_email_list,
        )
        if settings.access_auth_enabled
        else None
    ),
)
app.add_middleware(SecurityHeadersMiddleware)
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

"""Observabilidade do tab-flow (issue #26): logs JSON, métricas e health.

Três peças, só stdlib, sem serviço externo:

1. **Logging estruturado JSON** com correlação por ``contextvars``
   (``track_id``/``task_id``/``request_id``), campos extras por
   **allowlist** (issue #74: só campo conhecido sai; extra desconhecido —
   token, payload, query string, dado pessoal — é descartado, não apenas
   redigido) e redação de segredos reaproveitando
   ``app.core.errors.redact_sensitive`` como defesa em profundidade —
   token que escapar numa mensagem de log sai como ``[redigido]``, igual
   ao detalhe de erro. Valores são sanitizados contra log injection
   (caracteres de controle viram espaço) e truncados.
2. **Métricas em memória**: contadores por etapa/status, durações
   (contagem, soma, máximo) por etapa e o evento RED da API (requisições
   por método/rota-template/classe de status + duração por rota).
   Decisão registrada na issue #74: métrica em memória, zerando no
   restart, é aceita para o uso pessoal em processo único; o que é
   compartilhado (fila, última falha) vem do banco no ``/health``.
   Persistir só volta à mesa se houver réplicas/deploy multi-processo
   (#25/#75). Escala pessoal: um dict com lock basta; o snapshot entra
   no ``/health``. Métrica é por processo — API e worker têm as suas.
3. **``health_snapshot(db, celery)``** para o endpoint ``/health``
   detalhado: banco responde?, broker responde?, quantas músicas por
   status, qual foi a última falha. Nunca levanta exceção: cada checagem
   degrada para ``ok: False`` com o motivo redigido.

Uso típico::

    # main.py / celery_app.py, uma vez na subida do processo
    configure_logging()

    # worker, por música
    with correlation(track_id=track.id, task_id=self.request.id):
        with stage_timer("separacao"):
            ...
        record_status(track.status)

    # GET /health
    return health_snapshot(db, celery_app)
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import re
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from typing import Any, Iterator

from app.core.errors import redact_sensitive as _redact_base

# A redação da #13 cobre user:pass@host, mas não :pass@host (Redis sem
# usuário) — padrão comum justamente no erro de broker do health.
_EMPTY_USER_CREDENTIAL = re.compile(r"(://):[^/@\s'\"]+@")


def redact_sensitive(text: str, max_chars: int = 2000) -> str:
    """Redação da #13 + credencial de URL sem usuário (``redis://:senha@``)."""
    return _redact_base(_EMPTY_USER_CREDENTIAL.sub(r"\1[redigido]@", text), max_chars)

# --------------------------------------------------------------------------
# Correlação (contextvars: funciona em thread do Celery e em request async)
# --------------------------------------------------------------------------

_track_id: contextvars.ContextVar[Any] = contextvars.ContextVar("track_id", default=None)
_task_id: contextvars.ContextVar[Any] = contextvars.ContextVar("task_id", default=None)
_request_id: contextvars.ContextVar[Any] = contextvars.ContextVar("request_id", default=None)

_CORRELATION_VARS = {
    "track_id": _track_id,
    "task_id": _task_id,
    "request_id": _request_id,
}


@contextlib.contextmanager
def correlation(
    *,
    track_id: Any = None,
    task_id: Any = None,
    request_id: Any = None,
) -> Iterator[None]:
    """Fixa os ids de correlação no contexto atual e restaura ao sair.

    Só os ids passados são alterados; os demais mantêm o valor de fora
    (ex.: worker fixa track/task, e um request_id externo continua valendo).
    """
    tokens = []
    for name, value in (
        ("track_id", track_id),
        ("task_id", task_id),
        ("request_id", request_id),
    ):
        if value is not None:
            tokens.append((_CORRELATION_VARS[name], _CORRELATION_VARS[name].set(value)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def current_correlation() -> dict[str, Any]:
    """Ids de correlação vigentes (só os definidos)."""
    return {
        name: var.get() for name, var in _CORRELATION_VARS.items() if var.get() is not None
    }


class CorrelationFilter(logging.Filter):
    """Injeta track_id/task_id/request_id do contexto em cada LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        for name, var in _CORRELATION_VARS.items():
            if not hasattr(record, name):
                setattr(record, name, var.get())
        return True


class RedactionFilter(logging.Filter):
    """Redige segredos da mensagem já formatada, antes de qualquer handler.

    Roda sobre ``record.getMessage()`` e substitui msg/args pelo texto
    redigido, então vale para qualquer formatter (JSON ou texto) e também
    para o traceback anexado via ``exc_info``.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = redact_sensitive(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        if record.exc_text:
            record.exc_text = redact_sensitive(record.exc_text)
        return True


# --------------------------------------------------------------------------
# Formatter JSON
# --------------------------------------------------------------------------

# Allowlist de campos extras de log (issue #74, padrão OWASP): só campo
# conhecido sai. Extra fora da lista — token, payload, query string, dado
# pessoal, caminho cru com id — é descartado inteiro, sem depender de a
# redação reconhecer o padrão. Campo novo entra aqui de propósito, com
# teste; nunca "só passar no extra" achando que vai aparecer.
ALLOWED_LOG_FIELDS = frozenset(
    {
        "event",
        "method",
        "route",
        "status_code",
        "duration_ms",
        "stage",
        "attempt",
        "from_step",
        "status",
        "outcome",
        "error_category",
        # Categoria de recusa de segurança (#64): código fixo do
        # middleware (untrusted_host, csrf_*, access_*), nunca o
        # host/origin/e-mail/token que causou a recusa.
        "reason",
    }
)

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_MAX_FIELD_CHARS = 200


def _sanitize_text(value: str, max_chars: int = _MAX_FIELD_CHARS) -> str:
    """Texto seguro para uma linha de log: sem caracteres de controle
    (log injection não forja linha nem campo), redigido e truncado."""
    return redact_sensitive(_CONTROL_CHARS.sub(" ", value), max_chars)


def _sanitize_field(value: Any) -> Any:
    """Valor de campo allowlistado: só escalar; string sanitizada.

    Dict/list/objeto são descartados (retorna ``None`` como sentinela de
    descarte via ``_DROP``) — estrutura aninhada é onde payload vaza."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return _sanitize_text(value)
    return _DROP


class _Drop:
    pass


_DROP = _Drop()


class JsonFormatter(logging.Formatter):
    """Uma linha JSON por registro: ts, level, logger, msg, correlação, extras.

    Extras passados via ``logger.info(..., extra={...})`` só entram se
    estiverem em ``ALLOWED_LOG_FIELDS`` e forem escalares (issue #74);
    o resto é descartado. A mensagem e o traceback passam por
    ``redact_sensitive`` aqui também — defesa em profundidade além do
    ``RedactionFilter``.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": _sanitize_text(record.levelname, 20),
            "logger": _sanitize_text(record.name, 100),
            "msg": _sanitize_text(record.getMessage(), 2000),
        }
        for name in _CORRELATION_VARS:
            value = getattr(record, name, None)
            if value is not None:
                sanitized = _sanitize_field(value)
                if sanitized is not _DROP:
                    payload[name] = sanitized
        for key in ALLOWED_LOG_FIELDS:
            if key in record.__dict__:
                sanitized = _sanitize_field(record.__dict__[key])
                if sanitized is not _DROP:
                    payload[key] = sanitized
        if record.exc_info and record.exc_info[0] is not None:
            # Só frames + categoria do erro: a mensagem da exceção pode
            # carregar parâmetro de SQL, payload ou dado pessoal — a
            # redação por padrão não garante pegar tudo (issue #74).
            frames = traceback.extract_tb(record.exc_info[2])
            lines = [
                f"{frame.filename}:{frame.lineno} in {frame.name}"
                for frame in frames
            ]
            lines.append(record.exc_info[0].__name__)
            payload["exc"] = _sanitize_text("\n".join(lines), 4000)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str | int | None = None, stream: Any = None) -> logging.Logger:
    """Configura o logger raiz ``tabflow`` com JSON em stdout. Idempotente.

    Nível por ``LOG_LEVEL`` (default INFO). Chamar uma vez na subida da API
    e do worker; chamadas repetidas não duplicam handler.
    """
    logger = logging.getLogger("tabflow")
    if level is None:
        level = os.environ.get("LOG_LEVEL", "INFO")
    logger.setLevel(level)
    logger.propagate = False
    if not any(getattr(h, "_tabflow_json", False) for h in logger.handlers):
        handler = logging.StreamHandler(stream or sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler.addFilter(CorrelationFilter())
        handler.addFilter(RedactionFilter())
        handler._tabflow_json = True  # type: ignore[attr-defined]
        logger.addHandler(handler)
    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    """Logger filho de ``tabflow`` (herda handler/formato/correlação)."""
    return logging.getLogger(f"tabflow.{name}" if name else "tabflow")


# --------------------------------------------------------------------------
# Métricas em memória (por processo)
# --------------------------------------------------------------------------

class Metrics:
    """Contadores e durações simples, seguros entre threads.

    - ``increment(name, **labels)``: contador com rótulos (etapa/status).
    - ``observe_duration(stage, seconds)``: contagem/soma/máximo por etapa.
    - ``observe_http_duration(method, route, seconds)``: idem por rota (RED).
    - ``snapshot()``: dict pronto para JSON (média calculada).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, int] = {}
        self._durations: dict[str, dict[str, float]] = {}
        self._http_durations: dict[str, dict[str, float]] = {}
        self._started_at = time.monotonic()

    @staticmethod
    def _key(name: str, labels: dict[str, Any]) -> str:
        if not labels:
            return name
        suffix = ",".join(f"{k}={labels[k]}" for k in sorted(labels))
        return f"{name}{{{suffix}}}"

    def increment(self, name: str, amount: int = 1, **labels: Any) -> None:
        key = self._key(name, labels)
        with self._lock:
            self._counters[key] = self._counters.get(key, 0) + amount

    @staticmethod
    def _observe(bucket: dict, key: str, seconds: float) -> None:
        entry = bucket.setdefault(
            key, {"count": 0, "total_seconds": 0.0, "max_seconds": 0.0}
        )
        entry["count"] += 1
        entry["total_seconds"] += seconds
        entry["max_seconds"] = max(entry["max_seconds"], seconds)

    def observe_duration(self, stage: str, seconds: float) -> None:
        with self._lock:
            self._observe(self._durations, stage, seconds)

    def observe_http_duration(self, method: str, route: str, seconds: float) -> None:
        with self._lock:
            self._observe(self._http_durations, f"{method} {route}", seconds)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            def summarize(bucket: dict) -> dict:
                return {
                    key: {
                        "count": int(e["count"]),
                        "avg_seconds": round(e["total_seconds"] / e["count"], 3)
                        if e["count"]
                        else 0.0,
                        "max_seconds": round(e["max_seconds"], 3),
                    }
                    for key, e in sorted(bucket.items())
                }

            return {
                "uptime_seconds": round(time.monotonic() - self._started_at, 1),
                "counters": dict(sorted(self._counters.items())),
                "stage_durations": summarize(self._durations),
                "http_durations": summarize(self._http_durations),
            }

    def reset(self) -> None:
        """Zera tudo (testes; não usar em produção)."""
        with self._lock:
            self._counters.clear()
            self._durations.clear()
            self._http_durations.clear()
            self._started_at = time.monotonic()


metrics = Metrics()


def record_status(status: Any) -> None:
    """Conta uma música que chegou a ``status`` (enum ou string)."""
    metrics.increment("tracks_by_status", status=getattr(status, "value", status))


def record_failure(stage: Any) -> None:
    """Conta uma falha por etapa (alimenta o alerta de falha repetida)."""
    metrics.increment("track_failures", stage=getattr(stage, "value", stage))


_HTTP_METHODS = frozenset(
    {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
)


def _safe_route(route: Any) -> str:
    """Rota-template segura para métrica/log: sem query, sem controle.

    Caminho cru (com id/query) nunca entra — cardinalidade e vazamento.
    Qualquer coisa fora do formato de template vira ``unmatched``."""
    if not isinstance(route, str):
        return "unmatched"
    if not route.startswith("/") or "?" in route or _CONTROL_CHARS.search(route):
        return "unmatched"
    return route[:_MAX_FIELD_CHARS]


def record_http_request(
    method: Any, route: Any, status_code: Any, duration_seconds: float
) -> tuple[str, str]:
    """RED da API (issue #74): taxa/erros/duração por método+rota-template.

    Retorna ``(method, route)`` já normalizados para o evento de log usar
    exatamente os mesmos rótulos da métrica."""
    safe_method = method if method in _HTTP_METHODS else "OTHER"
    safe_route = _safe_route(route)
    if isinstance(status_code, int) and 100 <= status_code <= 599:
        status_class = f"{status_code // 100}xx"
    else:
        status_class = "error"
    metrics.increment(
        "http_requests", method=safe_method, route=safe_route,
        status_class=status_class,
    )
    metrics.observe_http_duration(safe_method, safe_route, duration_seconds)
    return safe_method, safe_route


@contextlib.contextmanager
def stage_timer(stage: str) -> Iterator[None]:
    """Mede a etapa, registra a duração e emite um evento largo por etapa
    (issue #74): ``event=stage``, etapa, desfecho, duração e, na falha, só
    a categoria do erro (classe) — mensagem/traceback ficam no log de erro
    de quem chamou, sem duplicar dado."""
    started = time.monotonic()
    error_category = None
    try:
        yield
    except BaseException as exc:
        error_category = type(exc).__name__
        raise
    finally:
        duration = time.monotonic() - started
        metrics.observe_duration(stage, duration)
        extra: dict[str, Any] = {
            "event": "stage",
            "stage": stage,
            "outcome": "error" if error_category else "ok",
            "duration_ms": round(duration * 1000, 1),
        }
        if error_category:
            extra["error_category"] = error_category
        get_logger("stage").info("etapa", extra=extra)


# --------------------------------------------------------------------------
# Health detalhado
# --------------------------------------------------------------------------

def _check_database(db: Any) -> dict[str, Any]:
    try:
        from sqlalchemy import text

        db.execute(text("SELECT 1"))
        return {"ok": True}
    except Exception as exc:  # health nunca levanta
        return {"ok": False, "error": redact_sensitive(f"{type(exc).__name__}: {exc}", 300)}


def _check_broker(celery_app: Any, timeout: float) -> dict[str, Any]:
    """Ping nos workers via control; sem worker respondendo = degradado.

    Broker fora do ar e worker parado são problemas diferentes, mas para o
    uso pessoal os dois significam "a fila não anda" — o detalhe distingue.
    """
    if celery_app is None:
        return {"ok": False, "error": "celery não configurado"}
    try:
        replies = celery_app.control.inspect(timeout=timeout).ping() or {}
        workers = sorted(replies)
        return {"ok": bool(workers), "workers": workers}
    except Exception as exc:
        return {"ok": False, "error": redact_sensitive(f"{type(exc).__name__}: {exc}", 300)}


def _queue_and_last_failure(db: Any, track_model: Any) -> tuple[dict[str, int], dict | None]:
    from sqlalchemy import func, select

    status_col = track_model.status
    rows = db.execute(
        select(status_col, func.count()).group_by(status_col)
    ).all()
    queue = {
        str(getattr(status, "value", status)): int(count) for status, count in rows
    }

    last_failure = None
    failed = db.execute(
        select(track_model)
        .where(status_col == "FAILED")
        .order_by(track_model.updated_at.desc())
        .limit(1)
    ).scalars().first()
    if failed is not None:
        updated = getattr(failed, "updated_at", None)
        last_failure = {
            "track_id": failed.id,
            # error_message já é a mensagem pública segura (#13).
            "error_message": failed.error_message,
            "at": updated.isoformat() if isinstance(updated, datetime) else updated,
        }
    return queue, last_failure


def health_snapshot(
    db: Any,
    celery_app: Any = None,
    *,
    track_model: Any = None,
    broker_timeout: float = 1.0,
) -> dict[str, Any]:
    """Snapshot para ``GET /health``: banco, broker, fila, última falha, métricas.

    ``status`` geral: ``ok`` (tudo responde), ``degraded`` (banco ok, broker
    sem worker) ou ``down`` (banco fora — aí nem fila dá para ler). Nunca
    levanta exceção; erro de checagem vira campo ``error`` redigido.
    """
    database = _check_database(db)
    broker = _check_broker(celery_app, broker_timeout)

    queue: dict[str, int] = {}
    last_failure = None
    queue_error = None
    if database["ok"]:
        try:
            if track_model is None:
                from app.models.track import Track as track_model  # type: ignore
            queue, last_failure = _queue_and_last_failure(db, track_model)
        except Exception as exc:
            queue_error = redact_sensitive(f"{type(exc).__name__}: {exc}", 300)

    if not database["ok"]:
        status = "down"
    elif not broker["ok"] or queue_error:
        status = "degraded"
    else:
        status = "ok"

    snapshot: dict[str, Any] = {
        "status": status,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "database": database,
        "broker": broker,
        "queue": queue,
        "last_failure": last_failure,
        "metrics": metrics.snapshot(),
    }
    if queue_error:
        snapshot["queue_error"] = queue_error
    return snapshot

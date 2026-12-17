"""Observabilidade do tab-flow (issue #26): logs JSON, métricas e health.

Três peças, só stdlib, sem serviço externo:

1. **Logging estruturado JSON** com correlação por ``contextvars``
   (``track_id``/``task_id``/``request_id``) e redação de segredos
   reaproveitando ``app.core.errors.redact_sensitive`` — token que escapar
   numa mensagem de log sai como ``[redigido]``, igual ao detalhe de erro.
2. **Métricas em memória**: contadores por etapa/status e durações
   (contagem, soma, máximo) por etapa. Escala pessoal: um dict com lock
   basta; o snapshot entra no ``/health``. Métrica é por processo — API e
   worker têm as suas; o que é compartilhado (fila, última falha) vem do
   banco no health.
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

# Atributos padrão do LogRecord que não são "extra" do chamador.
_RESERVED = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
}


_SENSITIVE_EXTRA_KEY = re.compile(
    r"token|secret|password|passwd|authorization|cookie|credential|api[_-]?key",
    re.IGNORECASE,
)


def _redact_extra(key: str, value: Any) -> Any:
    """Redige um extra de log: chave sensível some inteira; string passa
    pela redação de padrões; dict/list são tratados recursivamente."""
    if _SENSITIVE_EXTRA_KEY.search(key):
        return "[redigido]"
    if isinstance(value, str):
        return redact_sensitive(value)
    if isinstance(value, dict):
        return {k: _redact_extra(str(k), v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_extra(key, item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    """Uma linha JSON por registro: ts, level, logger, msg, correlação, extras.

    Extras passados via ``logger.info(..., extra={...})`` entram como campos
    próprios (valores não serializáveis viram ``repr``). A mensagem e o
    traceback passam por ``redact_sensitive`` aqui também — defesa em
    profundidade além do ``RedactionFilter``.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact_sensitive(record.getMessage()),
        }
        for name in _CORRELATION_VARS:
            value = getattr(record, name, None)
            if value is not None:
                payload[name] = (
                    redact_sensitive(value) if isinstance(value, str) else value
                )
        for key, value in record.__dict__.items():
            if (
                key not in _RESERVED
                and key not in _CORRELATION_VARS
                and key not in payload
                and not key.startswith("_")
            ):
                # Extra também é log: mesmo tratamento da mensagem.
                payload[key] = _redact_extra(key, value)
        if record.exc_info and record.exc_info[0] is not None:
            payload["exc"] = redact_sensitive(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, default=repr)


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
    - ``snapshot()``: dict pronto para JSON (média calculada).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, int] = {}
        self._durations: dict[str, dict[str, float]] = {}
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

    def observe_duration(self, stage: str, seconds: float) -> None:
        with self._lock:
            entry = self._durations.setdefault(
                stage, {"count": 0, "total_seconds": 0.0, "max_seconds": 0.0}
            )
            entry["count"] += 1
            entry["total_seconds"] += seconds
            entry["max_seconds"] = max(entry["max_seconds"], seconds)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            durations = {
                stage: {
                    "count": int(e["count"]),
                    "avg_seconds": round(e["total_seconds"] / e["count"], 3)
                    if e["count"]
                    else 0.0,
                    "max_seconds": round(e["max_seconds"], 3),
                }
                for stage, e in sorted(self._durations.items())
            }
            return {
                "uptime_seconds": round(time.monotonic() - self._started_at, 1),
                "counters": dict(sorted(self._counters.items())),
                "stage_durations": durations,
            }

    def reset(self) -> None:
        """Zera tudo (testes; não usar em produção)."""
        with self._lock:
            self._counters.clear()
            self._durations.clear()
            self._started_at = time.monotonic()


metrics = Metrics()


def record_status(status: Any) -> None:
    """Conta uma música que chegou a ``status`` (enum ou string)."""
    metrics.increment("tracks_by_status", status=getattr(status, "value", status))


def record_failure(stage: Any) -> None:
    """Conta uma falha por etapa (alimenta o alerta de falha repetida)."""
    metrics.increment("track_failures", stage=getattr(stage, "value", stage))


@contextlib.contextmanager
def stage_timer(stage: str) -> Iterator[None]:
    """Mede a duração da etapa e registra mesmo se ela falhar."""
    started = time.monotonic()
    try:
        yield
    finally:
        metrics.observe_duration(stage, time.monotonic() - started)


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

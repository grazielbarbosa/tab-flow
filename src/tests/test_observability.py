"""Testes da observabilidade (issue #26): logs JSON, métricas e health."""

import io
import json
import logging

import pytest

from app.core import observability as obs


@pytest.fixture(autouse=True)
def _reset_metrics():
    obs.metrics.reset()
    yield
    obs.metrics.reset()


def _capture_logger():
    stream = io.StringIO()
    logger = logging.getLogger("tabflow.test")
    logger.handlers.clear()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(obs.JsonFormatter())
    handler.addFilter(obs.CorrelationFilter())
    handler.addFilter(obs.RedactionFilter())
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    return logger, stream


# --- logs JSON + correlação + redação -------------------------------------


def test_log_json_com_correlacao_e_extra():
    logger, stream = _capture_logger()
    with obs.correlation(track_id=42, task_id="abc-123"):
        logger.info("etapa concluída", extra={"stage": "separacao"})
    payload = json.loads(stream.getvalue())
    assert payload["level"] == "INFO"
    assert payload["msg"] == "etapa concluída"
    assert payload["track_id"] == 42
    assert payload["task_id"] == "abc-123"
    assert payload["stage"] == "separacao"
    assert "ts" in payload and "request_id" not in payload


def test_correlacao_restaura_ao_sair_e_aninha():
    with obs.correlation(track_id=1):
        with obs.correlation(task_id="t"):
            assert obs.current_correlation() == {"track_id": 1, "task_id": "t"}
        assert obs.current_correlation() == {"track_id": 1}
    assert obs.current_correlation() == {}


def test_log_redige_token_na_mensagem_e_no_traceback():
    logger, stream = _capture_logger()
    logger.warning("GET https://x.test/?access_token=segredo123 falhou")
    try:
        raise RuntimeError("Bearer abcdefghij recusado")
    except RuntimeError:
        logger.exception("erro no upload")
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert "segredo123" not in lines[0]["msg"]
    assert "[redigido]" in lines[0]["msg"]
    assert "abcdefghij" not in lines[1]["exc"]


def test_configure_logging_idempotente():
    stream = io.StringIO()
    logger = obs.configure_logging(stream=stream)
    handlers = len(logger.handlers)
    obs.configure_logging(stream=stream)
    assert len(logger.handlers) == handlers


# --- métricas ---------------------------------------------------------------


def test_contadores_por_status_e_falha():
    obs.record_status("COMPLETED")
    obs.record_status("COMPLETED")
    obs.record_failure("SEPARATING")
    counters = obs.metrics.snapshot()["counters"]
    assert counters["tracks_by_status{status=COMPLETED}"] == 2
    assert counters["track_failures{stage=SEPARATING}"] == 1


def test_stage_timer_registra_duracao_mesmo_com_erro():
    with obs.stage_timer("download"):
        pass
    with pytest.raises(ValueError):
        with obs.stage_timer("download"):
            raise ValueError("boom")
    durations = obs.metrics.snapshot()["stage_durations"]["download"]
    assert durations["count"] == 2
    assert durations["avg_seconds"] >= 0
    assert durations["max_seconds"] >= durations["avg_seconds"]


# --- health -----------------------------------------------------------------


class _FakeResult:
    def __init__(self, rows=(), first=None):
        self._rows = rows
        self._first = first

    def all(self):
        return self._rows

    def scalars(self):
        return self

    def first(self):
        return self._first


class _FakeDb:
    """Simula as três consultas do health: SELECT 1, contagem, última falha."""

    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = 0

    def execute(self, statement):
        if self.fail:
            raise RuntimeError("banco fora token=segredo")
        self.calls += 1
        if self.calls == 1:
            return _FakeResult()
        if self.calls == 2:
            return _FakeResult(rows=[("PENDING", 2), ("COMPLETED", 5), ("FAILED", 1)])
        failed = type(
            "T",
            (),
            {"id": 7, "error_message": "Falha ao separar.", "updated_at": None},
        )()
        return _FakeResult(first=failed)


class _FakeTrack:
    status = "status"
    updated_at = "updated_at"


class _FakeCelery:
    def __init__(self, replies=None, explode=False):
        self._replies = replies
        self._explode = explode
        self.control = self

    def inspect(self, timeout=None):
        return self

    def ping(self):
        if self._explode:
            raise ConnectionError("redis://:senha@host recusou")
        return self._replies


def _patch_queue(monkeypatch):
    """Evita SQLAlchemy de verdade: troca a leitura da fila por dados fixos."""

    def fake(db, model):
        return {"PENDING": 2, "COMPLETED": 5, "FAILED": 1}, {
            "track_id": 7,
            "error_message": "Falha ao separar.",
            "at": None,
        }

    monkeypatch.setattr(obs, "_queue_and_last_failure", fake)


def test_health_ok(monkeypatch):
    _patch_queue(monkeypatch)
    snap = obs.health_snapshot(
        _FakeDb(), _FakeCelery({"celery@host": {"ok": "pong"}}), track_model=_FakeTrack
    )
    assert snap["status"] == "ok"
    assert snap["database"] == {"ok": True}
    assert snap["broker"]["workers"] == ["celery@host"]
    assert snap["queue"]["PENDING"] == 2
    assert snap["last_failure"]["track_id"] == 7
    assert "metrics" in snap


def test_health_degraded_sem_worker(monkeypatch):
    _patch_queue(monkeypatch)
    snap = obs.health_snapshot(_FakeDb(), _FakeCelery({}), track_model=_FakeTrack)
    assert snap["status"] == "degraded"
    assert snap["broker"]["ok"] is False


def test_health_down_sem_banco_e_erro_redigido():
    snap = obs.health_snapshot(
        _FakeDb(fail=True), _FakeCelery({"w": {}}), track_model=_FakeTrack
    )
    assert snap["status"] == "down"
    assert snap["queue"] == {}
    assert "segredo" not in snap["database"]["error"]


def test_health_broker_explode_nao_levanta(monkeypatch):
    _patch_queue(monkeypatch)
    snap = obs.health_snapshot(
        _FakeDb(), _FakeCelery(explode=True), track_model=_FakeTrack
    )
    assert snap["status"] == "degraded"
    assert "senha" not in snap["broker"]["error"]

"""Rate limiting, cota de jobs e limites do yt-dlp (issue #65).

Critério de aceite da issue: testes de 429/cota e de vídeo acima do
limite recusado sem baixar. A fila agregada (GROUP BY) é conferida com
SQLite real, não com fake.
"""

import types
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.jobs import queue_overview
from app.core.config import Settings
from app.core.database import Base
from app.core.job_quota import active_job_count, ensure_job_quota
from app.core.rate_limit import (
    RateLimitMiddleware,
    SlidingWindowLimiter,
    is_expensive,
)
from app.models.track import Track, TrackStatus
from app.services import audio_processor


# --- Limiter (janela deslizante) -------------------------------------------


def test_limiter_bloqueia_apos_teto_e_libera_apos_janela():
    now = [1000.0]
    limiter = SlidingWindowLimiter(2, 60, clock=lambda: now[0])
    assert limiter.check("1.2.3.4") == (True, 0)
    assert limiter.check("1.2.3.4") == (True, 0)
    allowed, retry_after = limiter.check("1.2.3.4")
    assert not allowed
    assert 1 <= retry_after <= 61
    # Outra chave não é afetada.
    assert limiter.check("5.6.7.8") == (True, 0)
    # Passada a janela, libera.
    now[0] += 61
    assert limiter.check("1.2.3.4") == (True, 0)


def test_limiter_rejeita_config_invalida():
    with pytest.raises(ValueError):
        SlidingWindowLimiter(0, 60)
    with pytest.raises(ValueError):
        SlidingWindowLimiter(1, 0)


def test_tier_caro_so_endpoints_que_enfileiram():
    assert is_expensive("POST", "/api/tracks")
    assert is_expensive("POST", "/api/tracks/3/reprocess")
    assert is_expensive("PUT", "/api/tracks/3/sections")
    assert is_expensive("POST", "/api/setlists/2/document")
    assert not is_expensive("POST", "/api/tracks/3/cancel")
    assert not is_expensive("POST", "/api/setlists")
    assert not is_expensive("GET", "/api/tracks")


# --- Middleware --------------------------------------------------------------


def _app_com_limite(mutating=2, expensive=1):
    app = FastAPI()

    @app.post("/api/tracks")
    def criar():
        return {"ok": True}

    @app.post("/api/setlists")
    def setlist():
        return {"ok": True}

    @app.get("/api/tracks")
    def listar():
        return {"ok": True}

    app.add_middleware(
        RateLimitMiddleware,
        mutating_limit=mutating,
        expensive_limit=expensive,
        window_seconds=60,
    )
    return TestClient(app)


def test_middleware_429_com_retry_after_no_tier_caro():
    client = _app_com_limite()
    assert client.post("/api/tracks").status_code == 200
    response = client.post("/api/tracks")
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) >= 1
    assert "Muitas requisições" in response.json()["detail"]
    # GET não consome nem é barrado.
    assert client.get("/api/tracks").status_code == 200


def test_middleware_tier_geral_separado_do_caro():
    client = _app_com_limite(mutating=2, expensive=5)
    assert client.post("/api/setlists").status_code == 200
    assert client.post("/api/setlists").status_code == 200
    assert client.post("/api/setlists").status_code == 429
    # O tier caro tem contador próprio.
    assert client.post("/api/tracks").status_code == 200


# --- Cota de jobs + fila agregada (SQLite real) ------------------------------


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _track(db, status, created_at=None):
    track = Track(status=status, created_at=created_at, updated_at=created_at)
    db.add(track)
    db.commit()
    return track


def test_cota_recusa_quando_fila_cheia(db):
    _track(db, TrackStatus.PENDING)
    _track(db, TrackStatus.SEPARATING)
    _track(db, TrackStatus.COMPLETED)  # terminal não conta
    assert active_job_count(db) == 2
    ensure_job_quota(db, max_active=3)  # ainda cabe
    with pytest.raises(HTTPException) as exc:
        ensure_job_quota(db, max_active=2)
    assert exc.value.status_code == 429
    assert exc.value.headers["Retry-After"] == "60"
    assert "Fila cheia" in exc.value.detail


def test_queue_overview_conta_agregado_e_lista_so_ativas(db):
    now = datetime.now(timezone.utc)
    _track(db, TrackStatus.SEPARATING, now - timedelta(minutes=10))
    _track(db, TrackStatus.PENDING, now - timedelta(minutes=5))
    _track(db, TrackStatus.PENDING, now - timedelta(minutes=1))
    _track(db, TrackStatus.COMPLETED, now - timedelta(minutes=30))
    _track(db, TrackStatus.FAILED, now - timedelta(minutes=20))

    overview = queue_overview(db, now=now)
    assert overview.counts["PENDING"] == 2
    assert overview.counts["SEPARATING"] == 1
    assert overview.counts["COMPLETED"] == 1
    assert overview.counts["FAILED"] == 1
    assert overview.counts["CANCELLED"] == 0
    assert [item.status for item in overview.active] == [
        TrackStatus.SEPARATING,
        TrackStatus.PENDING,
        TrackStatus.PENDING,
    ]
    assert [item.position for item in overview.active] == [None, 1, 2]


# --- Configuração --------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "rate_limit_window_seconds",
        "rate_limit_mutating_per_window",
        "rate_limit_expensive_per_window",
        "max_active_jobs",
        "max_video_duration_seconds",
        "max_video_filesize_mb",
    ],
)
def test_config_recusa_teto_nao_positivo(field):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            session_secret="segredo-de-teste-longo-o-bastante-0123456789",
            **{field: 0},
        )


# --- yt-dlp ---------------------------------------------------------------------


def _track_youtube():
    return types.SimpleNamespace(
        youtube_url="https://www.youtube.com/watch?v=abcdefghijk",
        video_id="abcdefghijk",
        title=None,
    )


def test_yt_dlp_com_limites_de_duracao_e_tamanho(monkeypatch, tmp_path):
    captured = {}

    def fake_run(command, timeout=None):
        captured["command"] = command
        template = command[command.index("--output") + 1]
        from pathlib import Path

        Path(template.replace("%(ext)s", "wav")).write_bytes(b"fake")
        return types.SimpleNamespace(stdout="Título\n")

    monkeypatch.setattr(audio_processor, "run_command", fake_run)
    audio_processor.download_audio(
        _track_youtube(), tmp_path / "raw" / "abcdefghijk.wav"
    )
    command = captured["command"]
    assert command[command.index("--match-filter") + 1].startswith("duration <= ")
    assert command[command.index("--max-filesize") + 1].endswith("M")
    # Limites antes do separador da URL.
    assert command.index("--match-filter") < command.index("--")


def test_video_acima_do_limite_recusado_sem_baixar(monkeypatch, tmp_path):
    # yt-dlp pula o vídeo fora do filtro e sai com código 0, sem arquivo:
    # a recusa vira erro claro e não-retryable, não falha obscura depois.
    monkeypatch.setattr(
        audio_processor,
        "run_command",
        lambda command, timeout=None: types.SimpleNamespace(stdout=""),
    )
    with pytest.raises(RuntimeError, match="limites de download"):
        audio_processor.download_audio(
            _track_youtube(), tmp_path / "raw" / "abcdefghijk.wav"
        )

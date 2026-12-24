"""Cancelamento, reprocessamento e visão da fila (issue #22).

Endpoints:
- ``POST /api/tracks/{id}/cancel`` — revoga a task Celery (se houver
  ``celery_task_id`` registrado) e marca a música como ``CANCELLED``.
- ``POST /api/tracks/{id}/reprocess?from_step=cifra|audio|publicacao`` —
  reenfileira reaproveitando o cache (cifra persistida e artefatos em
  disco); só a etapa pedida em diante é refeita.
- ``GET /api/queue`` — contagem por status e músicas ativas com tempo
  decorrido e posição na fila.

Pré-requisitos de integração (ver INTEGRACAO.md): coluna
``Track.celery_task_id``, status ``CANCELLED`` no enum e a task
``process_track_pipeline(track_id, from_step=...)`` respeitando o
cancelamento e a etapa inicial. As funções de negócio recebem ``db`` e
``celery`` injetáveis para teste com fakes; o router é fino.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.job_quota import ACTIVE_STATUSES, ensure_job_quota
from app.models.track import Track, TrackStatus
from app.worker.celery_app import celery_app

router = APIRouter()

TASK_NAME = "app.worker.tasks.process_track_pipeline"
TERMINAL_STATUSES = (TrackStatus.COMPLETED, TrackStatus.FAILED, TrackStatus.CANCELLED)
REPROCESS_STEPS = ("cifra", "audio", "publicacao")
# Teto da lista de ativas devolvida (contagens continuam exatas).
MAX_QUEUE_ACTIVE = 500


class CancelResponse(BaseModel):
    track_id: int
    status: TrackStatus
    revoked: bool  # True se havia task_id e o revoke foi enviado ao Celery


class ReprocessResponse(BaseModel):
    track_id: int
    status: TrackStatus
    from_step: str
    celery_task_id: str | None = None


class QueueItem(BaseModel):
    track_id: int
    artist: str | None = None
    title: str | None = None
    status: TrackStatus
    step: str
    position: int | None = None  # 1-based entre os PENDING; None se já rodando
    elapsed_seconds: float  # desde a criação
    step_elapsed_seconds: float  # desde a última mudança de estado
    current_attempt: int = 0


class QueueResponse(BaseModel):
    counts: dict[str, int]  # todos os status, zerados quando vazios
    active: list[QueueItem]


def _get_track_or_404(db: Session, track_id: int) -> Track:
    track = db.get(Track, track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")
    return track


def cancel_track(track_id: int, db: Session, celery: Any = None) -> CancelResponse:
    """Cancela uma música ativa. 409 se já estiver em estado terminal."""
    celery = celery if celery is not None else celery_app
    track = _get_track_or_404(db, track_id)
    if track.status not in ACTIVE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Música em estado {track.status.value} não pode ser cancelada",
        )
    task_id = getattr(track, "celery_task_id", None)
    revoked = False
    if task_id:
        # terminate=True mata o processo do worker que estiver executando
        # (ex.: Demucs). O worker também confere o status CANCELLED antes
        # de cada etapa/commit para não sobrescrever o cancelamento —
        # ver INTEGRACAO.md (corrida cancelamento × conclusão).
        celery.control.revoke(task_id, terminate=True, signal="SIGTERM")
        revoked = True
    track.status = TrackStatus.CANCELLED
    track.error_message = None
    db.commit()
    return CancelResponse(track_id=track.id, status=track.status, revoked=revoked)


def reprocess_track(
    track_id: int,
    db: Session,
    from_step: str = "cifra",
    celery: Any = None,
) -> ReprocessResponse:
    """Reenfileira uma música terminal a partir da etapa pedida.

    Cache reaproveitado: ``cifra`` limpa as seções persistidas (refaz
    scraping/parser; áudio em disco continua válido); ``audio`` mantém a
    cifra e os artefatos raw/stems (download e separação são pulados pelo
    cache de arquivo, transcrição e publicação rodam de novo);
    ``publicacao`` mantém tudo e só republica.
    """
    celery = celery if celery is not None else celery_app
    if from_step not in REPROCESS_STEPS:
        raise HTTPException(
            status_code=422,
            detail=f"from_step deve ser um de: {', '.join(REPROCESS_STEPS)}",
        )
    track = _get_track_or_404(db, track_id)
    if track.status in ACTIVE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="Música em processamento; cancele antes de reprocessar",
        )
    if from_step == "cifra" and not (track.cifra_url or track.cifra_text):
        raise HTTPException(status_code=422, detail="Música sem cifra (URL ou texto)")
    if from_step == "audio" and not track.youtube_url:
        raise HTTPException(status_code=422, detail="Música sem URL do YouTube")
    if from_step == "publicacao" and not (track.youtube_url or track.cifra_sections):
        raise HTTPException(status_code=422, detail="Nada para publicar ainda")

    # Cota de jobs (#65): reprocesso também enfileira trabalho caro.
    ensure_job_quota(db)

    if from_step == "cifra":
        track.cifra_sections = None
    track.status = TrackStatus.PENDING
    track.error_message = None
    track.current_attempt = 0
    db.commit()
    try:
        result = celery.send_task(TASK_NAME, args=[track.id], kwargs={"from_step": from_step})
    except Exception:
        track.status = TrackStatus.FAILED
        track.error_message = "Fila de processamento indisponível; tente reprocessar."
        db.commit()
        raise HTTPException(status_code=503, detail="Task queue is unavailable") from None
    task_id = getattr(result, "id", None)
    if hasattr(track, "celery_task_id"):
        track.celery_task_id = task_id
        db.commit()
    return ReprocessResponse(
        track_id=track.id,
        status=track.status,
        from_step=from_step,
        celery_task_id=task_id,
    )


def _elapsed_seconds(moment: datetime | None, now: datetime) -> float:
    if moment is None:
        return 0.0
    if moment.tzinfo is None:
        # SQLite grava CURRENT_TIMESTAMP (UTC) sem tz; tratar como UTC.
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0.0, (now - moment).total_seconds())


def queue_overview(db: Session, now: datetime | None = None) -> QueueResponse:
    """Contagem por status (GROUP BY) + ativas ordenadas por criação.

    #65: nada de carregar a tabela inteira para contar — contagens vêm
    agregadas do banco e a lista de ativas já nasce filtrada e limitada.
    """
    now = now or datetime.now(timezone.utc)
    counts = {status_.value: 0 for status_ in TrackStatus}
    for status_value, total in (
        db.query(Track.status, func.count(Track.id))
        .group_by(Track.status)
        .all()
    ):
        key = status_value.value if hasattr(status_value, "value") else status_value
        counts[key] = total

    tracks = (
        db.query(Track)
        .filter(Track.status.in_(ACTIVE_STATUSES))
        .order_by(Track.created_at.asc(), Track.id.asc())
        .limit(MAX_QUEUE_ACTIVE)
        .all()
    )
    active: list[QueueItem] = []
    pending_position = 0
    for track in tracks:
        position = None
        if track.status == TrackStatus.PENDING:
            pending_position += 1
            position = pending_position
        active.append(
            QueueItem(
                track_id=track.id,
                artist=track.artist,
                title=track.title,
                status=track.status,
                step=track.status.value,
                position=position,
                elapsed_seconds=_elapsed_seconds(track.created_at, now),
                step_elapsed_seconds=_elapsed_seconds(track.updated_at, now),
                current_attempt=track.current_attempt or 0,
            )
        )
    return QueueResponse(counts=counts, active=active)


@router.post(
    "/tracks/{track_id}/cancel",
    response_model=CancelResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel(track_id: int, db: Session = Depends(get_db)) -> CancelResponse:
    return cancel_track(track_id, db)


@router.post(
    "/tracks/{track_id}/reprocess",
    response_model=ReprocessResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def reprocess(
    track_id: int,
    from_step: str = "cifra",
    db: Session = Depends(get_db),
) -> ReprocessResponse:
    return reprocess_track(track_id, db, from_step=from_step)


@router.get("/queue", response_model=QueueResponse)
def queue(db: Session = Depends(get_db)) -> QueueResponse:
    return queue_overview(db)

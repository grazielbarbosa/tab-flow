"""Cota de jobs ativos/pendentes do pipeline (issue #65, OWASP).

Sem teto, criar/reprocessar em loop enfileira trabalho caro (yt-dlp,
Demucs, Basic Pitch, Google) sem limite. A cota conta músicas em estado
ativo no banco e recusa com 429 + ``Retry-After`` quando cheia — erro
legível em vez de fila infinita.

A checagem é count-then-insert, sem lock: duas criações simultâneas
podem passar juntas e estourar a cota por uma ou duas. Na escala pessoal
e com o rate limit por IP na frente, isso é aceitável e declarado; cota
exata exigiria constraint/lock no banco.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.track import Track, TrackStatus

ACTIVE_STATUSES = (
    TrackStatus.PENDING,
    TrackStatus.DOWNLOADING,
    TrackStatus.SEPARATING,
    TrackStatus.TRANSCRIBING,
    TrackStatus.UPLOADING,
)

QUOTA_RETRY_AFTER_SECONDS = 60


def active_job_count(db: Session) -> int:
    return (
        db.query(func.count(Track.id))
        .filter(Track.status.in_(ACTIVE_STATUSES))
        .scalar()
        or 0
    )


def ensure_job_quota(db: Session, max_active: int | None = None) -> None:
    """429 se a fila já tem ``max_active`` músicas ativas/pendentes."""
    limit = settings.max_active_jobs if max_active is None else max_active
    if active_job_count(db) >= limit:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Fila cheia: já há {limit} músicas em processamento ou "
                "aguardando. Aguarde concluir ou cancele alguma."
            ),
            headers={"Retry-After": str(QUOTA_RETRY_AFTER_SECONDS)},
        )

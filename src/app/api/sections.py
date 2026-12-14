"""Correção manual das seções da cifra (issue #18).

``GET /api/tracks/{id}/sections`` devolve o ``cifra_sections`` atual para
a tela de edição; ``PUT`` recebe o JSON já editado (a tela pode aplicar as
operações de ``app.services.section_editing`` no cliente ou montar o JSON
diretamente), valida a integridade, persiste e marca o Doc para
regeneração — sem baixar cifra nem reprocessar áudio.

Regeneração do Doc: o PUT **não** chama o Google no request. Ele grava em
``Track.upload_state``::

    {"doc_regeneration_pending": True, "doc_content_inserted": False, ...}

mantendo ``document_id`` e os uploads .mxl (idempotência da #10) e
enfileira a task ``regenerate_doc`` no worker, que substitui o conteúdo
do Doc existente (ver ``app.services.google_workspace``). Se o broker
estiver fora, responde 503 **mantendo a edição salva e a flag ligada** —
a regeneração pode ser disparada depois (novo PUT ou reprocesso de
publicação, #22). Com ``mark_doc_for_regeneration=false`` nada é
enfileirado (salvamento automático).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.track import Track, TrackStatus
from app.services.section_editing import SectionEditError, validate_cifra_sections
from app.worker.celery_app import celery_app

REGENERATE_TASK_NAME = "app.worker.tasks.regenerate_doc"

router = APIRouter(tags=["sections"])

# Estados em que o worker ainda pode sobrescrever cifra_sections.
_ACTIVE_STATUSES = {
    TrackStatus.PENDING,
    TrackStatus.DOWNLOADING,
    TrackStatus.SEPARATING,
    TrackStatus.TRANSCRIBING,
    TrackStatus.UPLOADING,
}


class SectionsResponse(BaseModel):
    track_id: int
    status: TrackStatus
    cifra_sections: dict[str, Any] | None = None
    doc_regeneration_pending: bool = False
    # True quando o PUT enfileirou a regeneração do Doc no worker.
    doc_regeneration_enqueued: bool = False
    celery_task_id: str | None = None


class SectionsUpdate(BaseModel):
    cifra_sections: dict[str, Any]
    # False = só salva a correção, sem marcar o Doc para regeneração
    # (ex.: salvamento automático enquanto o usuário ainda edita).
    mark_doc_for_regeneration: bool = Field(default=True)


def _get_track(track_id: int, db: Session) -> Track:
    track = db.get(Track, track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")
    return track


def _response(
    track: Track, *, enqueued: bool = False, celery_task_id: str | None = None
) -> SectionsResponse:
    state = track.upload_state or {}
    return SectionsResponse(
        track_id=track.id,
        status=track.status,
        cifra_sections=track.cifra_sections,
        doc_regeneration_pending=bool(state.get("doc_regeneration_pending")),
        doc_regeneration_enqueued=enqueued,
        celery_task_id=celery_task_id,
    )


def _enqueue_regeneration(track: Track, db: Session, celery: Any = None) -> str | None:
    """Enfileira ``regenerate_doc`` e registra o task id (cancelamento, #22).

    A edição e a flag já estão commitadas quando isto roda: se o broker
    estiver fora, levanta 503 sem desfazer nada — a pendência continua
    marcada para disparo posterior.
    """
    celery = celery if celery is not None else celery_app
    try:
        result = celery.send_task(REGENERATE_TASK_NAME, args=[track.id])
    except Exception:
        raise HTTPException(
            status_code=503,
            detail=(
                "Edição salva, mas a fila de processamento está indisponível; "
                "o Doc será regenerado quando a fila voltar (salve de novo "
                "para tentar enfileirar)."
            ),
        ) from None
    task_id = getattr(result, "id", None)
    track.celery_task_id = task_id
    db.commit()
    return task_id


@router.get("/tracks/{track_id}/sections", response_model=SectionsResponse)
def get_sections(track_id: int, db: Session = Depends(get_db)) -> SectionsResponse:
    return _response(_get_track(track_id, db))


@router.put("/tracks/{track_id}/sections", response_model=SectionsResponse)
def update_sections(
    track_id: int,
    payload: SectionsUpdate,
    db: Session = Depends(get_db),
) -> SectionsResponse:
    track = _get_track(track_id, db)
    if track.status in _ACTIVE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="A música ainda está processando; aguarde concluir para editar as seções.",
        )
    try:
        validated = validate_cifra_sections(payload.cifra_sections)
    except SectionEditError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    track.cifra_sections = validated
    if payload.mark_doc_for_regeneration:
        state = dict(track.upload_state or {})
        state["doc_regeneration_pending"] = True
        # Força a republicação a olhar o conteúdo de novo; document_id e
        # mxl_uploads são mantidos para não duplicar Doc nem uploads.
        state["doc_content_inserted"] = False
        track.upload_state = state
    db.commit()
    db.refresh(track)
    if payload.mark_doc_for_regeneration:
        task_id = _enqueue_regeneration(track, db)
        db.refresh(track)
        return _response(track, enqueued=True, celery_task_id=task_id)
    return _response(track)

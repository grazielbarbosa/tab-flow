"""Correção manual das seções da cifra (issue #18).

``GET /api/tracks/{id}/sections`` devolve o ``cifra_sections`` atual para
a tela de edição; ``PUT`` recebe o JSON já editado (a tela pode aplicar as
operações de ``app.services.section_editing`` no cliente ou montar o JSON
diretamente), valida a integridade, persiste e marca o Doc para
regeneração — sem baixar cifra nem reprocessar áudio.

Regeneração do Doc: o PUT **não** chama o Google. Ele grava em
``Track.upload_state``::

    {"doc_regeneration_pending": True, "doc_content_inserted": False, ...}

mantendo ``document_id`` e os uploads .mxl (idempotência da #10). Quem
regenera (task de publicação ou endpoint futuro) precisa **substituir** o
conteúdo do Doc existente quando ``doc_regeneration_pending`` estiver
ligado — o caminho atual de ``_ensure_document`` só insere texto quando
ele ainda não está no Doc, o que anexaria a versão editada ao final da
antiga. Ver INTEGRACAO.md da entrega.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.track import Track, TrackStatus
from app.services.section_editing import SectionEditError, validate_cifra_sections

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


def _response(track: Track) -> SectionsResponse:
    state = track.upload_state or {}
    return SectionsResponse(
        track_id=track.id,
        status=track.status,
        cifra_sections=track.cifra_sections,
        doc_regeneration_pending=bool(state.get("doc_regeneration_pending")),
    )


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
    return _response(track)

"""PDF imprimível da música (issue #21)."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.track import Track
from app.services.doc_builder import build_document
from app.services.google_workspace import _merged_solo_markers
from app.services.pdf_export import render_pdf

router = APIRouter()


@router.get("/tracks/{track_id}/pdf")
def track_pdf(track_id: int, db: Session = Depends(get_db)):
    track = db.get(Track, track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")
    if not track.cifra_sections:
        raise HTTPException(status_code=409, detail="Cifra ainda não processada")
    document = build_document(
        artist=track.artist,
        title=track.title,
        musical_key=track.execution_key or track.musical_key,
        youtube_url=track.youtube_url,
        bpm=track.bpm,
        cifra_sections=track.cifra_sections,
        tabs=track.tabs_text,
        # Manuais + automáticas persistidas, mesma soma do Doc.
        solo_markers=_merged_solo_markers(track, {}),
    )
    return Response(content=render_pdf(document), media_type="application/pdf")

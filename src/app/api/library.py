"""Biblioteca de músicas processadas (issue #16).

Endpoint de leitura para reencontrar músicas já cadastradas sem reprocessar:
busca por artista/título, filtro opcional por status e paginação.

A busca ignora caixa e acentos. Como o SQLite não tem ``unaccent`` e o
``lower()`` dele só trata ASCII, registramos na conexão uma função
``tabflow_normalize`` com a mesma normalização Python usada no termo buscado.
Assim filtro, contagem e paginação continuam no banco. Em outros bancos,
usa-se ``lower()`` como aproximação.
"""

from __future__ import annotations

import unicodedata
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.database import get_db
from app.models.track import Track, TrackStatus

router = APIRouter(tags=["library"])


def normalize_search_text(value: str) -> str:
    """Remove acentos e normaliza caixa/espaços de um termo de busca."""
    decomposed = unicodedata.normalize("NFKD", value)
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(without_marks.casefold().split())


def _ensure_sqlite_normalize(db: Session) -> bool:
    """Registra ``tabflow_normalize`` na conexão SQLite da sessão.

    Retorna ``False`` fora do SQLite (ou se o driver não expuser a conexão),
    caso em que a busca cai para ``lower()``.
    """
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "sqlite":
        return False
    try:
        driver_connection = db.connection().connection.driver_connection
        driver_connection.create_function(
            "tabflow_normalize",
            1,
            lambda value: normalize_search_text(value or ""),
        )
    except Exception:
        return False
    return True


def _normalized_column(column: ColumnElement, *, sqlite_normalize: bool) -> ColumnElement:
    """Expressão SQL equivalente a :func:`normalize_search_text` para a coluna."""
    value = func.coalesce(column, "")
    if sqlite_normalize:
        return func.tabflow_normalize(value)
    return func.lower(value)


def _like_pattern(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class LibraryItem(BaseModel):
    track_id: int
    artist: str | None = None
    title: str | None = None
    musical_key: str | None = None
    status: TrackStatus
    bpm: float | None = None
    cifra_url: str | None = None
    youtube_url: str | None = None
    google_doc_url: str | None = None
    # Mantém o formato já exposto por GET /api/tracks/{id}: JSON serializado
    # com as URLs dos arquivos MusicXML, quando houver.
    google_drive_mxl_url: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class LibraryResponse(BaseModel):
    items: list[LibraryItem]
    total: int
    limit: int
    offset: int
    has_next: bool


def _library_item(track: Track) -> LibraryItem:
    return LibraryItem(
        track_id=track.id,
        artist=track.artist,
        title=track.title,
        musical_key=track.musical_key,
        status=track.status,
        bpm=track.bpm,
        cifra_url=track.cifra_url,
        youtube_url=track.youtube_url,
        google_doc_url=track.google_doc_url,
        google_drive_mxl_url=track.google_drive_mxl_url,
        created_at=track.created_at,
        updated_at=track.updated_at,
    )


@router.get("/library", response_model=LibraryResponse)
def list_library(
    q: str | None = Query(default=None, max_length=200),
    status_filter: TrackStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> LibraryResponse:
    """Lista músicas da biblioteca, recentes primeiro.

    ``q`` é dividido em termos: todos precisam aparecer no artista ou no
    título (ex.: ``q=laura bracos`` encontra artista "Laura ..." e título
    "... Braços"). Sem ``q``, lista tudo, respeitando ``status``.
    """
    conditions = []
    if status_filter is not None:
        conditions.append(Track.status == status_filter)

    terms = normalize_search_text(q).split() if q else []
    if terms:
        sqlite_normalize = _ensure_sqlite_normalize(db)
        normalized_artist = _normalized_column(Track.artist, sqlite_normalize=sqlite_normalize)
        normalized_title = _normalized_column(Track.title, sqlite_normalize=sqlite_normalize)
        for term in terms:
            pattern = _like_pattern(term)
            conditions.append(
                or_(
                    normalized_artist.like(pattern, escape="\\"),
                    normalized_title.like(pattern, escape="\\"),
                )
            )

    total = db.scalar(select(func.count()).select_from(Track).where(*conditions)) or 0
    tracks = db.scalars(
        select(Track)
        .where(*conditions)
        .order_by(Track.created_at.desc(), Track.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    return LibraryResponse(
        items=[_library_item(track) for track in tracks],
        total=total,
        limit=limit,
        offset=offset,
        has_next=offset + len(tracks) < total,
    )

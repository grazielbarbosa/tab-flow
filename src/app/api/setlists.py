"""API de repertório/setlist do culto (issue #17).

CRUD mínimo de setlists e geração do documento do culto: índice +
cada música com a cifra deduplicada, transposta para o tom de execução
do item quando houver (com capotraste, os acordes saem nas formas
tocadas). O endpoint de documento devolve texto + intervalos de
negrito; publicar no Google segue o mesmo caminho de
``google_workspace.upload_results`` (insertText + updateTextStyle
Roboto Mono/negrito com índices 1-based), ver INTEGRACAO.md.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.models.setlist import Setlist, SetlistItem
from app.models.track import Track
from app.services.doc_builder import build_document
from app.services.transposition import (
    NOTE_VALUES,
    suggest_capo,
    transpose_chord,
    transpose_sections,
)

router = APIRouter(tags=["setlists"])

KEY_PATTERN = re.compile(r"^[A-G](?:#|b)?m?$")

# Tetos (OWASP): repertório de culto tem dezenas de músicas, não milhares.
MAX_SETLIST_ITEMS = 500
MAX_LIST_LIMIT = 500


def _validate_key(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not KEY_PATTERN.match(value):
        raise ValueError("Tom inválido (ex.: C, Eb, F#m)")
    return value


class SetlistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    event_date: date | None = None


class SetlistUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    event_date: date | None = None


class SetlistItemCreate(BaseModel):
    track_id: int
    execution_key: str | None = None
    capo: int | None = Field(default=None, ge=0, le=12)
    position: int | None = Field(default=None, ge=0, le=MAX_SETLIST_ITEMS)

    _check_key = field_validator("execution_key")(_validate_key)


class SetlistItemUpdate(BaseModel):
    execution_key: str | None = None
    capo: int | None = Field(default=None, ge=0, le=12)

    _check_key = field_validator("execution_key")(_validate_key)


class ReorderRequest(BaseModel):
    item_ids: list[int] = Field(max_length=MAX_SETLIST_ITEMS)


class SetlistItemResponse(BaseModel):
    id: int
    track_id: int
    position: int
    execution_key: str | None = None
    capo: int | None = None
    artist: str | None = None
    title: str | None = None
    musical_key: str | None = None
    capo_suggestions: list[dict] = []


class SetlistResponse(BaseModel):
    id: int
    name: str
    event_date: date | None = None
    item_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    items: list[SetlistItemResponse] = []


class BoldRangeResponse(BaseModel):
    start: int
    end: int


class SetlistDocumentResponse(BaseModel):
    setlist_id: int
    title: str
    text: str
    bold_ranges: list[BoldRangeResponse]
    font_family: str
    warnings: list[str] = []


def _get_setlist(db: Session, setlist_id: int) -> Setlist:
    setlist = db.scalar(
        select(Setlist)
        .where(Setlist.id == setlist_id)
        .options(selectinload(Setlist.items).selectinload(SetlistItem.track))
    )
    if not setlist:
        raise HTTPException(status_code=404, detail="Setlist não encontrada")
    return setlist


def _normalize_positions(setlist: Setlist) -> None:
    for index, item in enumerate(sorted(setlist.items, key=lambda i: (i.position, i.id))):
        item.position = index


def _item_response(item: SetlistItem) -> SetlistItemResponse:
    track = item.track
    suggestions: list[dict] = []
    if item.execution_key and track is not None and track.musical_key:
        try:
            suggestions = [
                {"capo": s.capo, "shape_key": s.shape_key, "score": s.score}
                for s in suggest_capo(track.musical_key, item.execution_key)[:3]
            ]
        except ValueError:
            suggestions = []
    return SetlistItemResponse(
        id=item.id,
        track_id=item.track_id,
        position=item.position,
        execution_key=item.execution_key,
        capo=item.capo,
        artist=track.artist if track else None,
        title=track.title if track else None,
        musical_key=track.musical_key if track else None,
        capo_suggestions=suggestions,
    )


def _setlist_response(setlist: Setlist, *, with_items: bool = True) -> SetlistResponse:
    items = sorted(setlist.items, key=lambda i: (i.position, i.id))
    return SetlistResponse(
        id=setlist.id,
        name=setlist.name,
        event_date=setlist.event_date,
        item_count=len(items),
        created_at=setlist.created_at,
        updated_at=setlist.updated_at,
        items=[_item_response(item) for item in items] if with_items else [],
    )


@router.post("/setlists", response_model=SetlistResponse, status_code=status.HTTP_201_CREATED)
def create_setlist(payload: SetlistCreate, db: Session = Depends(get_db)):
    setlist = Setlist(name=payload.name.strip(), event_date=payload.event_date)
    db.add(setlist)
    db.commit()
    db.refresh(setlist)
    return _setlist_response(setlist)


@router.get("/setlists", response_model=list[SetlistResponse])
def list_setlists(
    limit: int = Query(default=100, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    setlists = db.scalars(
        select(Setlist)
        .options(selectinload(Setlist.items))
        .order_by(Setlist.event_date.desc().nullslast(), Setlist.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return [_setlist_response(s, with_items=False) for s in setlists]


@router.get("/setlists/{setlist_id}", response_model=SetlistResponse)
def get_setlist(setlist_id: int, db: Session = Depends(get_db)):
    return _setlist_response(_get_setlist(db, setlist_id))


@router.patch("/setlists/{setlist_id}", response_model=SetlistResponse)
def update_setlist(setlist_id: int, payload: SetlistUpdate, db: Session = Depends(get_db)):
    setlist = _get_setlist(db, setlist_id)
    if payload.name is not None:
        setlist.name = payload.name.strip()
    if "event_date" in payload.model_fields_set:
        setlist.event_date = payload.event_date
    db.commit()
    db.refresh(setlist)
    return _setlist_response(setlist)


@router.delete("/setlists/{setlist_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_setlist(setlist_id: int, db: Session = Depends(get_db)):
    setlist = _get_setlist(db, setlist_id)
    db.delete(setlist)
    db.commit()


@router.post(
    "/setlists/{setlist_id}/items",
    response_model=SetlistResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_item(setlist_id: int, payload: SetlistItemCreate, db: Session = Depends(get_db)):
    setlist = _get_setlist(db, setlist_id)
    if len(setlist.items) >= MAX_SETLIST_ITEMS:
        raise HTTPException(status_code=422, detail="Setlist cheia demais")
    if db.get(Track, payload.track_id) is None:
        raise HTTPException(status_code=404, detail="Música não encontrada")
    items = sorted(setlist.items, key=lambda i: (i.position, i.id))
    position = len(items) if payload.position is None else min(payload.position, len(items))
    item = SetlistItem(
        setlist_id=setlist.id,
        track_id=payload.track_id,
        position=position,
        execution_key=payload.execution_key,
        capo=payload.capo,
    )
    items.insert(position, item)
    setlist.items = items
    _normalize_positions(setlist)
    db.add(item)
    db.commit()
    return _setlist_response(_get_setlist(db, setlist_id))


@router.patch("/setlists/{setlist_id}/items/{item_id}", response_model=SetlistResponse)
def update_item(
    setlist_id: int, item_id: int, payload: SetlistItemUpdate, db: Session = Depends(get_db)
):
    setlist = _get_setlist(db, setlist_id)
    item = next((i for i in setlist.items if i.id == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Item não encontrado")
    if "execution_key" in payload.model_fields_set:
        item.execution_key = payload.execution_key
    if "capo" in payload.model_fields_set:
        item.capo = payload.capo
    db.commit()
    return _setlist_response(_get_setlist(db, setlist_id))


@router.delete("/setlists/{setlist_id}/items/{item_id}", response_model=SetlistResponse)
def remove_item(setlist_id: int, item_id: int, db: Session = Depends(get_db)):
    setlist = _get_setlist(db, setlist_id)
    item = next((i for i in setlist.items if i.id == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Item não encontrado")
    setlist.items.remove(item)
    db.delete(item)
    _normalize_positions(setlist)
    db.commit()
    return _setlist_response(_get_setlist(db, setlist_id))


@router.put("/setlists/{setlist_id}/items/order", response_model=SetlistResponse)
def reorder_items(setlist_id: int, payload: ReorderRequest, db: Session = Depends(get_db)):
    setlist = _get_setlist(db, setlist_id)
    by_id = {item.id: item for item in setlist.items}
    if sorted(payload.item_ids) != sorted(by_id):
        raise HTTPException(
            status_code=422,
            detail="item_ids deve conter exatamente os itens da setlist",
        )
    for index, item_id in enumerate(payload.item_ids):
        by_id[item_id].position = index
    db.commit()
    return _setlist_response(_get_setlist(db, setlist_id))


def _key_value(key: str) -> int:
    return NOTE_VALUES[key.rstrip("m")]


def _semitones_between(original: str, target: str) -> int:
    """Menor deslocamento (com sinal) do tom original para o de execução."""
    diff = (_key_value(target) - _key_value(original)) % 12
    return diff - 12 if diff > 6 else diff


def build_setlist_document(setlist: Setlist) -> SetlistDocumentResponse:
    """Monta o texto do culto: índice + músicas deduplicadas e transpostas."""
    items = sorted(setlist.items, key=lambda i: (i.position, i.id))
    warnings: list[str] = []
    chunks: list[str] = []
    bold: list[BoldRangeResponse] = []
    length = 0

    def emit(text: str) -> int:
        nonlocal length
        start = length
        chunks.append(text)
        length += len(text)
        return start

    title = setlist.name
    if setlist.event_date:
        title = f"{title} — {setlist.event_date.strftime('%d/%m/%Y')}"
    start = emit(title + "\n\n")
    bold.append(BoldRangeResponse(start=start, end=start + len(title)))

    emit("[Índice]\n")
    for number, item in enumerate(items, start=1):
        track = item.track
        label = " - ".join(p for p in (track.artist, track.title) if p) or f"Música {item.track_id}"
        key_label = item.execution_key or track.musical_key
        suffix = f" — Tom: {key_label}" if key_label else ""
        if item.capo:
            suffix += f" (capo {item.capo})"
        emit(f"{number}. {label}{suffix}\n")
    emit("\n")

    for number, item in enumerate(items, start=1):
        track = item.track
        sections = track.cifra_sections
        display_key = item.execution_key or track.musical_key
        if item.execution_key and track.musical_key and sections:
            semitones = _semitones_between(track.musical_key, item.execution_key)
            shape_key = item.execution_key
            if item.capo:
                semitones -= item.capo
                shape_key = transpose_chord(item.execution_key, -item.capo, item.execution_key)
                display_key = (
                    f"{item.execution_key} (capo {item.capo}, formas em {shape_key})"
                )
            if semitones % 12:
                sections = transpose_sections(sections, semitones, shape_key)
        elif item.execution_key and not track.musical_key:
            warnings.append(
                f"{track.title or item.track_id}: tom original desconhecido, "
                "cifra mantida sem transposição."
            )
        if not sections:
            warnings.append(
                f"{track.title or item.track_id}: sem cifra processada, "
                "entra só o cabeçalho no documento."
            )
        built = build_document(
            artist=track.artist,
            title=f"{number}. {track.title}" if track.title else None,
            musical_key=display_key,
            youtube_url=track.youtube_url,
            bpm=track.bpm,
            cifra_sections=sections,
        )
        offset = emit(built.text)
        for bold_range in built.bold_ranges:
            bold.append(
                BoldRangeResponse(
                    start=offset + bold_range.start, end=offset + bold_range.end
                )
            )
        if built.title_range:
            bold.append(
                BoldRangeResponse(
                    start=offset + built.title_range.start,
                    end=offset + built.title_range.end,
                )
            )
        emit("\n")

    text = "".join(chunks).rstrip("\n") + "\n"
    return SetlistDocumentResponse(
        setlist_id=setlist.id,
        title=title,
        text=text,
        bold_ranges=bold,
        font_family="Roboto Mono",
        warnings=warnings,
    )


@router.post("/setlists/{setlist_id}/document", response_model=SetlistDocumentResponse)
def setlist_document(setlist_id: int, db: Session = Depends(get_db)):
    setlist = _get_setlist(db, setlist_id)
    if not setlist.items:
        raise HTTPException(status_code=422, detail="Setlist vazia")
    return build_setlist_document(setlist)

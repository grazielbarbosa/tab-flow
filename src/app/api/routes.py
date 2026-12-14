import re
from urllib.parse import parse_qs, urlparse, urlunparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.track import Track, TrackStatus
from app.services.cifra_scraper import CifraScraperError, validate_cifra_url
from app.worker.celery_app import celery_app

router = APIRouter()
YOUTUBE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}


class TrackCreate(BaseModel):
    # Formato novo: cifra_url e/ou youtube_url. `url` é o formato antigo
    # (só YouTube), mantido para compatibilidade.
    cifra_url: str | None = Field(default=None, min_length=1)
    youtube_url: str | None = Field(default=None, min_length=1)
    url: str | None = Field(default=None, min_length=1)
    execution_key: str | None = Field(default=None, min_length=1, max_length=4)


class TrackResponse(BaseModel):
    track_id: int
    status: TrackStatus
    step: str
    google_doc_url: str | None = None
    google_drive_mxl_url: str | None = None
    bpm: float | None = None
    error_message: str | None = None
    artist: str | None = None
    title: str | None = None
    musical_key: str | None = None
    execution_key: str | None = None
    capo: int | None = None
    cifra_sections: dict | None = None
    # Para a tela decidir quais reprocessamentos oferecer (issue #22).
    cifra_url: str | None = None
    youtube_url: str | None = None
    harmony_report: dict | None = None
    quality_report: dict | None = None


def extract_video_id(url: str) -> str:
    parsed = urlparse(url.strip())
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or hostname not in YOUTUBE_HOSTS:
        raise HTTPException(status_code=422, detail="URL must be a valid YouTube video URL")
    if hostname == "youtu.be":
        video_id = parsed.path.strip("/")
    else:
        video_id = parse_qs(parsed.query).get("v", [None])[0]
    if not video_id or not YOUTUBE_ID_PATTERN.fullmatch(video_id):
        raise HTTPException(status_code=422, detail="URL must be a valid YouTube video URL")
    return video_id


def canonicalize_url(url: str, video_id: str) -> str:
    return urlunparse(("https", "www.youtube.com", "/watch", "", f"v={video_id}", ""))


@router.post("/tracks", response_model=TrackResponse, status_code=status.HTTP_202_ACCEPTED)
def create_track(payload: TrackCreate, db: Session = Depends(get_db)):
    youtube_url = payload.youtube_url or payload.url
    if not youtube_url and not payload.cifra_url:
        raise HTTPException(status_code=422, detail="Informe cifra_url e/ou youtube_url")

    video_id = extract_video_id(youtube_url) if youtube_url else None
    canonical_url = canonicalize_url(youtube_url, video_id) if youtube_url else None
    cifra_url = None
    if payload.cifra_url:
        try:
            cifra_url = validate_cifra_url(payload.cifra_url)
        except CifraScraperError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    existing = find_existing(db, video_id, cifra_url)
    if existing:
        return track_response(existing)

    track = Track(
        youtube_url=canonical_url,
        video_id=video_id,
        cifra_url=cifra_url,
        execution_key=payload.execution_key,
        status=TrackStatus.PENDING,
    )
    db.add(track)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = find_existing(db, video_id, cifra_url)
        if existing:
            return track_response(existing)
        raise HTTPException(status_code=409, detail="Track already exists") from None
    db.refresh(track)
    try:
        result = celery_app.send_task(
            "app.worker.tasks.process_track_pipeline", args=[track.id]
        )
    except Exception:
        db.delete(track)
        db.commit()
        raise HTTPException(status_code=503, detail="Task queue is unavailable") from None
    # Registra a task para o cancelamento poder revogá-la (issue #22).
    # O worker também grava o próprio id ao começar, como rede de segurança.
    track.celery_task_id = getattr(result, "id", None)
    db.commit()
    return track_response(track)


def find_existing(db: Session, video_id: str | None, cifra_url: str | None) -> Track | None:
    if video_id:
        found = db.query(Track).filter(Track.video_id == video_id).first()
        if found:
            return found
    if cifra_url:
        return db.query(Track).filter(Track.cifra_url == cifra_url).first()
    return None


@router.get("/tracks/{track_id}", response_model=TrackResponse)
def get_track(track_id: int, db: Session = Depends(get_db)):
    track = db.get(Track, track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")
    return track_response(track)


def track_response(track: Track) -> TrackResponse:
    return TrackResponse(
        track_id=track.id,
        status=track.status,
        step=track.status.value,
        google_doc_url=track.google_doc_url,
        google_drive_mxl_url=track.google_drive_mxl_url,
        bpm=track.bpm,
        error_message=track.error_message,
        artist=track.artist,
        title=track.title,
        musical_key=track.musical_key,
        execution_key=track.execution_key,
        capo=track.capo,
        cifra_sections=track.cifra_sections,
        cifra_url=track.cifra_url,
        youtube_url=track.youtube_url,
        harmony_report=track.harmony_report,
        quality_report=track.quality_report,
    )

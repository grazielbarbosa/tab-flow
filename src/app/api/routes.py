import re
from urllib.parse import parse_qs, urlparse, urlunparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.track import Track, TrackStatus
from app.worker.celery_app import celery_app

router = APIRouter()
YOUTUBE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}


class TrackCreate(BaseModel):
    url: str = Field(min_length=1)


class TrackResponse(BaseModel):
    track_id: int
    status: TrackStatus
    step: str
    google_doc_url: str | None = None
    google_drive_mxl_url: str | None = None
    bpm: float | None = None
    error_message: str | None = None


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
    video_id = extract_video_id(payload.url)
    canonical_url = canonicalize_url(payload.url, video_id)
    existing = db.query(Track).filter(Track.video_id == video_id).first()
    if existing:
        return track_response(existing)

    track = Track(youtube_url=canonical_url, video_id=video_id, status=TrackStatus.PENDING)
    db.add(track)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(Track).filter(Track.video_id == video_id).first()
        if existing:
            return track_response(existing)
        raise HTTPException(status_code=409, detail="Track already exists") from None
    db.refresh(track)
    try:
        celery_app.send_task("app.worker.tasks.process_track_pipeline", args=[track.id])
    except Exception:
        db.delete(track)
        db.commit()
        raise HTTPException(status_code=503, detail="Task queue is unavailable") from None
    return track_response(track)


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
    )

from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.track import Track, TrackStatus
from app.worker.celery_app import celery_app

router = APIRouter()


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
    parsed = urlparse(url)
    if parsed.hostname in {"youtu.be"}:
        return parsed.path.strip("/")
    if parsed.hostname and parsed.hostname.endswith("youtube.com"):
        video_id = parse_qs(parsed.query).get("v", [None])[0]
        if video_id:
            return video_id
    raise HTTPException(status_code=422, detail="URL must be a valid YouTube video URL")


@router.post("/tracks", response_model=TrackResponse, status_code=status.HTTP_202_ACCEPTED)
def create_track(payload: TrackCreate, db: Session = Depends(get_db)):
    existing = db.query(Track).filter(Track.youtube_url == payload.url).first()
    if existing:
        return track_response(existing)

    track = Track(youtube_url=payload.url, video_id=extract_video_id(payload.url))
    db.add(track)
    db.commit()
    db.refresh(track)
    celery_app.send_task("app.worker.tasks.process_track_pipeline", args=[track.id])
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

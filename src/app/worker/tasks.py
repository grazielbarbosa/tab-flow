from celery.exceptions import MaxRetriesExceededError
from googleapiclient.errors import HttpError

from app.core.database import SessionLocal
from app.models.track import Track, TrackStatus
from app.services.audio_processor import RetryableAudioError
from app.worker.celery_app import celery_app


@celery_app.task(bind=True, max_retries=5, name="app.worker.tasks.process_track_pipeline")
def process_track_pipeline(self, track_id: int):
    from app.services.audio_processor import process_audio
    from app.services.google_workspace import upload_results

    db = SessionLocal()
    track = db.get(Track, track_id)
    if not track:
        db.close()
        raise ValueError(f"Track {track_id} not found")

    try:
        track.current_attempt = self.request.retries + 1
        db.commit()
        result = process_audio(track, db)
        upload_results(track, result, db)
        track.status = TrackStatus.COMPLETED
        track.error_message = None
        db.commit()
    except (RetryableAudioError, HttpError) as exc:
        try:
            raise self.retry(exc=exc, countdown=2 ** self.request.retries)
        except MaxRetriesExceededError:
            track.status = TrackStatus.FAILED
            track.error_message = "A transient external service failed after maximum retries."
            db.commit()
            raise
    except Exception as exc:
        track.status = TrackStatus.FAILED
        track.error_message = str(exc)
        db.commit()
        raise
    finally:
        db.close()

import logging

from celery.exceptions import MaxRetriesExceededError
from googleapiclient.errors import HttpError

from app.core.database import SessionLocal
from app.core.errors import describe_error
from app.models.track import Track, TrackStatus
from app.services.audio_processor import RetryableAudioError
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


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
        if track.cifra_url and not track.cifra_sections:
            process_cifra(track, db)
        if track.youtube_url:
            result = process_audio(track, db)
            upload_results(track, result, db)
        elif track.cifra_url:
            # Só cifra: gera o Doc estruturado sem áudio/tabs.
            upload_results(track, {}, db)
        track.status = TrackStatus.COMPLETED
        track.error_message = None
        db.commit()
    except (RetryableAudioError, HttpError) as exc:
        try:
            raise self.retry(exc=exc, countdown=2 ** self.request.retries)
        except MaxRetriesExceededError:
            track.status = TrackStatus.FAILED
            public, detail = describe_error(exc, stage=track.status)
            logger.error("track %s falhou após retries: %s", track.id, detail)
            track.error_message = public
            db.commit()
            raise
    except Exception as exc:
        track.status = TrackStatus.FAILED
        public, detail = describe_error(exc, stage=track.status)
        logger.exception("track %s falhou: %s", track.id, detail)
        track.error_message = public
        db.commit()
        raise
    finally:
        db.close()


def process_cifra(track: Track, db) -> None:
    """Baixa a cifra, deduplica as seções e persiste no registro."""
    from app.services.cifra_parser import parse_cifra_body
    from app.services.cifra_scraper import fetch_cifra

    cifra = fetch_cifra(track.cifra_url)
    parsed = parse_cifra_body(cifra.body)
    # Tom de execução: transpõe as seções e sugere capotraste.
    transposed_sections = None
    if track.execution_key and cifra.key and track.execution_key != cifra.key:
        from app.services.transposition import (
            semitones_between,
            suggest_capo,
            transpose_sections,
        )

        semitones = semitones_between(cifra.key, track.execution_key)
        if semitones:
            transposed_sections = transpose_sections(
                _sections_payload(parsed, cifra), semitones, track.execution_key
            )
            suggestions = suggest_capo(cifra.key, track.execution_key)
            track.capo = suggestions[0].capo if suggestions else None
    track.artist = track.artist or cifra.artist
    track.title = track.title or cifra.title
    track.musical_key = cifra.key
    track.cifra_sections = transposed_sections or _sections_payload(parsed, cifra)
    db.commit()


def _sections_payload(parsed, cifra) -> dict:
    return {
        "sections": [
            {
                "name": section.name,
                "occurrences": section.occurrences,
                "lines": [
                    {"text": line.text, "backing_vocal": line.backing_vocal}
                    for line in section.lines
                ],
            }
            for section in parsed.sections
        ],
        "sequence": [
            {
                "name": item.name,
                "section_index": item.section_index,
                "is_repeat": item.is_repeat,
            }
            for item in parsed.sequence
        ],
        "chords": [
            {"line": c.line, "start": c.start, "end": c.end, "chord": c.chord}
            for c in cifra.chords
        ],
    }

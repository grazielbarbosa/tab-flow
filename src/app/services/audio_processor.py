import subprocess
from pathlib import Path
from typing import Any

import librosa
import music21
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.track import Track, TrackStatus

class RetryableAudioError(RuntimeError):
    pass


def run_command(command: list[str], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, check=True, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RetryableAudioError(f"Command timed out: {command[0]}") from exc


def process_audio(track: Track, db: Session) -> dict[str, Any]:
    root = Path(settings.storage_root)
    track_root = root / "tracks" / track.video_id
    raw_dir = track_root / "raw"
    stems_dir = track_root / "stems"
    midi_dir = track_root / "midi"
    output_dir = track_root / "output"
    for directory in (raw_dir, stems_dir, midi_dir, output_dir):
        directory.mkdir(parents=True, exist_ok=True)

    raw_path = raw_dir / f"{track.video_id}.wav"
    track.status = TrackStatus.DOWNLOADING
    db.commit()
    run_command(
        ["yt-dlp", "--extract-audio", "--audio-format", "wav", "--output", str(raw_path), track.youtube_url],
        timeout=settings.subprocess_timeout_seconds,
    )

    track.status = TrackStatus.SEPARATING
    db.commit()
    run_command(
        ["python", "-m", "demucs.separate", "-n", "htdemucs", str(raw_path), "-o", str(stems_dir)],
        timeout=settings.subprocess_timeout_seconds,
    )

    track.status = TrackStatus.TRANSCRIBING
    db.commit()
    audio, sample_rate = librosa.load(str(raw_path), sr=None)
    track.bpm = float(librosa.feature.tempo(y=audio, sr=sample_rate)[0])
    stem_root = stems_dir / "htdemucs" / track.video_id
    midi_paths = []
    for stem in ("bass", "other"):
        stem_midi_dir = midi_dir / stem
        stem_midi_dir.mkdir(parents=True, exist_ok=True)
        run_command(
            ["basic-pitch", str(stem_midi_dir), str(stem_root / f"{stem}.wav")],
            timeout=settings.subprocess_timeout_seconds,
        )
        midi_paths.extend(stem_midi_dir.glob("*.mid"))

    mxl_paths = []
    tabs = []
    for midi_path in midi_paths:
        score = music21.converter.parse(str(midi_path))
        score.insert(0, music21.tempo.MetronomeMark(number=track.bpm))
        mxl_path = output_dir / f"{midi_path.stem}.mxl"
        score.write("musicxml", fp=str(mxl_path))
        mxl_paths.append(mxl_path)
        tabs.append(format_tabs(score))

    return {"raw": raw_path, "midi": midi_paths, "mxl": mxl_paths, "output": output_dir, "tabs": "\n\n".join(tabs)}


def format_tabs(score: music21.stream.Score) -> str:
    notes = [element for element in score.flatten().notes if hasattr(element, "pitch")]
    return " ".join(f"{max(0, note.pitch.midi - 40):02d}" for note in notes)

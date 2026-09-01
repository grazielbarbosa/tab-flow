import subprocess
from pathlib import Path

import librosa
import music21
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.track import Track, TrackStatus


def run_command(command: list[str]) -> None:
    subprocess.run(command, check=True, capture_output=True, text=True)


def process_audio(track: Track, db: Session) -> dict[str, Path]:
    root = Path(settings.storage_root)
    raw_dir = root / "raw"
    stems_dir = root / "stems"
    midi_dir = root / "midi"
    output_dir = root / "output"
    for directory in (raw_dir, stems_dir, midi_dir, output_dir):
        directory.mkdir(parents=True, exist_ok=True)

    raw_path = raw_dir / f"{track.video_id}.wav"
    track.status = TrackStatus.DOWNLOADING
    db.commit()
    run_command(["yt-dlp", "--extract-audio", "--audio-format", "wav", "--output", str(raw_path), track.youtube_url])

    track.status = TrackStatus.SEPARATING
    db.commit()
    run_command(["python", "-m", "demucs.separate", "-n", "htdemucs", str(raw_path), "-o", str(stems_dir)])

    track.status = TrackStatus.TRANSCRIBING
    db.commit()
    _, beat_times = librosa.beat.beat_track(path=str(raw_path))
    track.bpm = float(librosa.feature.tempo(y=librosa.load(str(raw_path), sr=None)[0])[0])
    stem_root = stems_dir / "htdemucs" / track.video_id
    midi_paths = []
    for stem in ("bass", "other"):
        run_command(["basic-pitch", str(midi_dir), str(stem_root / f"{stem}.wav")])
        midi_paths.extend(path for path in midi_dir.glob("*.mid") if path not in midi_paths)

    mxl_paths = []
    tabs = []
    for midi_path in midi_paths:
        score = music21.converter.parse(str(midi_path))
        mxl_path = output_dir / f"{midi_path.stem}.mxl"
        score.write("musicxml", fp=str(mxl_path))
        mxl_paths.append(mxl_path)
        tabs.append(format_tabs(score))

    return {"raw": raw_path, "midi": midi_paths, "mxl": mxl_paths, "output": output_dir, "tabs": "\n\n".join(tabs), "beat_times": beat_times}


def format_tabs(score: music21.stream.Score) -> str:
    notes = [element for element in score.flatten().notes if hasattr(element, "pitch")]
    return " ".join(f"{max(0, note.pitch.midi - 40):02d}" for note in notes)

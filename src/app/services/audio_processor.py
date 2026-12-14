import shutil
import subprocess
from pathlib import Path
from typing import Any

import librosa
import music21
import numpy as np
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.track import Track, TrackStatus
from app.services.tablature import BASS_TUNING, GUITAR_TUNING, Note, TablatureError, generate_tablature


class RetryableAudioError(RuntimeError):
    pass


def storage_paths(video_id: str) -> dict[str, Path]:
    root = Path(settings.storage_root)
    return {
        "raw": root / "raw" / f"{video_id}.wav",
        "stems_out": root / "stems",
        "stems": root / "stems" / video_id,
        "midi": root / "midi" / video_id,
        "output": root / "output" / video_id,
    }


def run_command(command: list[str], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, check=True, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RetryableAudioError(f"Command timed out: {command[0]}") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        raise RuntimeError(f"{command[0]} failed: {detail}") from exc


def download_audio(track: Track, raw_path: Path) -> None:
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    output_template = str(raw_path.with_suffix(".%(ext)s"))
    try:
        result = run_command(
            [
                "yt-dlp",
                "--no-overwrites",
                "--extract-audio",
                "--audio-format",
                "wav",
                "--print",
                "after_move:title",
                "--output",
                output_template,
                track.youtube_url,
            ],
            timeout=settings.subprocess_timeout_seconds,
        )
    except (RetryableAudioError, RuntimeError) as exc:
        raise RetryableAudioError(f"yt-dlp failed for {track.video_id}") from exc

    title = (result.stdout or "").strip().splitlines()
    if title and not track.title:
        track.title = title[-1]


def separate_stems(raw_path: Path, stems_out: Path, stems_dir: Path, video_id: str) -> None:
    stems_out.mkdir(parents=True, exist_ok=True)
    required = ("bass.wav", "vocals.wav", "drums.wav", "other.wav")
    if stems_dir.exists() and all((stems_dir / name).exists() for name in required):
        return

    run_command(
        ["python", "-m", "demucs.separate", "-n", "htdemucs", str(raw_path), "-o", str(stems_out)],
        timeout=settings.subprocess_timeout_seconds,
    )

    demucs_dir = stems_out / "htdemucs" / video_id
    if not demucs_dir.exists():
        raise RuntimeError(f"Demucs did not produce stems at {demucs_dir}")
    stems_dir.mkdir(parents=True, exist_ok=True)
    for wav in demucs_dir.glob("*.wav"):
        shutil.copy2(wav, stems_dir / wav.name)


def transcribe_stems(track: Track, raw_path: Path, stems_dir: Path, midi_dir: Path, output_dir: Path) -> dict[str, Any]:
    midi_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    audio, sample_rate = librosa.load(str(raw_path), sr=None)
    tempo, _beats = librosa.beat.beat_track(y=audio, sr=sample_rate)
    track.bpm = float(np.atleast_1d(tempo)[0])

    midi_paths: list[Path] = []
    for stem in ("bass", "other"):
        stem_wav = stems_dir / f"{stem}.wav"
        if not stem_wav.exists():
            raise RuntimeError(f"Missing stem for transcription: {stem_wav}")
        stem_midi_dir = midi_dir / stem
        stem_midi_dir.mkdir(parents=True, exist_ok=True)
        run_command(
            ["basic-pitch", str(stem_midi_dir), str(stem_wav)],
            timeout=settings.subprocess_timeout_seconds,
        )
        midi_paths.extend(sorted(stem_midi_dir.glob("*.mid")))

    mxl_paths: list[Path] = []
    tabs: list[str] = []
    for midi_path in midi_paths:
        score = music21.converter.parse(str(midi_path))
        score.insert(0, music21.tempo.MetronomeMark(number=track.bpm))
        mxl_path = output_dir / f"{midi_path.stem}.mxl"
        score.write("musicxml", fp=str(mxl_path))
        mxl_paths.append(mxl_path)
        instrument = "Bass" if "bass" in midi_path.parts else "Guitar"
        tabs.append(f"{instrument} ({midi_path.stem})\n{format_tabs(score, bass=instrument == 'Bass')}")

    return {"raw": raw_path, "midi": midi_paths, "mxl": mxl_paths, "output": output_dir, "tabs": "\n\n".join(tabs)}


def process_audio(track: Track, db: Session) -> dict[str, Any]:
    paths = storage_paths(track.video_id)
    for directory in (paths["raw"].parent, paths["stems_out"], paths["midi"], paths["output"]):
        directory.mkdir(parents=True, exist_ok=True)

    track.status = TrackStatus.DOWNLOADING
    db.commit()
    if not paths["raw"].exists():
        download_audio(track, paths["raw"])
        db.commit()

    track.status = TrackStatus.SEPARATING
    db.commit()
    separate_stems(paths["raw"], paths["stems_out"], paths["stems"], track.video_id)

    track.status = TrackStatus.TRANSCRIBING
    db.commit()
    result = transcribe_stems(track, paths["raw"], paths["stems"], paths["midi"], paths["output"])
    db.commit()
    return result


def format_tabs(score: music21.stream.Score, bass: bool = False) -> str:
    """Tablatura ASCII por corda/casa a partir das notas (incl. acordes) do score."""
    notes: list[Note] = []
    for element in score.flatten().notes:
        pitches = getattr(element, "pitches", None) or [element.pitch]
        for pitch in pitches:
            notes.append(
                Note(
                    pitch_midi=pitch.midi,
                    start_beats=float(element.offset),
                    duration_beats=float(element.duration.quarterLength or 1.0),
                )
            )
    if not notes:
        return "(sem notas transcritas)"
    try:
        return generate_tablature(notes, tuning=BASS_TUNING if bass else GUITAR_TUNING)
    except TablatureError as exc:
        return f"(tablatura não gerada: {exc})"

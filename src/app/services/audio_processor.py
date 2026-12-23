import logging
import shutil
import sys
import subprocess
from pathlib import Path
from typing import Any

import librosa
import music21
import numpy as np
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.paths import confined_path, validate_video_id
from app.models.track import Track, TrackStatus
from app.services.tablature import BASS_TUNING, GUITAR_TUNING, Note, TablatureError, generate_tablature

logger = logging.getLogger("tabflow.audio")


class RetryableAudioError(RuntimeError):
    pass


def storage_paths(video_id: str) -> dict[str, Path]:
    validate_video_id(video_id)
    root = Path(settings.storage_root)
    return {
        "raw": confined_path(root, "raw", f"{video_id}.wav"),
        "stems_out": confined_path(root, "stems"),
        "stems": confined_path(root, "stems", video_id),
        "midi": confined_path(root, "midi", video_id),
        "output": confined_path(root, "output", video_id),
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
                sys.executable,
                "-m",
                "yt_dlp",
                "--no-playlist",
                # Tetos de custo (#65): vídeo acima da duração/tamanho é
                # recusado pelo próprio yt-dlp, sem baixar.
                "--match-filter",
                f"duration <= {settings.max_video_duration_seconds}",
                "--max-filesize",
                f"{settings.max_video_filesize_mb}M",
                "--no-overwrites",
                "--extract-audio",
                "--audio-format",
                "wav",
                "--print",
                "after_move:title",
                "--output",
                output_template,
                # Separador: a URL nunca é interpretada como opção.
                "--",
                track.youtube_url,
            ],
            timeout=settings.subprocess_timeout_seconds,
        )
    except (RetryableAudioError, RuntimeError) as exc:
        raise RetryableAudioError(f"yt-dlp failed for {track.video_id}") from exc

    if not raw_path.exists():
        # O yt-dlp sai com código 0 ao pular vídeo fora do match-filter/
        # max-filesize: sem esta conferência, a recusa viraria falha
        # obscura no Demucs. Erro não-retryable: repetir não muda a
        # duração/tamanho do vídeo.
        raise RuntimeError(
            "Vídeo recusado pelos limites de download "
            f"(duração máx. {settings.max_video_duration_seconds}s, "
            f"tamanho máx. {settings.max_video_filesize_mb} MB) "
            "ou sem áudio disponível; nada foi baixado."
        )

    title = (result.stdout or "").strip().splitlines()
    if title and not track.title:
        track.title = title[-1]


def separate_stems(raw_path: Path, stems_out: Path, stems_dir: Path, video_id: str) -> None:
    validate_video_id(video_id)
    stems_out.mkdir(parents=True, exist_ok=True)
    required = ("bass.wav", "vocals.wav", "drums.wav", "other.wav")
    if stems_dir.exists() and all((stems_dir / name).exists() for name in required):
        return

    run_command(
        [sys.executable, "-m", "demucs.separate", "-n", "htdemucs", str(raw_path), "-o", str(stems_out)],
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
        stem_midis = sorted(stem_midi_dir.glob("*.mid"))
        if not stem_midis:
            # A CLI do Basic Pitch captura a própria exceção, imprime o
            # traceback e sai com código 0: sem esta conferência, a falha
            # viraria "sem tablatura" silenciosa (validação #6, 2026-12-17).
            raise RuntimeError(
                f"Basic Pitch não gerou MIDI para o stem {stem} em {stem_midi_dir}"
            )
        midi_paths.extend(stem_midis)

    mxl_paths: list[Path] = []
    tabs: list[str] = []
    notes_by_stem: dict[str, list[dict[str, Any]]] = {}
    for midi_path in midi_paths:
        score = music21.converter.parse(str(midi_path))
        score.insert(0, music21.tempo.MetronomeMark(number=track.bpm))
        mxl_path = output_dir / f"{midi_path.stem}.mxl"
        score.write("musicxml", fp=str(mxl_path))
        mxl_paths.append(mxl_path)
        instrument = "Bass" if "bass" in midi_path.parts else "Guitar"
        tabs.append(f"{instrument} ({midi_path.stem})\n{format_tabs(score, bass=instrument == 'Bass')}")
        stem_name = "bass" if instrument == "Bass" else "other"
        notes_by_stem.setdefault(stem_name, []).extend(
            _score_notes_in_seconds(score, track.bpm)
        )

    return {
        "raw": raw_path,
        "midi": midi_paths,
        "mxl": mxl_paths,
        "output": output_dir,
        "tabs": "\n\n".join(tabs),
        # Notas por stem em segundos: insumo da avaliação de qualidade
        # (#24) sem precisar reler o MIDI. Não vai para o Doc.
        "notes_by_stem": notes_by_stem,
    }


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
    # Análises complementares (#8 solo, #19 harmonia, #24 qualidade):
    # nenhuma derruba o pipeline — falha vira campo vazio/None + log.
    attach_pipeline_analyses(track, result, paths)
    # Tabs persistidas: PDF/republicação/regeneração reusam sem áudio.
    # Só sobrescreve com conteúdo — retranscrição vazia não apaga a boa.
    if result.get("tabs"):
        track.tabs_text = result["tabs"]
    # Marcações automáticas de solo persistidas (#8): republicação,
    # regeneração e PDF reusam sem áudio. Só sobrescreve com conteúdo —
    # detecção vazia/falha (attach devolve []) não apaga as boas,
    # mesmo critério das tabs.
    if result.get("solo_markers"):
        track.solo_markers = result["solo_markers"]
    track.harmony_report = result.get("harmony")
    track.quality_report = result.get("quality")
    db.commit()
    return result


def _sanitize_notes_for_tablature(
    notes: list[Note], tuning: tuple[int, ...], *, bass: bool = False
) -> tuple[list[Note], int]:
    """Remove notas que impediriam a tablatura inteira de ser gerada.

    A transcrição real do Basic Pitch traz outliers (validação #6,
    2026-12-17: baixo com MIDI 23 e 74; stem "other" com acorde de
    8 notas simultâneas e pitch até 103). ``generate_tablature`` é
    estrito de propósito e levanta ``TablatureError``; sem sanitizar,
    um outlier apaga a tablatura da música toda. Aqui, por ataque:
    notas fora do alcance da afinação (casa 0..24) são omitidas e,
    quando o ataque não cabe em cordas distintas, mantém-se um
    subconjunto tocável — no baixo, as notas mais graves (fundamental);
    na guitarra, as mais agudas (linha principal). Retorna as notas
    mantidas e quantas foram omitidas, para o rodapé declarar a perda.
    """
    max_fret = 24
    attacks: dict[float, dict[int, Note]] = {}
    for note in notes:
        by_pitch = attacks.setdefault(note.start_beats, {})
        current = by_pitch.get(note.pitch_midi)
        if current is None or note.duration_beats > current.duration_beats:
            by_pitch[note.pitch_midi] = note

    kept: list[Note] = []
    omitted = 0
    for start in sorted(attacks):
        candidates = sorted(
            attacks[start].values(),
            key=lambda note: note.pitch_midi,
            reverse=not bass,
        )
        used_strings: set[int] = set()
        for note in candidates:
            # Mesmas opções que generate_tablature considera (3 casas
            # mais baixas), para o subconjunto mantido ser atribuível.
            options = sorted(
                (
                    (note.pitch_midi - open_pitch, string)
                    for string, open_pitch in enumerate(tuning)
                    if 0 <= note.pitch_midi - open_pitch <= max_fret
                )
            )[:3]
            chosen = next(
                (string for _, string in options if string not in used_strings),
                None,
            )
            if chosen is None:
                omitted += 1
                continue
            used_strings.add(chosen)
            kept.append(note)
    return kept, omitted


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
    tuning = BASS_TUNING if bass else GUITAR_TUNING
    playable, omitted = _sanitize_notes_for_tablature(notes, tuning, bass=bass)
    if not playable:
        return "(tablatura não gerada: nenhuma nota dentro do alcance do instrumento)"
    try:
        tab = generate_tablature(playable, tuning=tuning)
    except TablatureError as exc:
        return f"(tablatura não gerada: {exc})"
    if omitted:
        tab += (
            f"\n({omitted} nota(s) da transcrição omitida(s) por estarem fora "
            "do alcance do instrumento ou excederem as cordas no ataque)"
        )
    return tab


# ---------------------------------------------------------------------------
# Análises complementares: solo (#8), harmonia (#19), qualidade (#24)
# ---------------------------------------------------------------------------

def _score_notes_in_seconds(score: Any, bpm: float | None) -> list[dict[str, Any]]:
    """Notas do score music21 em segundos (offset em beats × 60/bpm).

    O Basic Pitch gera MIDI sem andamento próprio; o pipeline já injeta
    o BPM detectado no score, então beats -> segundos usa esse BPM.
    Sem BPM válido, assume 120 (a qualidade fica aproximada, declarado
    no relatório pela duração total).
    """
    seconds_per_beat = 60.0 / bpm if bpm and bpm > 0 else 0.5
    notes: list[dict[str, Any]] = []
    for element in score.flatten().notes:
        pitches = getattr(element, "pitches", None) or [element.pitch]
        start = float(element.offset) * seconds_per_beat
        duration = float(element.duration.quarterLength or 0.0) * seconds_per_beat
        for pitch in pitches:
            notes.append(
                {
                    "pitch_midi": int(pitch.midi),
                    "start_s": round(start, 4),
                    "end_s": round(start + duration, 4),
                }
            )
    return notes


def _cifra_chords(cifra_sections: dict | None) -> list[str]:
    """Acordes únicos da cifra (reusa o extrator dos diagramas, #20)."""
    try:
        from app.services.chord_diagrams import extract_unique_chords

        return extract_unique_chords(cifra_sections)
    except Exception:
        chords: list[str] = []
        for entry in (cifra_sections or {}).get("chords") or []:
            name = entry.get("chord") if isinstance(entry, dict) else None
            if name and name not in chords:
                chords.append(str(name))
        return chords


def harmony_analysis(
    raw_path: Path,
    *,
    cifra_sections: dict | None = None,
    cifra_key: str | None = None,
) -> dict[str, Any] | None:
    """Tom/acordes do áudio × cifra (#19). ``None`` em qualquer falha.

    Croma via librosa (import tardio): ``chroma_cqt`` no áudio bruto,
    quadros transpostos para listas. A comparação usa o tom de
    execução quando as seções já foram transpostas (#15) — quem chama
    passa ``cifra_key`` já resolvido.
    """
    try:
        import librosa as _librosa

        from app.services.audio_harmony import (
            aggregate_chroma,
            compare_with_cifra,
            detect_key,
            estimate_chords,
        )

        audio, sample_rate = _librosa.load(str(raw_path), sr=22050, mono=True)
        hop_length = 2048
        chroma = _librosa.feature.chroma_cqt(
            y=audio, sr=sample_rate, hop_length=hop_length
        )
        frames = [[float(v) for v in frame] for frame in chroma.T.tolist()]
        if not frames:
            return None
        frame_duration = hop_length / float(sample_rate)
        key_estimate = detect_key(aggregate_chroma(frames))
        detected_chords = estimate_chords(frames, frame_duration)
        report = compare_with_cifra(
            key_estimate,
            cifra_key,
            detected_chords,
            _cifra_chords(cifra_sections),
        )
        return {
            "detected_key": key_estimate.key,
            "detected_mode": key_estimate.mode,
            "confidence": round(key_estimate.confidence, 3),
            "alternative_key": (
                key_estimate.alternative.key if key_estimate.alternative else None
            ),
            "cifra_key": cifra_key,
            "key_match": report.key_match,
            "related_key": report.related_key,
            "transposition_semitones": report.transposition_semitones,
            "missing_in_audio": list(report.missing_in_audio),
            "extra_in_audio": list(report.extra_in_audio),
            "divergences": list(report.divergences),
            "observations": list(report.observations),
            "text": report.text,
            "chords": [
                {"start": round(start, 2), "end": round(end, 2), "chord": chord}
                for start, end, chord in detected_chords
            ],
        }
    except Exception:
        logger.exception("Análise de harmonia falhou para %s; seguindo sem.", raw_path)
        return None


def quality_analysis(
    notes_by_stem: dict[str, list[dict[str, Any]]] | None,
    *,
    audio_duration_s: float | None = None,
) -> dict[str, Any] | None:
    """Score de qualidade por stem (#24). ``None`` em qualquer falha.

    Baixo e guitarra/"other" avaliados separados (alcances distintos);
    ``score`` geral é o menor dos stems — o elo fraco manda na revisão.
    Sem linha do tempo de acordes alinhada, o encaixe harmônico fica
    de fora (calibração/alinhamento são da validação #6).
    """
    try:
        from app.services.transcription_quality import (
            BASS_RANGE,
            GUITAR_RANGE,
            QualityThresholds,
            evaluate_transcription,
        )

        stems: dict[str, Any] = {}
        for stem, notes in (notes_by_stem or {}).items():
            thresholds = QualityThresholds(
                instrument_range=BASS_RANGE if stem == "bass" else GUITAR_RANGE
            )
            report = evaluate_transcription(
                notes,
                audio_duration_s=audio_duration_s,
                thresholds=thresholds,
            )
            stems[stem] = {**report.to_dict(), "summary": report.summary()}
        if not stems:
            return None
        worst = min(stems.values(), key=lambda item: item["score"])
        return {
            "score": worst["score"],
            "band": worst["band"],
            "stems": stems,
        }
    except Exception:
        logger.exception("Avaliação de qualidade falhou; seguindo sem.")
        return None


def _audio_duration_seconds(raw_path: Path) -> float | None:
    try:
        import librosa as _librosa

        return float(_librosa.get_duration(path=str(raw_path)))
    except Exception:
        return None


def attach_pipeline_analyses(
    track: Track, result: dict[str, Any], paths: dict[str, Path]
) -> dict[str, Any]:
    """Preenche solo_markers/harmony/quality no result, sem derrubar."""
    # #8 — solo pelo stem vocal (attach já é tolerante a falha).
    try:
        from app.services.solo_pipeline import attach_solo_markers

        attach_solo_markers(
            result, paths["stems"] / "vocals.wav", track.cifra_sections
        )
    except Exception:
        logger.exception("Detecção de solo indisponível; seguindo sem marcações.")
        result.setdefault("solo_markers", [])
    # #19 — harmonia do áudio bruto × cifra (tom de execução se houver).
    result["harmony"] = harmony_analysis(
        paths["raw"],
        cifra_sections=track.cifra_sections,
        cifra_key=track.execution_key or track.musical_key,
    )
    # #24 — qualidade das notas transcritas por stem.
    result["quality"] = quality_analysis(
        result.get("notes_by_stem"),
        audio_duration_s=_audio_duration_seconds(paths["raw"]),
    )
    return result

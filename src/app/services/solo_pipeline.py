"""Solo instrumental no pipeline de áudio (issue #8, integração).

Liga o stem ``vocals.wav`` do Demucs à detecção pura de
``app.services.solo_detection``: calcula a série de RMS do stem,
detecta intervalos longos sem voz, posiciona cada solo na sequência de
seções da cifra e devolve as marcações no formato que o
``doc_builder`` aceita (``result["solo_markers"]``).

Onde ligar (ver INTEGRACAO.md da entrega):

- ``audio_processor.process_audio``: depois de ``separate_stems`` e
  ``transcribe_stems``, antes de retornar o ``result``::

      from app.services.solo_pipeline import attach_solo_markers
      attach_solo_markers(result, paths["stems"] / "vocals.wav",
                          track.cifra_sections)

  (ou em ``worker/tasks.process_track_pipeline``, logo após
  ``process_audio``, se preferir manter o audio_processor intocado —
  nesse caso o caminho do stem precisa vir no ``result``).

Sem Demucs/librosa aqui: WAV PCM é lido com a stdlib (``wave`` +
``array``), em blocos, mono ou estéreo. Se o arquivo não for PCM
legível pela stdlib (ex.: float), tenta ``librosa`` quando disponível.
Falha na detecção nunca derruba o pipeline: ``attach_solo_markers``
registra o erro e segue com lista vazia (``strict=True`` relança).
"""

from __future__ import annotations

import array
import logging
import math
import wave
from pathlib import Path
from typing import Any, Iterable, Sequence

from app.services.solo_detection import (
    EnergyFrame,
    SectionTiming,
    detect_solo_intervals,
    place_solos,
)

logger = logging.getLogger(__name__)

DEFAULT_FRAME_SECONDS = 0.25
_READ_BLOCK_FRAMES = 65536


def rms_frames(
    samples: Iterable[float],
    sample_rate: int,
    *,
    frame_seconds: float = DEFAULT_FRAME_SECONDS,
) -> list[EnergyFrame]:
    """RMS por janela (sem sobreposição) de amostras mono em [-1, 1]."""
    if sample_rate <= 0 or frame_seconds <= 0:
        raise ValueError("sample_rate e frame_seconds devem ser positivos.")
    window = max(1, round(sample_rate * frame_seconds))
    frames: list[EnergyFrame] = []
    buffer: list[float] = []
    for sample in samples:
        buffer.append(float(sample))
        if len(buffer) >= window:
            frames.append(_rms_frame(buffer, len(frames) * frame_seconds))
            buffer = []
    if buffer:
        frames.append(_rms_frame(buffer, len(frames) * frame_seconds))
    return frames


def _rms_frame(samples: Sequence[float], timestamp: float) -> EnergyFrame:
    mean_square = sum(sample * sample for sample in samples) / len(samples)
    return EnergyFrame(timestamp=timestamp, energy=math.sqrt(mean_square))


def _pcm_to_floats(raw: bytes, sampwidth: int) -> array.array:
    """Bytes PCM little-endian -> amostras float em [-1, 1]."""
    if sampwidth == 1:  # 8 bits é unsigned
        return array.array("f", ((byte - 128) / 128.0 for byte in raw))
    if sampwidth == 2:
        values = array.array("h")
        values.frombytes(raw[: len(raw) - len(raw) % 2])
        return array.array("f", (value / 32768.0 for value in values))
    if sampwidth == 3:
        floats = array.array("f")
        for offset in range(0, len(raw) - 2, 3):
            value = int.from_bytes(raw[offset : offset + 3], "little", signed=True)
            floats.append(value / 8388608.0)
        return floats
    if sampwidth == 4:
        values = array.array("i")
        values.frombytes(raw[: len(raw) - len(raw) % 4])
        return array.array("f", (value / 2147483648.0 for value in values))
    raise ValueError(f"Largura de amostra WAV não suportada: {sampwidth} bytes.")


def rms_frames_from_wav(
    path: str | Path,
    *,
    frame_seconds: float = DEFAULT_FRAME_SECONDS,
) -> tuple[list[EnergyFrame], float]:
    """(frames de RMS, duração total em s) do WAV, lido em blocos.

    Estéreo/multicanal: o RMS da janela usa todos os canais (energia
    média por amostra), sem precisar de downmix prévio.
    """
    try:
        return _rms_frames_wave(Path(path), frame_seconds)
    except (wave.Error, EOFError, ValueError):
        return _rms_frames_librosa(Path(path), frame_seconds)


def _rms_frames_wave(
    path: Path, frame_seconds: float
) -> tuple[list[EnergyFrame], float]:
    with wave.open(str(path), "rb") as wav:
        channels = wav.getnchannels()
        sampwidth = wav.getsampwidth()
        sample_rate = wav.getframerate()
        total_frames = wav.getnframes()
        if channels <= 0 or sample_rate <= 0:
            raise ValueError(f"WAV inválido: {path}")
        window = max(1, round(sample_rate * frame_seconds))  # frames de áudio/janela
        frames: list[EnergyFrame] = []
        pending = array.array("f")
        while True:
            raw = wav.readframes(_READ_BLOCK_FRAMES)
            if not raw:
                break
            pending.extend(_pcm_to_floats(raw, sampwidth))
            window_samples = window * channels
            while len(pending) >= window_samples:
                chunk = pending[:window_samples]
                del pending[:window_samples]
                frames.append(_rms_frame(chunk, len(frames) * frame_seconds))
        if pending:
            frames.append(_rms_frame(pending, len(frames) * frame_seconds))
    duration = total_frames / sample_rate if sample_rate else 0.0
    return frames, duration


def _rms_frames_librosa(
    path: Path, frame_seconds: float
) -> tuple[list[EnergyFrame], float]:
    try:
        import librosa
    except ImportError as exc:
        raise ValueError(
            f"Não foi possível ler {path} como WAV PCM e librosa não está "
            "disponível para o fallback."
        ) from exc
    samples, sample_rate = librosa.load(str(path), sr=None, mono=True)
    duration = len(samples) / sample_rate if sample_rate else 0.0
    return rms_frames(samples, sample_rate, frame_seconds=frame_seconds), duration


def sequence_names(cifra_sections: dict | None) -> list[str]:
    """Nomes das seções na ordem da música (sequence; senão sections)."""
    data = cifra_sections or {}
    sequence = data.get("sequence") or []
    if sequence:
        return [str(item.get("name") or "Seção") for item in sequence]
    return [str(section.get("name") or "Seção") for section in data.get("sections") or []]


def detect_solo_markers(
    vocals_path: str | Path,
    cifra_sections: dict | None = None,
    *,
    section_times: Sequence[SectionTiming | tuple[float, float]] | None = None,
    include_intro_outro: bool = False,
    frame_seconds: float = DEFAULT_FRAME_SECONDS,
    **detect_kwargs: Any,
) -> list[dict[str, Any]]:
    """Marcações de solo prontas para ``result["solo_markers"]``.

    Cada marcação: ``{"insertion_index", "label", "kind", "start",
    "end", "confidence"}`` — o doc_builder usa os dois primeiros; os
    demais servem para log/revisão (sem timestamps no Doc).
    Intro/outro longos só entram com ``include_intro_outro=True``
    (rótulos ``[Intro instrumental]``/``[Final instrumental]``), porque
    a cifra normalmente já nomeia essas seções.
    """
    frames, duration = rms_frames_from_wav(vocals_path, frame_seconds=frame_seconds)
    intervals = detect_solo_intervals(
        frames,
        hop_seconds=frame_seconds,
        total_duration=duration or None,
        **detect_kwargs,
    )
    if not include_intro_outro:
        intervals = [interval for interval in intervals if interval.kind == "solo"]
    placements = place_solos(
        intervals,
        sequence_names(cifra_sections),
        section_times=section_times,
        total_duration=duration or None,
    )
    labels = {
        "solo": "[Solo]",
        "intro": "[Intro instrumental]",
        "outro": "[Final instrumental]",
    }
    return [
        {
            "insertion_index": placement.insertion_index,
            "label": labels.get(placement.interval.kind, "[Solo]"),
            "kind": placement.interval.kind,
            "start": round(placement.interval.start, 2),
            "end": round(placement.interval.end, 2),
            "confidence": placement.confidence,
        }
        for placement in placements
    ]


def attach_solo_markers(
    result: dict[str, Any],
    vocals_path: str | Path,
    cifra_sections: dict | None = None,
    *,
    strict: bool = False,
    **kwargs: Any,
) -> dict[str, Any]:
    """Preenche ``result["solo_markers"]`` sem derrubar o pipeline.

    Stem ausente/ilegível ou qualquer falha de detecção vira lista
    vazia + log (a tablatura e o Doc seguem sem marcação automática;
    a manual da #18 continua valendo). ``strict=True`` relança, para
    testes e depuração.
    """
    try:
        result["solo_markers"] = detect_solo_markers(
            vocals_path, cifra_sections, **kwargs
        )
    except Exception:
        if strict:
            raise
        logger.exception(
            "Detecção de solo falhou para %s; seguindo sem marcações.",
            vocals_path,
        )
        result["solo_markers"] = []
    return result

"""Integração do solo no pipeline (issue #8) com WAV sintético.

Sem Demucs/librosa: o stem vocal é um WAV PCM gerado aqui (tom =
"voz", silêncio = solo), lido pela stdlib.
"""

import math
import struct
import wave
from pathlib import Path

import pytest

from app.services.solo_pipeline import (
    attach_solo_markers,
    detect_solo_markers,
    rms_frames,
    rms_frames_from_wav,
    sequence_names,
)

SAMPLE_RATE = 8000
CIFRA = {
    "sections": [{"name": n} for n in ("Intro", "Estrofe", "Refrão")],
    "sequence": [
        {"name": n, "section_index": i, "is_repeat": False}
        for i, n in enumerate(("Intro", "Estrofe", "Refrão"))
    ],
}


def write_wav(path: Path, trechos, channels=1):
    """trechos: lista de (duração_s, amplitude); amplitude 0 = silêncio."""
    frames = bytearray()
    for duration, amplitude in trechos:
        for index in range(round(duration * SAMPLE_RATE)):
            value = int(32767 * amplitude * math.sin(2 * math.pi * 440 * index / SAMPLE_RATE))
            frames += struct.pack("<h", value) * channels
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(bytes(frames))
    return path


def test_rms_frames_janelas():
    frames = rms_frames([1.0] * 8000 + [0.0] * 8000, SAMPLE_RATE, frame_seconds=0.5)
    assert [round(f.energy, 3) for f in frames] == [1.0, 1.0, 0.0, 0.0]
    assert [f.timestamp for f in frames] == [0.0, 0.5, 1.0, 1.5]


def test_solo_no_meio_vira_marcacao(tmp_path):
    vocals = write_wav(tmp_path / "vocals.wav", [(20, 0.5), (15, 0.0), (20, 0.5)])
    markers = detect_solo_markers(vocals, CIFRA)
    assert len(markers) == 1
    marker = markers[0]
    assert marker["label"] == "[Solo]"
    assert marker["kind"] == "solo"
    assert marker["start"] == pytest.approx(20, abs=1)
    assert marker["end"] == pytest.approx(35, abs=1)
    # Meio do solo ~27,5s de 55s -> metade da sequência de 3 itens.
    assert 1 <= marker["insertion_index"] <= 2
    assert marker["confidence"] == "low"  # sem tempos por seção


def test_com_tempos_de_secao_confianca_alta(tmp_path):
    vocals = write_wav(tmp_path / "vocals.wav", [(20, 0.5), (15, 0.0), (20, 0.5)])
    markers = detect_solo_markers(
        vocals, CIFRA, section_times=[(0, 10), (10, 35), (35, 55)]
    )
    assert markers[0]["insertion_index"] == 2  # antes do Refrão
    assert markers[0]["confidence"] == "high"


def test_sem_solo_e_intro_fora_por_padrao(tmp_path):
    vocals = write_wav(tmp_path / "vocals.wav", [(15, 0.0), (40, 0.5)])
    assert detect_solo_markers(vocals, CIFRA) == []
    markers = detect_solo_markers(vocals, CIFRA, include_intro_outro=True)
    assert [(m["kind"], m["label"], m["insertion_index"]) for m in markers] == [
        ("intro", "[Intro instrumental]", 0)
    ]


def test_estereo_e_duracao(tmp_path):
    vocals = write_wav(
        tmp_path / "vocals.wav", [(10, 0.5), (12, 0.0), (10, 0.5)], channels=2
    )
    frames, duration = rms_frames_from_wav(vocals, frame_seconds=0.25)
    assert duration == pytest.approx(32, abs=0.1)
    assert len(frames) == 128
    assert max(f.energy for f in frames) > 0.3
    assert min(f.energy for f in frames) == 0.0
    assert len(detect_solo_markers(vocals, CIFRA)) == 1


def test_attach_nao_derruba_pipeline(tmp_path):
    result = {"tabs": "..."}
    attach_solo_markers(result, tmp_path / "nao-existe.wav", CIFRA)
    assert result["solo_markers"] == []
    with pytest.raises(Exception):
        attach_solo_markers({}, tmp_path / "nao-existe.wav", CIFRA, strict=True)


def test_attach_preenche_result(tmp_path):
    vocals = write_wav(tmp_path / "vocals.wav", [(20, 0.5), (15, 0.0), (20, 0.5)])
    result = attach_solo_markers({"tabs": "x"}, vocals, CIFRA)
    assert [m["label"] for m in result["solo_markers"]] == ["[Solo]"]


def test_sem_cifra_marcacao_no_inicio(tmp_path):
    vocals = write_wav(tmp_path / "vocals.wav", [(20, 0.5), (15, 0.0), (20, 0.5)])
    markers = detect_solo_markers(vocals, None)
    assert markers[0]["insertion_index"] == 0
    assert sequence_names(None) == []
    assert sequence_names(CIFRA) == ["Intro", "Estrofe", "Refrão"]

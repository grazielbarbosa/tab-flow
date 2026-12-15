"""Solo (#8) + harmonia (#19) + qualidade (#24) no pipeline.

Sem Demucs/librosa/music21 reais: dependências pesadas do
``audio_processor`` são stubadas antes do import e o croma vem de um
librosa falso; o stem vocal é um WAV sintético (tom = voz, silêncio =
solo). Os módulos puros (audio_harmony, transcription_quality,
solo_pipeline, chord_diagrams) são os reais do repositório.
"""

import json
import math
import struct
import sys
import types
import wave
from pathlib import Path

import pytest


def _install_stubs():
    for name in ("librosa", "music21", "numpy"):
        sys.modules.setdefault(name, types.ModuleType(name))
    music21 = sys.modules["music21"]
    if not hasattr(music21, "stream"):
        music21.stream = types.SimpleNamespace(Score=object)
    sqlalchemy = types.ModuleType("sqlalchemy")
    orm = types.ModuleType("sqlalchemy.orm")
    orm.Session = object
    sqlalchemy.orm = orm
    sys.modules.setdefault("sqlalchemy", sqlalchemy)
    sys.modules.setdefault("sqlalchemy.orm", orm)

    config = types.ModuleType("app.core.config")
    config.settings = types.SimpleNamespace(
        storage_root="/tmp", subprocess_timeout_seconds=60
    )
    sys.modules.setdefault("app.core.config", config)

    track_mod = types.ModuleType("app.models.track")

    class TrackStatus:
        DOWNLOADING = "DOWNLOADING"
        SEPARATING = "SEPARATING"
        TRANSCRIBING = "TRANSCRIBING"

    track_mod.Track = object
    track_mod.TrackStatus = TrackStatus
    sys.modules.setdefault("app.models.track", track_mod)

    tablature = types.ModuleType("app.services.tablature")
    tablature.BASS_TUNING = tablature.GUITAR_TUNING = ()
    tablature.Note = object

    class TablatureError(Exception):
        pass

    tablature.TablatureError = TablatureError
    tablature.generate_tablature = lambda *a, **k: ""
    sys.modules.setdefault("app.services.tablature", tablature)


# Snapshot de sys.modules: os stubs acima valem só para importar o módulo
# sob teste; restaurar depois evita poluir a coleta dos demais testes
# (ex.: stub de fastapi quebrando `from fastapi import FastAPI` alheio).
_saved_modules = dict(sys.modules)

_install_stubs()
sys.modules.pop("app.services.audio_processor", None)  # reimporta sob os stubs

from app.services import audio_processor  # noqa: E402

for _name in list(sys.modules):
    if _name not in _saved_modules:
        del sys.modules[_name]
sys.modules.update(_saved_modules)
del _saved_modules


def _write_wav(path: Path, segments, sample_rate=8000):
    """segments: [(segundos, amplitude)] tom de 440 Hz ou silêncio."""
    frames = b""
    for seconds, amplitude in segments:
        count = int(seconds * sample_rate)
        frames += b"".join(
            struct.pack(
                "<h",
                int(amplitude * 32767 * math.sin(2 * math.pi * 440 * i / sample_rate)),
            )
            for i in range(count)
        )
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(frames)


class _FakeChroma:
    """Matriz 12×N com .T.tolist() como o numpy do librosa."""

    def __init__(self, frames):
        self._frames = frames  # lista de vetores 12D

    @property
    def T(self):
        return self

    def tolist(self):
        return self._frames


def _fake_librosa(chroma_frames, duration=30.0):
    module = types.ModuleType("librosa")
    module.load = lambda path, sr=None, mono=True: ([0.0] * 100, sr or 22050)
    module.get_duration = lambda path=None: duration
    feature = types.SimpleNamespace(
        chroma_cqt=lambda y, sr, hop_length: _FakeChroma(chroma_frames)
    )
    module.feature = feature
    return module


def _c_major_frames(count=60):
    frame = [0.0] * 12
    for pc, weight in ((0, 1.0), (4, 0.8), (7, 0.9), (2, 0.3), (9, 0.4)):
        frame[pc] = weight
    return [list(frame) for _ in range(count)]


def _track(**overrides):
    base = dict(
        cifra_sections={
            "sections": [
                {"name": "Verso", "lines": [{"text": "C  G"}]},
                {"name": "Refrão", "lines": [{"text": "Am  F"}]},
            ],
            "sequence": [
                {"name": "Verso", "section_index": 0, "is_repeat": False},
                {"name": "Refrão", "section_index": 1, "is_repeat": False},
            ],
            "chords": [{"chord": "C"}, {"chord": "G"}, {"chord": "Am"}, {"chord": "F"}],
        },
        musical_key="C",
        execution_key=None,
    )
    base.update(overrides)
    return types.SimpleNamespace(**base)


def test_harmony_analysis_detects_key_and_compares(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "librosa", _fake_librosa(_c_major_frames()))
    raw = tmp_path / "raw.wav"
    raw.write_bytes(b"fake")
    track = _track()
    result = audio_processor.harmony_analysis(
        raw, cifra_sections=track.cifra_sections, cifra_key="C"
    )
    assert result is not None
    assert result["detected_key"] == "C"
    assert result["key_match"] is True
    assert result["chords"] and result["chords"][0]["chord"] == "C"
    json.dumps(result)  # serializável para a coluna JSON


def test_harmony_analysis_failure_returns_none(tmp_path, monkeypatch):
    broken = types.ModuleType("librosa")

    def explode(*args, **kwargs):
        raise RuntimeError("sem librosa")

    broken.load = explode
    monkeypatch.setitem(sys.modules, "librosa", broken)
    assert audio_processor.harmony_analysis(tmp_path / "x.wav") is None


def test_quality_analysis_per_stem(tmp_path):
    notes = {
        "bass": [
            {"pitch_midi": 36 + i % 5, "start_s": i * 0.5, "end_s": i * 0.5 + 0.4}
            for i in range(40)
        ],
        "other": [
            {"pitch_midi": 60 + i % 7, "start_s": i * 0.5, "end_s": i * 0.5 + 0.4}
            for i in range(40)
        ],
    }
    result = audio_processor.quality_analysis(notes, audio_duration_s=20.0)
    assert result is not None
    assert set(result["stems"]) == {"bass", "other"}
    assert result["score"] == min(s["score"] for s in result["stems"].values())
    assert result["band"] in {"boa", "revisar", "ruim"}
    json.dumps(result)


def test_quality_analysis_empty_returns_none():
    assert audio_processor.quality_analysis({}) is None
    assert audio_processor.quality_analysis(None) is None


def test_score_notes_in_seconds():
    def element(offset, quarter, midis):
        return types.SimpleNamespace(
            offset=offset,
            duration=types.SimpleNamespace(quarterLength=quarter),
            pitches=[types.SimpleNamespace(midi=m) for m in midis],
            pitch=types.SimpleNamespace(midi=midis[0]),
        )

    score = types.SimpleNamespace(
        flatten=lambda: types.SimpleNamespace(
            notes=[element(0, 1, [60]), element(2, 0.5, [64, 67])]
        )
    )
    notes = audio_processor._score_notes_in_seconds(score, bpm=120)
    assert notes[0] == {"pitch_midi": 60, "start_s": 0.0, "end_s": 0.5}
    assert notes[1]["start_s"] == 1.0 and notes[1]["end_s"] == 1.25
    assert len(notes) == 3


def test_attach_pipeline_analyses_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "librosa", _fake_librosa(_c_major_frames()))
    stems = tmp_path / "stems"
    stems.mkdir()
    # voz 10s, silêncio 8s (solo), voz 10s
    _write_wav(stems / "vocals.wav", [(10, 0.7), (8, 0.0), (10, 0.7)])
    raw = tmp_path / "raw.wav"
    raw.write_bytes(b"fake")
    result = {
        "tabs": "",
        "notes_by_stem": {
            "other": [
                {"pitch_midi": 60, "start_s": i * 0.5, "end_s": i * 0.5 + 0.4}
                for i in range(40)
            ]
        },
    }
    paths = {"raw": raw, "stems": stems}
    audio_processor.attach_pipeline_analyses(_track(), result, paths)
    assert result["solo_markers"], "silêncio longo no vocal deveria virar [Solo]"
    assert result["solo_markers"][0]["label"] == "[Solo]"
    assert result["harmony"]["detected_key"] == "C"
    assert result["quality"]["stems"]["other"]["metrics"]["note_count"] == 40
    json.dumps(
        {k: result[k] for k in ("solo_markers", "harmony", "quality")}
    )


def test_attach_pipeline_analyses_never_raises(tmp_path, monkeypatch):
    broken = types.ModuleType("librosa")
    broken.load = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
    broken.get_duration = lambda path=None: (_ for _ in ()).throw(RuntimeError("x"))
    monkeypatch.setitem(sys.modules, "librosa", broken)
    result = {"notes_by_stem": {}}
    paths = {"raw": tmp_path / "nada.wav", "stems": tmp_path}
    audio_processor.attach_pipeline_analyses(_track(), result, paths)
    assert result["solo_markers"] == []
    assert result["harmony"] is None
    assert result["quality"] is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

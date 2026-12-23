"""Regressões da validação ponta a ponta com música real (issue #6).

Em 2026-12-17, com "Colossenses e Suas Linhas de Amor" (fhop music),
a tablatura dos dois stems falhou inteira: o Basic Pitch detectou
outliers fora do alcance (baixo MIDI 23/74; "other" com acorde de
8 notas e pitch até 103) e ``generate_tablature`` é estrito.
Também ficou registrado que a CLI do Basic Pitch sai com código 0
mesmo quando falha — sem conferência, a falha viraria silêncio.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import audio_processor as ap


class _Pitch:
    def __init__(self, midi):
        self.midi = midi


class _Element:
    def __init__(self, midis, offset):
        self.pitches = [_Pitch(midi) for midi in midis]
        self.offset = offset
        self.duration = SimpleNamespace(quarterLength=1.0)


class _Score:
    def __init__(self, elements):
        self._elements = elements

    def flatten(self):
        return SimpleNamespace(notes=self._elements)


def test_tablatura_baixo_ignora_outliers_fora_do_alcance():
    score = _Score(
        [
            _Element([23], 0.0),  # abaixo do E1 do baixo
            _Element([28], 1.0),  # E1 solto
            _Element([33], 2.0),  # A1 solto
            _Element([74], 3.0),  # acima da casa 24 da corda G
        ]
    )
    tab = ap.format_tabs(score, bass=True)
    assert "não gerada" not in tab
    assert "2 nota(s) da transcrição omitida(s)" in tab


def test_tablatura_guitarra_acorde_maior_que_as_cordas():
    # Oito notas simultâneas (caso real do stem "other"): mantém as
    # seis tocáveis mais agudas em vez de perder a tablatura toda.
    score = _Score(
        [
            _Element([86, 74, 71, 64, 62, 59, 50, 47], 0.0),
            _Element([64], 1.0),
        ]
    )
    tab = ap.format_tabs(score, bass=False)
    assert "não gerada" not in tab
    assert "omitida(s)" in tab


def test_tablatura_sem_nota_tocavel_declara():
    score = _Score([_Element([20], 0.0)])
    assert "nenhuma nota dentro do alcance" in ap.format_tabs(score, bass=True)


def test_basic_pitch_sem_midi_levanta_erro(monkeypatch, tmp_path):
    stems = tmp_path / "stems"
    stems.mkdir()
    (stems / "bass.wav").write_bytes(b"fake")
    (stems / "other.wav").write_bytes(b"fake")
    monkeypatch.setattr(
        ap,
        "librosa",
        SimpleNamespace(
            load=lambda path, sr=None: ([0.0], 22050),
            beat=SimpleNamespace(beat_track=lambda y, sr: (120.0, [])),
        ),
    )
    # CLI "succeeds" (exit 0) but produces no MIDI, as basic-pitch does
    # when it catches its own exception.
    monkeypatch.setattr(ap, "run_command", lambda command, timeout=None: None)
    track = SimpleNamespace(bpm=None)
    with pytest.raises(RuntimeError, match="não gerou MIDI"):
        ap.transcribe_stems(
            track,
            tmp_path / "raw.wav",
            stems,
            tmp_path / "midi",
            tmp_path / "output",
        )


def test_download_e_demucs_usam_o_python_do_processo(monkeypatch, tmp_path):
    commands = []

    def fake_run(command, timeout=None):
        commands.append(command)
        if "--output" in command:
            # download_audio confere o arquivo gerado (#65).
            template = command[command.index("--output") + 1]
            Path(template.replace("%(ext)s", "wav")).write_bytes(b"fake")
        return SimpleNamespace(stdout="Título\n")

    monkeypatch.setattr(ap, "run_command", fake_run)
    track = SimpleNamespace(
        youtube_url="https://www.youtube.com/watch?v=MeX0yHMs9Nk",
        video_id="MeX0yHMs9Nk",
        title=None,
    )
    ap.download_audio(track, tmp_path / "raw" / "MeX0yHMs9Nk.wav")
    assert commands[0][:3] == [sys.executable, "-m", "yt_dlp"]

    stems_out = tmp_path / "stems"
    demucs_dir = stems_out / "htdemucs" / "MeX0yHMs9Nk"
    demucs_dir.mkdir(parents=True)
    for name in ("bass.wav", "vocals.wav", "drums.wav", "other.wav"):
        (demucs_dir / name).write_bytes(b"fake")
    ap.separate_stems(
        tmp_path / "raw.wav", stems_out, stems_out / "MeX0yHMs9Nk", "MeX0yHMs9Nk"
    )
    assert commands[1][:3] == [sys.executable, "-m", "demucs.separate"]

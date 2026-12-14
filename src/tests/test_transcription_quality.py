"""Testes sintéticos da avaliação de qualidade da transcrição (#24)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.transcription_quality import (  # noqa: E402
    ChordSpan,
    DetectedNote,
    QualityThresholds,
    chord_pitch_classes,
    evaluate_transcription,
    notes_from_beats,
    pitch_name,
)


def _melody(pitches, step=0.5, duration=0.45, confidence=None):
    return [
        DetectedNote(p, i * step, i * step + duration, confidence)
        for i, p in enumerate(pitches)
    ]


# Escala de Sol maior subindo e descendo: linha plausível, ~2 notas/s.
_GOOD_PITCHES = [55, 57, 59, 60, 62, 64, 66, 67, 66, 64, 62, 60] * 4


def test_transcricao_boa_tem_score_alto_e_faixa_boa():
    report = evaluate_transcription(
        _melody(_GOOD_PITCHES, confidence=0.9), audio_duration_s=24.0
    )
    assert report.band == "boa"
    assert report.score >= 75
    assert report.metrics["note_count"] == len(_GOOD_PITCHES)
    assert report.metrics["pitch_min_name"] == "G3"
    assert report.metrics["pitch_max_name"] == "G4"
    assert report.metrics["coverage_ratio"] > 0.8
    assert report.subscores["confianca"] >= 90


def test_sem_notas_e_ruim_com_aviso_acionavel():
    report = evaluate_transcription([], audio_duration_s=180.0)
    assert report.score == 0
    assert report.band == "ruim"
    assert any("Nenhuma nota" in w for w in report.warnings)


def test_notas_muito_curtas_derrubam_plausibilidade():
    notes = _melody(_GOOD_PITCHES)
    artefatos = [
        DetectedNote(80 + (i % 5), i * 0.5 + 0.46, i * 0.5 + 0.48)
        for i in range(len(_GOOD_PITCHES))
    ]
    report = evaluate_transcription(notes + artefatos, audio_duration_s=24.0)
    assert report.metrics["very_short_ratio"] > 0.4
    assert report.subscores["plausibilidade"] < 50
    assert any("artefato" in w for w in report.warnings)


def test_saltos_implausiveis_e_fora_do_alcance():
    notes = _melody([40, 88, 41, 87, 42, 86, 30, 95] * 3)
    report = evaluate_transcription(notes, audio_duration_s=12.0)
    assert report.metrics["leap_ratio"] > 0.8
    assert report.metrics["severe_leap_count"] > 0
    assert report.metrics["out_of_range_ratio"] > 0
    assert report.band == "ruim"
    assert any("alcance" in w for w in report.warnings)


def test_cobertura_baixa_e_maior_silencio():
    notes = _melody(_GOOD_PITCHES[:8])  # só os primeiros 4 s
    report = evaluate_transcription(notes, audio_duration_s=120.0)
    assert report.metrics["coverage_ratio"] < 0.05
    assert report.metrics["longest_silence_s"] > 100
    assert report.subscores["cobertura"] < 20
    assert any("Cobertura" in w for w in report.warnings)


def test_notas_muito_longas_e_duplicadas():
    notes = [
        DetectedNote(55, 0.0, 10.0),
        DetectedNote(55, 2.0, 12.0),   # duplicata sobreposta
        DetectedNote(59, 0.0, 9.0),
        DetectedNote(62, 1.0, 11.0),
    ]
    report = evaluate_transcription(notes, audio_duration_s=12.0)
    assert report.metrics["very_long_ratio"] == 1.0
    assert report.metrics["duplicate_ratio"] > 0
    assert any("vazamento" in w for w in report.warnings)


def test_polifonia_acima_das_cordas_avisa():
    acorde = [DetectedNote(p, 0.0, 1.0) for p in (40, 45, 50, 55, 59, 64, 67, 71)]
    report = evaluate_transcription(acorde * 1, audio_duration_s=1.0)
    assert report.metrics["max_polyphony"] == 8
    assert any("simultâneas" in w for w in report.warnings)


def test_confianca_baixa_penaliza_e_sem_confianca_renormaliza():
    baixa = evaluate_transcription(
        _melody(_GOOD_PITCHES, confidence=0.3), audio_duration_s=24.0
    )
    sem = evaluate_transcription(_melody(_GOOD_PITCHES), audio_duration_s=24.0)
    assert "confianca" in baixa.subscores
    assert "confianca" not in sem.subscores
    assert baixa.score < sem.score
    assert any("Confiança média" in w for w in baixa.warnings)


def test_encaixe_harmonico_com_acordes_da_cifra():
    # 12 s em Sol (G) com notas do acorde, depois 12 s idênticos sob Dó (C).
    notes = _melody([55, 59, 62, 67] * 12)  # G B D G
    chords = [ChordSpan(0.0, 12.0, "G"), ChordSpan(12.0, 24.0, "C")]
    report = evaluate_transcription(notes, audio_duration_s=24.0, chords=chords)
    harmonic = report.metrics["harmonic"]
    assert harmonic["evaluated_notes"] == len(notes)
    # Sob C, B e D estão fora (metade das notas na segunda metade).
    assert 0.2 < harmonic["outside_chord_ratio"] < 0.3
    assert "harmonia" in report.subscores

    so_g = evaluate_transcription(
        notes, audio_duration_s=24.0, chords=[ChordSpan(0.0, 24.0, "G")]
    )
    assert so_g.metrics["harmonic"]["outside_chord_ratio"] == 0.0
    assert so_g.subscores["harmonia"] == 100.0


def test_chord_pitch_classes_qualidades_e_baixo_invertido():
    assert chord_pitch_classes("G") == frozenset({7, 11, 2})
    assert chord_pitch_classes("G/B") == frozenset({7, 11, 2})
    assert chord_pitch_classes("Am7") == frozenset({9, 0, 4, 7})
    assert chord_pitch_classes("D/F#") == frozenset({2, 6, 9})
    assert chord_pitch_classes("C7M") == chord_pitch_classes("Cmaj7")
    assert chord_pitch_classes("Eadd9") == frozenset({4, 8, 11, 6})
    assert chord_pitch_classes("xyz") is None


def test_aceita_dicts_e_notas_em_beats():
    dicts = [
        {"pitch": 55, "start": 0.0, "end": 0.4, "amplitude": 0.8},
        {"pitch_midi": 59, "start_s": 0.5, "duration_s": 0.4},
    ]
    report = evaluate_transcription(dicts, audio_duration_s=1.0)
    assert report.metrics["note_count"] == 2
    assert report.metrics["confidence_coverage"] == 0.5

    class _BeatNote:
        pitch_midi, start_beats, duration_beats = 64, 2.0, 1.0

    converted = notes_from_beats([_BeatNote()], bpm=120.0)
    assert converted[0].start_s == 1.0
    assert converted[0].end_s == 1.5


def test_limiares_configuraveis_para_baixo():
    notes = _melody([28, 31, 33, 35] * 6)  # E1..B1, fora da guitarra
    guitarra = evaluate_transcription(notes, audio_duration_s=12.0)
    baixo = evaluate_transcription(
        notes,
        audio_duration_s=12.0,
        thresholds=QualityThresholds(instrument_range=(28, 67)),
    )
    assert guitarra.metrics["out_of_range_ratio"] == 1.0
    assert baixo.metrics["out_of_range_ratio"] == 0.0
    assert baixo.score > guitarra.score


def test_resumo_e_dict_serializavel():
    import json

    report = evaluate_transcription(
        _melody(_GOOD_PITCHES, confidence=0.9), audio_duration_s=24.0
    )
    assert "Qualidade da transcrição" in report.summary()
    json.dumps(report.to_dict())  # não levanta
    assert pitch_name(40) == "E2"
    assert pitch_name(88) == "E6"

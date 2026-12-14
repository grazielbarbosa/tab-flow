"""Testes sintéticos da harmonia pelo áudio (issue #19).

Croma inventado (fundamental/terça/quinta fortes, resto fraco): valida
a lógica, não a qualidade em mixagem real — isso é a issue #6.
"""

import pytest

from app.services.audio_harmony import (
    aggregate_chroma,
    compare_with_cifra,
    detect_key,
    estimate_chords,
    estimate_chords_detailed,
    parse_chord_name,
    parse_key_name,
    suggest_time_signature,
)


def _profile(weights):
    profile = [0.1] * 12
    for pc, weight in weights.items():
        profile[pc] = weight
    return profile


# C maior: C E G fortes; D F A B (graus da escala) médios.
C_MAJOR = _profile({0: 3.0, 4: 2.5, 7: 2.8, 2: 1.2, 5: 1.4, 9: 1.3, 11: 1.0})
# Lá menor: A C E fortes; B D F G médios.
A_MINOR = _profile({9: 3.0, 0: 2.5, 4: 2.8, 11: 1.1, 2: 1.3, 5: 1.4, 7: 1.2})


def _frame(root_pc, intervals, weights=(1.0, 0.85, 0.9, 0.65)):
    frame = [0.02] * 12
    for interval, weight in zip(intervals, weights):
        frame[(root_pc + interval) % 12] = weight
    return frame


def _major(root_pc):
    return _frame(root_pc, (0, 4, 7))


def _minor(root_pc):
    return _frame(root_pc, (0, 3, 7))


# --- detect_key -------------------------------------------------------------


def test_tom_maior_c():
    estimate = detect_key(C_MAJOR)
    assert estimate.key == "C"
    assert estimate.mode == "major"
    assert estimate.confidence > 0.5
    assert estimate.alternative is not None
    assert estimate.alternative.key != "C"


def test_tom_menor_am():
    estimate = detect_key(A_MINOR)
    assert estimate.key == "Am"
    assert estimate.mode == "minor"
    assert estimate.confidence > 0.5
    # O relativo maior é a alternativa esperada.
    assert estimate.alternative.key == "C"


def test_tom_eb_grafia_de_bemol():
    # Eb G Bb fortes; F Ab C D médios.
    estimate = detect_key(
        _profile({3: 3.0, 7: 2.5, 10: 2.8, 5: 1.2, 8: 1.4, 0: 1.3, 2: 1.0})
    )
    assert estimate.key == "Eb"
    assert estimate.mode == "major"


def test_perfil_uniforme_confianca_zero():
    estimate = detect_key([1.0] * 12)
    assert estimate.confidence == 0.0


def test_perfil_invalido():
    with pytest.raises(ValueError):
        detect_key([0.0] * 12)
    with pytest.raises(ValueError):
        detect_key([1.0] * 11)
    with pytest.raises(ValueError):
        detect_key([1.0] * 11 + [-1.0])


def test_aggregate_chroma_e_detect_key():
    frames = [_major(0)] * 4 + [_minor(9)] * 4 + [_major(5)] * 4 + [_major(7)] * 4
    assert detect_key(aggregate_chroma(frames)).key == "C"
    with pytest.raises(ValueError):
        aggregate_chroma([])


# --- estimate_chords --------------------------------------------------------


def test_progressao_c_am_f_g():
    frames = [_major(0)] * 8 + [_minor(9)] * 8 + [_major(5)] * 8 + [_major(7)] * 8
    segments = estimate_chords(frames, 0.25)
    assert [chord for _, _, chord in segments] == ["C", "Am", "F", "G"]
    # Cobertura contínua de 0 a 8s, fronteiras aproximadas (janela/suavização).
    assert segments[0][0] == 0.0
    assert segments[-1][1] == 8.0
    for (_, end, _), (start, _, _) in zip(segments, segments[1:]):
        assert end == start
    for segment, expected_start in zip(segments, (0.0, 2.0, 4.0, 6.0)):
        assert abs(segment[0] - expected_start) <= 0.5


def test_acorde_dominante_e_menor7():
    g7 = _frame(7, (0, 4, 7, 10))
    am7 = _frame(9, (0, 3, 7, 10))
    assert estimate_chords([g7] * 8, 0.25) == [(0.0, 2.0, "G7")]
    assert estimate_chords([am7] * 8, 0.25) == [(0.0, 2.0, "Am7")]


def test_silencio_vira_n():
    assert estimate_chords([[0.0] * 12] * 4, 0.5) == [(0.0, 2.0, "N")]
    assert estimate_chords([], 0.5) == []


def test_frame_espurio_e_suavizado():
    frames = [_major(0)] * 8 + [_major(2)] + [_major(0)] * 7
    assert estimate_chords(frames, 0.25) == [(0.0, 4.0, "C")]


def test_detalhado_tem_confianca():
    segments = estimate_chords_detailed([_major(0)] * 8, 0.25)
    assert len(segments) == 1
    assert segments[0].chord == "C"
    assert segments[0].confidence > 0.9


def test_frame_invalido():
    with pytest.raises(ValueError):
        estimate_chords([_major(0)], 0)
    with pytest.raises(ValueError):
        estimate_chords([[1.0] * 5], 0.25)


# --- compare_with_cifra -----------------------------------------------------


def test_comparacao_sem_divergencia():
    frames = [_major(0)] * 8 + [_minor(9)] * 8 + [_major(5)] * 8 + [_major(7)] * 8
    report = compare_with_cifra(
        detect_key(C_MAJOR), "C", estimate_chords(frames, 0.25), ["C", "Am", "F", "G"]
    )
    assert report.key_match is True
    assert not report.has_divergences
    assert "Sem divergências" in str(report)


def test_comparacao_tom_e_acordes_divergentes():
    report = compare_with_cifra(
        "C", "C", ["C", "F", "G", "Dm"], ["C", "Am", "F", "G"]
    )
    assert report.key_match is True
    assert report.missing_in_audio == ("Am",)
    assert report.extra_in_audio == ("Dm",)
    assert report.has_divergences
    assert "DIVERGÊNCIA" in str(report)


def test_comparacao_transposicao_com_capotraste():
    # Cifra em C (formas), áudio em D: capotraste na casa 2 explicaria.
    report = compare_with_cifra(
        "D", "C", ["D", "Bm", "G", "A"], ["C", "Am", "F", "G"]
    )
    assert report.key_match is False
    assert report.transposition_semitones == 2
    assert "capotraste na casa 2" in str(report)


def test_comparacao_relativo_nao_e_divergencia():
    report = compare_with_cifra(
        "Am", "C", ["Am", "F", "C", "G"], ["C", "Am", "F", "G"]
    )
    assert report.key_match is False
    assert report.related_key is True
    assert not report.has_divergences


def test_extensao_na_cifra_nao_e_divergencia_dura():
    # G9 na cifra x G detectado: mesma fundamental/modo, só observação.
    report = compare_with_cifra("C", "C", ["C", "F", "G"], ["C", "F", "G9", "C/E"])
    assert not report.has_divergences
    assert "qualidade simplificada" in str(report)


def test_enarmonico_nao_diverge():
    report = compare_with_cifra("Db", "C#", ["Db", "Ab"], ["C#", "G#"])
    assert report.key_match is True
    assert not report.has_divergences


def test_parse_nomes():
    assert parse_key_name("Tom: Eb") == (3, "major")
    assert parse_key_name("F#m") == (6, "minor")
    assert parse_key_name("A menor") == (9, "minor")
    assert parse_key_name("H") is None
    assert parse_chord_name("G/B") == (7, "")
    assert parse_chord_name("F#m7") == (6, "m7")
    assert parse_chord_name("palavra") is None


# --- suggest_time_signature -------------------------------------------------


def test_compasso_4_4_por_acentos():
    estimate = suggest_time_signature(accents=[1.0, 0.2, 0.6, 0.2] * 4)
    assert estimate.signature == "4/4"
    assert estimate.confidence <= 0.6


def test_compasso_3_4_por_acentos():
    estimate = suggest_time_signature(accents=[1.0, 0.2, 0.2] * 5)
    assert estimate.signature == "3/4"
    assert estimate.confidence <= 0.6


def test_compasso_6_8_por_acentos():
    estimate = suggest_time_signature(accents=[1.0, 0.2, 0.2, 0.7, 0.2, 0.2] * 3)
    assert estimate.signature == "6/8"
    assert estimate.confidence <= 0.6


def test_compasso_sem_dados_confianca_minima():
    estimate = suggest_time_signature()
    assert estimate.signature == "4/4"
    assert estimate.confidence <= 0.25
    # Intervalos constantes também não dizem nada.
    assert suggest_time_signature(beat_intervals=[0.5] * 16).confidence <= 0.25


def test_compasso_so_intervalos_confianca_menor():
    estimate = suggest_time_signature(beat_intervals=[0.55, 0.5, 0.5, 0.5] * 4)
    assert estimate.signature == "4/4"
    assert estimate.confidence <= 0.45

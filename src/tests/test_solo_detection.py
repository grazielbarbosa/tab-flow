import pytest

from app.services.solo_detection import (
    EnergyFrame,
    SectionTiming,
    SoloInterval,
    detect_solo_intervals,
    place_solos,
)

VOZ = 1.0
SILENCIO = 0.01


def serie(trechos, hop=0.5):
    """trechos: lista de (duração_s, energia) -> frames com timestamp."""
    frames, t = [], 0.0
    for duracao, energia in trechos:
        passos = round(duracao / hop)
        for _ in range(passos):
            frames.append(EnergyFrame(t, energia))
            t += hop
    return frames


def test_solo_no_meio():
    frames = serie([(30, VOZ), (20, SILENCIO), (30, VOZ)])
    solos = detect_solo_intervals(frames, total_duration=80)
    assert len(solos) == 1
    assert solos[0].kind == "solo"
    assert solos[0].start == pytest.approx(30, abs=1)
    assert solos[0].end == pytest.approx(50, abs=1)


def test_intro_longa_marcada_e_intro_curta_descartada():
    longa = detect_solo_intervals(serie([(25, SILENCIO), (40, VOZ)]), total_duration=65)
    assert [s.kind for s in longa] == ["intro"]

    curta = detect_solo_intervals(
        serie([(4, SILENCIO), (40, VOZ)]), total_duration=44, discard_edge_shorter_than=10
    )
    assert curta == []


def test_outro_longo_marcado():
    solos = detect_solo_intervals(serie([(40, VOZ), (20, SILENCIO)]), total_duration=60)
    assert [s.kind for s in solos] == ["outro"]


def test_sem_solo():
    frames = serie([(60, VOZ), (3, SILENCIO), (60, VOZ)])  # respiro curto
    assert detect_solo_intervals(frames, total_duration=123) == []


def test_ruido_breve_no_meio_do_solo_nao_quebra():
    frames = serie([(30, VOZ), (9, SILENCIO), (1, 0.8), (10, SILENCIO), (30, VOZ)])
    solos = detect_solo_intervals(frames, total_duration=80, merge_gap=2)
    assert len(solos) == 1
    assert solos[0].duration == pytest.approx(20, abs=1)


def test_limiar_relativo_e_absoluto():
    # Voz fraca (0.2) e fundo 0.02 (10%): limiar relativo 0.15 pega, 0.05 não.
    frames = serie([(30, 0.2), (20, 0.02), (30, 0.2)])
    assert len(detect_solo_intervals(frames, total_duration=80)) == 1
    assert detect_solo_intervals(frames, total_duration=80, relative_threshold=0.05) == []
    assert len(detect_solo_intervals(frames, total_duration=80, absolute_threshold=0.1)) == 1


def test_entrada_como_floats_e_hop():
    energias = [VOZ] * 60 + [SILENCIO] * 40 + [VOZ] * 60  # hop 0.5 -> solo 30-50s
    solos = detect_solo_intervals(energias, hop_seconds=0.5, total_duration=80)
    assert len(solos) == 1 and solos[0].start == pytest.approx(30, abs=1)
    with pytest.raises(ValueError):
        detect_solo_intervals(energias)


def test_duracao_minima_configuravel():
    frames = serie([(30, VOZ), (6, SILENCIO), (30, VOZ)])
    assert detect_solo_intervals(frames, total_duration=66) == []
    assert len(detect_solo_intervals(frames, total_duration=66, min_duration=5)) == 1


def test_posicionamento_com_tempos_confianca_alta():
    secoes = ["Intro", "Estrofe", "Refrão", "Estrofe 2", "Refrão 2"]
    tempos = [SectionTiming(nome, i * 40, (i + 1) * 40) for i, nome in enumerate(secoes)]
    solo = SoloInterval(start=100, end=118)  # entre Refrão (80-120) e Estrofe 2
    [pos] = place_solos([solo], secoes, section_times=tempos)
    assert pos.confidence == "high"
    assert pos.after_section == "Refrão"
    assert pos.before_section == "Estrofe 2"
    assert pos.label == "[Solo]"


def test_posicionamento_proporcional_confianca_baixa():
    secoes = ["Intro", "Estrofe", "Refrão", "Final"]
    solo = SoloInterval(start=140, end=160)  # meio em 150/200 = 75%
    [pos] = place_solos([solo], secoes, total_duration=200)
    assert pos.confidence == "low"
    assert pos.insertion_index == 3
    assert pos.before_section == "Final"


def test_posicionamento_aceita_objetos_com_nome():
    class Secao:
        def __init__(self, name):
            self.name = name

    [pos] = place_solos([SoloInterval(0, 20)], [Secao("Intro"), Secao("Refrão")], total_duration=100)
    assert pos.before_section == "Intro"
    assert pos.after_section is None

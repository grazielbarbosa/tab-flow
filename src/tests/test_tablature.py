import pytest

from app.services.tablature import (
    BASS_TUNING,
    GUITAR_TUNING,
    Note,
    TablatureError,
    generate_tablature,
)


def _lines(tab: str) -> dict[str, str]:
    return {line.split("|", 1)[0]: line for line in tab.splitlines()}


def test_escala_simples_prefere_casas_baixas_e_cordas_soltas():
    # Mi maior pentatônica subindo a partir da corda E grave solta.
    pitches = [40, 43, 45, 47, 50, 52]  # E2 G2 A2 B2 D3 E3
    notes = [Note(pitch, start) for start, pitch in enumerate(pitches)]
    tab = generate_tablature(notes, beats_per_bar=8)
    lines = _lines(tab)
    assert list(lines) == ["e", "B", "G", "D", "A", "E"]
    # E2 solta, G2 na casa 3 da E, A2 solta, B2 casa 2 da A, D3 solta, E3 casa 2 da D.
    assert lines["E"] == "E|-00-03-------------|"
    assert lines["A"] == "A|-------00-02-------|"
    assert lines["D"] == "D|-------------00-02-|"


def test_acorde_simultaneo_mesma_coluna_cordas_distintas():
    # Sol maior aberto: G2 B2 D3 G3 B3 G4 -> 320003
    pitches = [43, 47, 50, 55, 59, 67]
    notes = [Note(pitch, 0) for pitch in pitches]
    tab = generate_tablature(notes)
    lines = _lines(tab)
    assert lines["e"] == "e|-03-|"
    assert lines["B"] == "B|-00-|"
    assert lines["G"] == "G|-00-|"
    assert lines["D"] == "D|-00-|"
    assert lines["A"] == "A|-02-|"
    assert lines["E"] == "E|-03-|"


def test_baixo_afina_e_rotula_quatro_cordas():
    notes = [Note(28, 0), Note(33, 1), Note(38, 2), Note(43, 3)]  # E1 A1 D2 G2 soltas
    tab = generate_tablature(notes, tuning=BASS_TUNING)
    lines = _lines(tab)
    assert list(lines) == ["G", "D", "A", "E"]
    assert lines["E"] == "E|-00----------|"
    assert lines["G"] == "G|----------00-|"


def test_quebra_de_compasso():
    notes = [Note(64, beat) for beat in range(8)]  # E4 solta, 2 compassos de 4
    tab = generate_tablature(notes, beats_per_bar=4)
    lines = _lines(tab)
    assert lines["e"].count("|") == 3
    assert lines["e"] == "e|-00-00-00-00-|-00-00-00-00-|"


def test_compasso_vazio_no_meio_e_preservado():
    notes = [Note(64, 0), Note(64, 8)]  # compasso 2 sem notas
    tab = generate_tablature(notes, beats_per_bar=4)
    assert _lines(tab)["e"] == "e|-00-|--| -00-|".replace(" ", "")


@pytest.mark.parametrize("pitch", [39, 89])  # abaixo da E2 e acima da casa 24 da e
def test_nota_fora_do_alcance_levanta_erro(pitch):
    with pytest.raises(TablatureError):
        generate_tablature([Note(pitch, 0)], tuning=GUITAR_TUNING)


def test_acorde_impossivel_em_cordas_distintas():
    # Sete notas simultâneas não cabem em seis cordas.
    notes = [Note(pitch, 0) for pitch in (40, 45, 50, 55, 59, 64, 67)]
    with pytest.raises(TablatureError):
        generate_tablature(notes)


def test_sem_notas_gera_pauta_vazia():
    tab = generate_tablature([])
    assert _lines(tab)["e"] == "e|--|"
    assert len(tab.splitlines()) == 6


def test_casas_com_dois_digitos_alinhadas():
    notes = [Note(76, 0), Note(64, 1)]  # E5 casa 12 da e; E4 solta
    tab = generate_tablature(notes)
    assert _lines(tab)["e"] == "e|-12-00-|"


def test_musica_longa_quebra_em_sistemas_de_largura_limitada():
    # Regressão da validação #6: sem quebra, uma música real gerava
    # uma linha por corda com milhares de caracteres (estourava o PDF).
    notes = [Note(64, beat / 2) for beat in range(400)]  # 50 compassos
    tab = generate_tablature(notes, beats_per_bar=4)
    lines = tab.splitlines()
    assert all(len(line) <= 100 for line in lines)
    # Mais de um sistema: blocos de 6 linhas separados por linha em branco.
    assert tab.count("\n\n") >= 1
    assert lines[0].startswith("e|")

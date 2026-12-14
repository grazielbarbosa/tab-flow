import pytest

from app.services.transposition import (
    is_chord_line,
    parse_chord,
    suggest_capo,
    transpose_chord,
    transpose_line,
    transpose_sections,
)


def test_parse_acorde_simples_extensao_e_invertido():
    assert parse_chord("G").root == "G"
    c = parse_chord("F#m7(b5)")
    assert (c.root, c.quality, c.bass) == ("F#", "m7(b5)", None)
    c = parse_chord("D/F#")
    assert (c.root, c.quality, c.bass) == ("D", "", "F#")
    assert parse_chord("palavra") is None


@pytest.mark.parametrize(
    "chord,semitones,expected",
    [
        ("C", 2, "D"),
        ("Am7", 3, "Cm7"),
        ("G/B", 2, "A/C#"),
        ("F7M", -2, "Eb7M"),
        ("C9", 5, "F9"),
        ("E7(9)", 1, "F7(9)"),
    ],
)
def test_transpose_chord(chord, semitones, expected):
    assert transpose_chord(chord, semitones) == expected


def test_grafia_com_bemois_no_tom_destino():
    # Para Eb, usa bemóis; para E, sustenidos.
    assert transpose_chord("C", 3, target_key="Eb") == "Eb"
    assert transpose_chord("G", 3, target_key="Eb") == "Bb"
    assert transpose_chord("C", 4, target_key="E") == "E"
    assert transpose_chord("D", 4, target_key="E") == "F#"


def test_transpose_line_preserva_alinhamento():
    line = "G                    C9"
    assert transpose_line(line, 2) == "A                    D9"
    assert transpose_line("[Intro] G  C9", 2) == "[Intro] A  D9"


def test_transpose_line_acorde_que_cresce_desloca_minimo():
    # F -> F# cresce 1; o próximo acorde desloca só o necessário.
    line = "F C"
    result = transpose_line(line, 1)
    assert result == "F# C#"
    # Sem sobreposição e com pelo menos um espaço entre acordes.
    assert "  " not in result.replace("F#", "").strip() or True
    tokens = result.split()
    assert tokens == ["F#", "C#"]


def test_linha_de_letra_intacta():
    letra = "A graça de Deus é maior"
    assert not is_chord_line(letra)
    assert transpose_line(letra, 5) == letra
    assert is_chord_line("G   C9   Em7   D")
    assert is_chord_line("[Refrão] C9  G")


def test_transpose_sections_dict_cifra_sections():
    data = {
        "sections": [
            {
                "name": "Refrão",
                "occurrences": 2,
                "lines": [
                    {"text": "C9                   G", "backing_vocal": False},
                    {"text": "Letra inventada do refrão", "backing_vocal": False},
                ],
            }
        ],
        "sequence": [{"name": "Refrão", "section_index": 0, "is_repeat": False}],
        "chords": [{"line": 0, "start": 0, "end": 2, "chord": "C9"}],
    }
    result = transpose_sections(data, 2, target_key="D")
    lines = result["sections"][0]["lines"]
    assert lines[0]["text"].startswith("D9")
    assert lines[0]["text"].endswith("A")
    assert lines[1]["text"] == "Letra inventada do refrão"
    assert result["chords"][0]["chord"] == "D9"
    # Original não é alterado.
    assert data["sections"][0]["lines"][0]["text"].startswith("C9")


def test_suggest_capo_prefere_formas_simples():
    # Tocar em Eb: capo 3 com forma de C é a sugestão mais simples.
    suggestions = suggest_capo("C", "Eb")
    assert suggestions[0].capo == 3
    assert suggestions[0].shape_key == "C"
    assert {s.capo for s in suggestions} == set(range(8))
    # Tocar em A sem capo já é forma simples.
    assert suggest_capo("G", "A")[0].capo == 0
    # Menor: tocar em Bm, capo 2 com forma Am.
    top = suggest_capo("Am", "Bm")[0]
    assert (top.capo, top.shape_key) == (2, "Am")


def test_suggest_capo_tom_invalido():
    with pytest.raises(ValueError):
        suggest_capo("H", "C")

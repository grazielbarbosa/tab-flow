from app.services.chord_diagrams import (
    extract_unique_chords,
    find_shape,
    render_chord_sheet,
    render_diagram,
)


def test_diagrama_forma_aberta():
    diagram = render_diagram("G")
    assert diagram.split("\n")[0] == "G"
    assert "3  2  0  0  0  3" in diagram


def test_diagrama_pestana_mostra_casa():
    # Ab maior não tem forma aberta: pestana de E na casa 4.
    diagram = render_diagram("Ab")
    assert diagram is not None
    assert "(casa 4)" in diagram


def test_grafia_7m_equivale_maj7():
    assert find_shape("F7M") == find_shape("Fmaj7")
    assert render_diagram("C7M") is not None


def test_cobertura_tonalidades_louvor():
    for chord in [
        "C", "D", "E", "F", "G", "A", "Bb", "Eb",
        "Am", "Bm", "Dm", "Em", "F#m", "C#m",
        "C9", "G9", "D9", "Asus4", "Dsus4", "Cadd9",
        "G/B", "D/F#", "C/E", "Am/G", "Bdim", "F#m7b5",
        "Ebmaj7", "Bbmaj7", "Gm7", "Cm7",
    ]:
        assert find_shape(chord) is not None, chord


def test_acorde_desconhecido_retorna_none():
    assert render_diagram("H7") is None
    assert render_diagram("palavra") is None


def test_sheet_deduplica_e_lista_sem_diagrama():
    sheet = render_chord_sheet(["G", "C9", "G", "Xyz9", "Em7"])
    assert sheet.count("\nG") + sheet.startswith("G") == 1
    assert "Sem diagrama: Xyz9" in sheet


def test_sheet_lado_a_lado():
    sheet = render_chord_sheet(["C", "G", "Am"], per_row=3)
    first_line = sheet.split("\n")[0]
    assert "C" in first_line and "G" in first_line and "Am" in first_line


def test_extract_unique_chords_do_json():
    cifra_sections = {
        "sections": [
            {
                "name": "Intro",
                "lines": [{"text": "[Intro] G  C9", "backing_vocal": False}],
            },
            {
                "name": "Refrão",
                "lines": [
                    {"text": "Em7            D/F#", "backing_vocal": False},
                    {"text": "Letra inventada aqui", "backing_vocal": False},
                    {"text": "G              C9", "backing_vocal": False},
                ],
            },
        ],
        "sequence": [],
        "chords": [{"line": 0, "start": 8, "end": 9, "chord": "G"}],
    }
    assert extract_unique_chords(cifra_sections) == ["G", "C9", "Em7", "D/F#"]


def test_extract_vazio():
    assert extract_unique_chords(None) == []
    assert extract_unique_chords({}) == []

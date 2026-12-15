from app.services.doc_builder import FONT_FAMILY, build_document

CIFRA = {
    "sections": [
        {
            "name": "Intro",
            "occurrences": 1,
            "lines": [{"text": "G  C9  G  D", "backing_vocal": False}],
        },
        {
            "name": "Primeira Parte",
            "occurrences": 1,
            "lines": [
                {"text": "G                    C9", "backing_vocal": False},
                {"text": "Primeira linha inventada aqui", "backing_vocal": False},
                {"text": "(contracanto inventado)", "backing_vocal": True},
            ],
        },
        {
            "name": "Refrão",
            "occurrences": 2,
            "lines": [
                {"text": "C9                   G/B", "backing_vocal": False},
                {"text": "Refrão inventado de teste", "backing_vocal": False},
            ],
        },
    ],
    "sequence": [
        {"name": "Intro", "section_index": 0, "is_repeat": False},
        {"name": "Primeira Parte", "section_index": 1, "is_repeat": False},
        {"name": "Refrão", "section_index": 2, "is_repeat": False},
        {"name": "Refrão", "section_index": 2, "is_repeat": True},
    ],
    "chords": [],
}


def build(**kwargs):
    defaults = dict(
        artist="Artista Exemplo",
        title="Canção de Teste",
        musical_key="G",
        youtube_url="https://www.youtube.com/watch?v=abcdefghijk",
        cifra_sections=CIFRA,
    )
    defaults.update(kwargs)
    return build_document(**defaults)


def test_cabecalho_com_artista_tom_e_youtube():
    doc = build()
    lines = doc.text.split("\n")
    assert lines[0] == "Artista Exemplo - Canção de Teste"
    assert lines[1] == "Tom: G"
    assert lines[2] == "YouTube: https://www.youtube.com/watch?v=abcdefghijk"
    assert doc.font_family == FONT_FAMILY == "Roboto Mono"
    assert doc.title_range.text_in(doc.text) == "Artista Exemplo - Canção de Teste"


def test_repeticao_vira_so_marcacao():
    doc = build()
    assert doc.text.count("Refrão inventado de teste") == 1
    assert doc.text.count("[Refrão]") == 2
    # A repetição é a última marcação de seção (diagramas de acorde vêm depois).
    assert doc.text.rindex("[Refrão]") > doc.text.rindex("Refrão inventado de teste")


def test_negrito_nos_acordes_conferindo_intervalos():
    doc = build()
    marcados = [r.text_in(doc.text) for r in doc.bold_ranges]
    assert marcados == ["G", "C9", "G", "D", "G", "C9", "C9", "G/B"]
    # Nenhuma palavra da letra entra no negrito.
    assert "Primeira" not in marcados
    assert "contracanto" not in " ".join(marcados)


def test_alinhamento_preservado():
    doc = build()
    assert "G                    C9\nPrimeira linha inventada aqui" in doc.text


def test_solo_inserido_na_posicao_indicada():
    doc = build(solo_markers={3: "[Solo]"})
    pos_solo = doc.text.index("[Solo]")
    pos_refrao_repetido = doc.text.rindex("[Refrão]")
    assert pos_solo < pos_refrao_repetido
    # Formato dict da issue #8 também funciona.
    doc2 = build(solo_markers=[{"insertion_index": 1, "label": "[Solo de guitarra]"}])
    assert doc2.text.index("[Solo de guitarra]") < doc2.text.index("[Primeira Parte]")


def test_sem_cifra_so_tabs():
    doc = build(cifra_sections=None, tabs="e|-03-|\nB|-00-|")
    assert "[Tablatura]" in doc.text
    assert "e|-03-|" in doc.text
    assert doc.bold_ranges == ()


def test_tabs_ao_final_com_cifra():
    doc = build(tabs="e|-03-|")
    assert doc.text.index("[Tablatura]") > doc.text.index("[Refrão]")
    assert doc.text.rstrip().endswith("e|-03-|")


def test_sem_timestamps():
    doc = build(bpm=72)
    assert "BPM: 72" in doc.text
    assert "00:" not in doc.text

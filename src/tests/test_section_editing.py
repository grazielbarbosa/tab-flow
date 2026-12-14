import copy

import pytest

from app.services.section_editing import (
    SectionEditError,
    insert_solo_marker,
    merge_sections,
    move_sequence_item,
    remove_solo_marker,
    rename_section,
    reorder_sequence,
    set_repeat,
    split_section,
    toggle_repeat,
    validate_cifra_sections,
)


def make_cifra():
    """Cifra inventada: Intro, Estrofe, Refrão (x2 na sequência), Ponte."""
    return {
        "sections": [
            {"name": "Intro", "occurrences": 1,
             "lines": [{"text": "G  C9", "backing_vocal": False}]},
            {"name": "Estrofe", "occurrences": 1,
             "lines": [
                 {"text": "G              C9", "backing_vocal": False},
                 {"text": "Linha inventada um", "backing_vocal": False},
                 {"text": "Em7            D", "backing_vocal": False},
                 {"text": "Linha inventada dois", "backing_vocal": False},
             ]},
            {"name": "Refrão", "occurrences": 2,
             "lines": [
                 {"text": "C9             G", "backing_vocal": False},
                 {"text": "Refrão inventado", "backing_vocal": False},
                 {"text": "(eco do refrão)", "backing_vocal": True},
             ]},
            {"name": "Ponte", "occurrences": 1,
             "lines": [{"text": "Am7  D", "backing_vocal": False}]},
        ],
        "sequence": [
            {"name": "Intro", "section_index": 0, "is_repeat": False},
            {"name": "Estrofe", "section_index": 1, "is_repeat": False},
            {"name": "Refrão", "section_index": 2, "is_repeat": False},
            {"name": "Ponte", "section_index": 3, "is_repeat": False},
            {"name": "Refrão", "section_index": 2, "is_repeat": True},
        ],
        "chords": [{"line": 0, "start": 0, "end": 1, "chord": "G"}],
    }


def test_validate_normaliza_e_recalcula_ocorrencias():
    data = make_cifra()
    data["sections"][2]["occurrences"] = 99
    del data["sections"][0]["lines"][0]["backing_vocal"]
    validated = validate_cifra_sections(data)
    assert validated["sections"][2]["occurrences"] == 2
    assert validated["sections"][0]["lines"][0]["backing_vocal"] is False
    assert validated["solo_markers"] == []


def test_operacoes_nao_mutam_o_original():
    data = make_cifra()
    snapshot = copy.deepcopy(data)
    rename_section(data, 1, "Verso")
    merge_sections(data, 0, 3)
    split_section(data, 1, 2, "Estrofe B")
    insert_solo_marker(data, 3)
    assert data == snapshot


def test_rename_atualiza_sequencia():
    result = rename_section(make_cifra(), 2, "Coro")
    assert result["sections"][2]["name"] == "Coro"
    assert [i["name"] for i in result["sequence"]] == [
        "Intro", "Estrofe", "Coro", "Ponte", "Coro",
    ]


def test_rename_rejeita_duplicado_e_vazio():
    with pytest.raises(SectionEditError):
        rename_section(make_cifra(), 1, "refrão")  # duplicado, caixa ignorada
    with pytest.raises(SectionEditError):
        rename_section(make_cifra(), 1, "   ")
    with pytest.raises(SectionEditError):
        rename_section(make_cifra(), 99, "Verso")


def test_reorder_e_move_com_marcacao_de_solo():
    data = insert_solo_marker(make_cifra(), 3)  # antes da Ponte
    moved = move_sequence_item(data, 3, 1)  # Ponte vai para depois da Intro
    assert [i["name"] for i in moved["sequence"]] == [
        "Intro", "Ponte", "Estrofe", "Refrão", "Refrão",
    ]
    # A marcação acompanhou a Ponte.
    assert moved["solo_markers"] == [{"insertion_index": 1, "label": "[Solo]"}]

    reordered = reorder_sequence(make_cifra(), [4, 3, 2, 1, 0])
    assert reordered["sequence"][0]["name"] == "Refrão"
    with pytest.raises(SectionEditError):
        reorder_sequence(make_cifra(), [0, 1, 2])  # não é permutação
    with pytest.raises(SectionEditError):
        move_sequence_item(make_cifra(), 0, 99)


def test_merge_funde_linhas_e_reaponta_sequencia():
    result = merge_sections(make_cifra(), 0, 3, name="Intro e Ponte")
    assert [s["name"] for s in result["sections"]] == [
        "Intro e Ponte", "Estrofe", "Refrão",
    ]
    merged = result["sections"][0]
    assert [line["text"] for line in merged["lines"]] == ["G  C9", "", "Am7  D"]
    assert merged["occurrences"] == 2
    assert [i["section_index"] for i in result["sequence"]] == [0, 1, 2, 0, 2]
    with pytest.raises(SectionEditError):
        merge_sections(make_cifra(), 1, 1)
    with pytest.raises(SectionEditError):
        merge_sections(make_cifra(), 0, 3, name="Refrão")


def test_split_divide_e_expande_ocorrencias():
    result = split_section(make_cifra(), 2, 2, "Refrão B")
    assert [s["name"] for s in result["sections"]] == [
        "Intro", "Estrofe", "Refrão", "Refrão B", "Ponte",
    ]
    assert len(result["sections"][2]["lines"]) == 2
    assert result["sections"][3]["lines"][0]["backing_vocal"] is True
    # Cada ocorrência do Refrão virou Refrão + Refrão B, preservando repeat.
    assert [(i["name"], i["is_repeat"]) for i in result["sequence"]] == [
        ("Intro", False), ("Estrofe", False),
        ("Refrão", False), ("Refrão B", False),
        ("Ponte", False),
        ("Refrão", True), ("Refrão B", True),
    ]
    with pytest.raises(SectionEditError):
        split_section(make_cifra(), 2, 0, "X")
    with pytest.raises(SectionEditError):
        split_section(make_cifra(), 2, 3, "X")
    with pytest.raises(SectionEditError):
        split_section(make_cifra(), 2, 1, "Ponte")


def test_toggle_repeat_e_protecao_do_extenso():
    result = toggle_repeat(make_cifra(), 4)
    assert result["sequence"][4]["is_repeat"] is False
    result = set_repeat(result, 4, True)
    assert result["sequence"][4]["is_repeat"] is True
    # Deixar o Refrão sem nenhuma ocorrência por extenso é barrado.
    with pytest.raises(SectionEditError):
        set_repeat(make_cifra(), 2, True)
    with pytest.raises(SectionEditError):
        toggle_repeat(make_cifra(), 99)


def test_solo_inserir_e_remover():
    data = insert_solo_marker(make_cifra(), 5)  # no fim
    data = insert_solo_marker(data, 3, "[Solo de guitarra]")
    assert data["solo_markers"] == [
        {"insertion_index": 3, "label": "[Solo de guitarra]"},
        {"insertion_index": 5, "label": "[Solo]"},
    ]
    data = remove_solo_marker(data, 3)
    assert data["solo_markers"] == [{"insertion_index": 5, "label": "[Solo]"}]
    with pytest.raises(SectionEditError):
        remove_solo_marker(data, 3)
    with pytest.raises(SectionEditError):
        insert_solo_marker(make_cifra(), 6)
    with pytest.raises(SectionEditError):
        insert_solo_marker(make_cifra(), -1)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["sections"][1].update(name="Refrão"),          # nome duplicado
        lambda d: d["sequence"][0].update(section_index=99),       # índice inválido
        lambda d: d["sequence"][0].update(name="Outra"),           # nome dessincronizado
        lambda d: d["sequence"].pop(3),                            # seção órfã (Ponte)
        lambda d: d["sequence"][2].update(is_repeat=True),         # sem extenso
        lambda d: d.update(sections=[]),                           # sem seções
        lambda d: d["sections"][0].update(lines="G C9"),           # linhas inválidas
        lambda d: d.update(solo_markers=[{"insertion_index": 99, "label": "[Solo]"}]),
    ],
)
def test_validate_rejeita_integridade_quebrada(mutate):
    data = make_cifra()
    mutate(data)
    with pytest.raises(SectionEditError):
        validate_cifra_sections(data)


def test_validate_rejeita_nao_dict():
    with pytest.raises(SectionEditError):
        validate_cifra_sections(None)
    with pytest.raises(SectionEditError):
        validate_cifra_sections([1, 2])

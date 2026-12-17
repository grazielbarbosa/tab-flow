"""Correção manual das seções da cifra (issue #18).

Operações puras sobre o JSON ``Track.cifra_sections`` produzido pelo
parser (#4) e consumido pelo ``doc_builder`` (#9)::

    {
      "sections": [{"name": str, "occurrences": int,
                    "lines": [{"text": str, "backing_vocal": bool}]}],
      "sequence": [{"name": str, "section_index": int, "is_repeat": bool}],
      "chords":   [{"line": int, "start": int, "end": int, "chord": str}],
      "solo_markers": [{"insertion_index": int, "label": str}],  # opcional
    }

Toda operação recebe o dict, devolve um dict **novo** (o original nunca é
mutado) e valida a integridade do resultado: índices dentro do intervalo,
nomes de seção únicos e não vazios, toda seção referenciada na sequência
com pelo menos uma ocorrência por extenso (``is_repeat=False``) — sem
isso o Doc mostraria só a marcação e as linhas se perderiam.

``chords`` guarda posições no corpo original da cifra e é preservado sem
alteração: após edição manual ele pode ficar defasado, mas o negrito do
Doc é derivado das linhas renderizadas (#9) e os diagramas (#20) só usam
os nomes dos acordes. ``solo_markers`` segue o formato aceito pelo
``doc_builder`` (``insertion_index`` = posição na ``sequence`` antes da
qual o rótulo entra; ``len(sequence)`` = no fim).

Módulo puro, só biblioteca padrão.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Mapping

DEFAULT_SOLO_LABEL = "[Solo]"

# Tetos de tamanho/contagem (OWASP: entrada sem limite = DoS de memória/
# banco). Generosos para qualquer cifra real; só barram abuso/erro.
MAX_SECTIONS = 200
MAX_SEQUENCE_ITEMS = 1_000
MAX_LINES_PER_SECTION = 2_000
MAX_TOTAL_LINES = 10_000
MAX_LINE_LENGTH = 2_000
MAX_NAME_LENGTH = 200
MAX_CHORDS = 20_000
MAX_SOLO_MARKERS = 200
MAX_LABEL_LENGTH = 200
MAX_PAYLOAD_BYTES = 2_000_000


class SectionEditError(ValueError):
    """Edição inválida; a mensagem é segura para mostrar ao usuário."""


# ---------------------------------------------------------------------------
# Validação / normalização
# ---------------------------------------------------------------------------

def validate_cifra_sections(data: Any) -> dict:
    """Valida e devolve uma cópia normalizada de ``cifra_sections``.

    Normaliza: nomes com espaços das bordas removidos, ``backing_vocal``
    ausente vira ``False``, ``occurrences`` recalculado a partir da
    sequência, ``chords``/``solo_markers`` ausentes viram listas vazias.
    Chaves desconhecidas são preservadas.
    """
    if not isinstance(data, Mapping):
        raise SectionEditError("cifra_sections deve ser um objeto.")
    try:
        payload_size = len(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        payload_size = 0  # validações de tipo abaixo apontam o problema
    if payload_size > MAX_PAYLOAD_BYTES:
        raise SectionEditError("cifra_sections grande demais.")
    result = copy.deepcopy(dict(data))

    sections = result.get("sections")
    sequence = result.get("sequence")
    if not isinstance(sections, list) or not sections:
        raise SectionEditError("A cifra precisa de pelo menos uma seção.")
    if not isinstance(sequence, list) or not sequence:
        raise SectionEditError("A sequência da música está vazia.")
    if len(sections) > MAX_SECTIONS:
        raise SectionEditError("Seções demais na cifra.")
    if len(sequence) > MAX_SEQUENCE_ITEMS:
        raise SectionEditError("Sequência longa demais.")

    names: dict[str, int] = {}
    total_lines = 0
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            raise SectionEditError(f"Seção {index} inválida.")
        name = _clean_name(section.get("name"), f"Seção {index}")
        key = name.casefold()
        if key in names:
            raise SectionEditError(f"Nome de seção duplicado: {name!r}.")
        names[key] = index
        section["name"] = name
        lines = section.get("lines")
        if not isinstance(lines, list):
            raise SectionEditError(f"Seção {name!r} sem lista de linhas.")
        if len(lines) > MAX_LINES_PER_SECTION:
            raise SectionEditError(f"Seção {name!r} com linhas demais.")
        total_lines += len(lines)
        if total_lines > MAX_TOTAL_LINES:
            raise SectionEditError("Cifra com linhas demais no total.")
        for line in lines:
            if not isinstance(line, dict) or not isinstance(line.get("text"), str):
                raise SectionEditError(f"Linha inválida na seção {name!r}.")
            if len(line["text"]) > MAX_LINE_LENGTH:
                raise SectionEditError(f"Linha longa demais na seção {name!r}.")
            line["backing_vocal"] = bool(line.get("backing_vocal", False))

    references = [0] * len(sections)
    extenso = [0] * len(sections)
    for position, item in enumerate(sequence):
        if not isinstance(item, dict):
            raise SectionEditError(f"Item {position} da sequência inválido.")
        section_index = item.get("section_index")
        if not isinstance(section_index, int) or isinstance(section_index, bool):
            raise SectionEditError(f"Item {position} da sequência sem section_index válido.")
        if not 0 <= section_index < len(sections):
            raise SectionEditError(
                f"Item {position} da sequência aponta para a seção "
                f"{section_index}, que não existe."
            )
        expected_name = sections[section_index]["name"]
        if item.get("name") != expected_name:
            raise SectionEditError(
                f"Item {position} da sequência chama-se {item.get('name')!r}, "
                f"mas a seção {section_index} chama-se {expected_name!r}."
            )
        item["is_repeat"] = bool(item.get("is_repeat", False))
        references[section_index] += 1
        if not item["is_repeat"]:
            extenso[section_index] += 1

    for index, section in enumerate(sections):
        if references[index] == 0:
            raise SectionEditError(
                f"Seção {section['name']!r} não aparece na sequência."
            )
        if extenso[index] == 0:
            raise SectionEditError(
                f"Seção {section['name']!r} só aparece como repetição; "
                "pelo menos uma ocorrência precisa ser por extenso."
            )
        section["occurrences"] = references[index]

    chords = result.get("chords") or []
    if not isinstance(chords, list):
        raise SectionEditError("chords deve ser uma lista.")
    if len(chords) > MAX_CHORDS:
        raise SectionEditError("Acordes demais na cifra.")
    for chord in chords:
        if not isinstance(chord, dict):
            raise SectionEditError("Acorde inválido na cifra.")
        name_value = chord.get("chord")
        if name_value is not None and (
            not isinstance(name_value, str) or len(name_value) > 32
        ):
            raise SectionEditError("Nome de acorde inválido na cifra.")
    result["chords"] = chords

    markers = result.get("solo_markers") or []
    if not isinstance(markers, list):
        raise SectionEditError("solo_markers deve ser uma lista.")
    if len(markers) > MAX_SOLO_MARKERS:
        raise SectionEditError("Marcações de solo demais.")
    for marker in markers:
        if not isinstance(marker, dict):
            raise SectionEditError("Marcação de solo inválida.")
        insertion = marker.get("insertion_index")
        if not isinstance(insertion, int) or isinstance(insertion, bool):
            raise SectionEditError("Marcação de solo sem insertion_index válido.")
        if not 0 <= insertion <= len(sequence):
            raise SectionEditError(
                f"Marcação de solo na posição {insertion}, fora da sequência "
                f"(0–{len(sequence)})."
            )
        label = str(marker.get("label") or DEFAULT_SOLO_LABEL).strip()
        if len(label) > MAX_LABEL_LENGTH:
            raise SectionEditError("Rótulo de solo longo demais.")
        if not label:
            raise SectionEditError("Marcação de solo sem rótulo.")
        marker["label"] = label
    result["solo_markers"] = markers
    return result


def _clean_name(value: Any, context: str) -> str:
    name = str(value or "").strip()
    if not name:
        raise SectionEditError(f"{context} sem nome.")
    if len(name) > MAX_NAME_LENGTH:
        raise SectionEditError(f"{context} com nome longo demais.")
    if "[" in name or "]" in name:
        raise SectionEditError(f"Nome de seção não pode conter colchetes: {name!r}.")
    return name


def _check_index(index: Any, size: int, what: str) -> int:
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < size:
        raise SectionEditError(f"Índice de {what} fora do intervalo: {index!r}.")
    return index


def _remap_markers(data: dict, mapping: dict[int, int], new_length: int) -> None:
    """Reposiciona solo_markers: posição antiga -> nova (fim continua no fim)."""
    for marker in data.get("solo_markers") or []:
        old = marker["insertion_index"]
        marker["insertion_index"] = mapping.get(old, new_length)


# ---------------------------------------------------------------------------
# Operações
# ---------------------------------------------------------------------------

def rename_section(data: Mapping[str, Any], section_index: int, new_name: str) -> dict:
    """Renomeia a seção e todos os itens da sequência que a referenciam."""
    result = validate_cifra_sections(data)
    _check_index(section_index, len(result["sections"]), "seção")
    name = _clean_name(new_name, "Novo nome")
    for index, section in enumerate(result["sections"]):
        if index != section_index and section["name"].casefold() == name.casefold():
            raise SectionEditError(f"Já existe uma seção chamada {name!r}.")
    result["sections"][section_index]["name"] = name
    for item in result["sequence"]:
        if item["section_index"] == section_index:
            item["name"] = name
    return validate_cifra_sections(result)


def reorder_sequence(data: Mapping[str, Any], order: list[int]) -> dict:
    """Reordena a sequência; ``order`` é a permutação das posições atuais.

    Marcações de solo acompanham o item diante do qual estavam; a que
    estava no fim continua no fim.
    """
    result = validate_cifra_sections(data)
    sequence = result["sequence"]
    if sorted(order) != list(range(len(sequence))):
        raise SectionEditError(
            "A nova ordem precisa ser uma permutação das posições da sequência."
        )
    result["sequence"] = [sequence[position] for position in order]
    mapping = {old: new for new, old in enumerate(order)}
    _remap_markers(result, mapping, len(sequence))
    return validate_cifra_sections(result)


def move_sequence_item(data: Mapping[str, Any], from_index: int, to_index: int) -> dict:
    """Move um item da sequência para outra posição (arrastar e soltar)."""
    result = validate_cifra_sections(data)
    size = len(result["sequence"])
    _check_index(from_index, size, "item da sequência")
    _check_index(to_index, size, "item da sequência")
    order = list(range(size))
    order.insert(to_index, order.pop(from_index))
    return reorder_sequence(result, order)


def merge_sections(
    data: Mapping[str, Any],
    first_index: int,
    second_index: int,
    name: str | None = None,
) -> dict:
    """Funde duas seções numa só (linhas da primeira + linhas da segunda).

    Todos os itens da sequência que apontavam para qualquer uma das duas
    passam a apontar para a seção fundida, na posição da primeira.
    """
    result = validate_cifra_sections(data)
    sections = result["sections"]
    _check_index(first_index, len(sections), "seção")
    _check_index(second_index, len(sections), "seção")
    if first_index == second_index:
        raise SectionEditError("Escolha duas seções diferentes para fundir.")
    merged_name = _clean_name(name, "Nome da seção fundida") if name else sections[first_index]["name"]
    for index, section in enumerate(sections):
        if index not in (first_index, second_index) and section["name"].casefold() == merged_name.casefold():
            raise SectionEditError(f"Já existe uma seção chamada {merged_name!r}.")

    first_lines = sections[first_index]["lines"]
    second_lines = sections[second_index]["lines"]
    separator = (
        [{"text": "", "backing_vocal": False}]
        if first_lines and second_lines
        and first_lines[-1]["text"].strip() and second_lines[0]["text"].strip()
        else []
    )
    merged = {
        "name": merged_name,
        "occurrences": 0,  # recalculado na validação
        "lines": [*first_lines, *separator, *second_lines],
    }
    keep = min(first_index, second_index)
    drop = max(first_index, second_index)
    sections[keep] = merged
    del sections[drop]
    for item in result["sequence"]:
        if item["section_index"] in (first_index, second_index):
            item["section_index"] = keep
            item["name"] = merged_name
        elif item["section_index"] > drop:
            item["section_index"] -= 1
    return validate_cifra_sections(result)


def split_section(
    data: Mapping[str, Any],
    section_index: int,
    at_line: int,
    new_name: str,
) -> dict:
    """Divide a seção em duas a partir da linha ``at_line`` (0-based).

    A primeira parte mantém o nome/posição; a segunda vira seção nova logo
    depois. Na sequência, cada ocorrência da seção original vira duas
    ocorrências seguidas (parte 1 e parte 2), preservando extenso/repetição
    de cada uma — a música continua a mesma, só a estrutura muda.
    """
    result = validate_cifra_sections(data)
    sections = result["sections"]
    _check_index(section_index, len(sections), "seção")
    name = _clean_name(new_name, "Nome da nova seção")
    if any(s["name"].casefold() == name.casefold() for s in sections):
        raise SectionEditError(f"Já existe uma seção chamada {name!r}.")
    lines = sections[section_index]["lines"]
    if not isinstance(at_line, int) or isinstance(at_line, bool) or not 1 <= at_line < len(lines):
        raise SectionEditError(
            f"Linha de corte fora do intervalo: {at_line!r} "
            f"(a seção tem {len(lines)} linhas; corte entre 1 e {len(lines) - 1})."
        )
    sections[section_index] = {**sections[section_index], "lines": lines[:at_line]}
    sections.insert(
        section_index + 1,
        {"name": name, "occurrences": 0, "lines": lines[at_line:]},
    )

    new_sequence: list[dict] = []
    mapping: dict[int, int] = {}
    for position, item in enumerate(result["sequence"]):
        mapping[position] = len(new_sequence)
        if item["section_index"] == section_index:
            new_sequence.append(dict(item))
            new_sequence.append(
                {"name": name, "section_index": section_index + 1,
                 "is_repeat": item["is_repeat"]}
            )
        else:
            if item["section_index"] > section_index:
                item = {**item, "section_index": item["section_index"] + 1}
            new_sequence.append(item)
    result["sequence"] = new_sequence
    _remap_markers(result, mapping, len(new_sequence))
    return validate_cifra_sections(result)


def set_repeat(data: Mapping[str, Any], sequence_index: int, is_repeat: bool) -> dict:
    """Alterna uma ocorrência entre por extenso e só marcação de repetição."""
    result = validate_cifra_sections(data)
    _check_index(sequence_index, len(result["sequence"]), "item da sequência")
    result["sequence"][sequence_index]["is_repeat"] = bool(is_repeat)
    # A validação barra deixar a seção sem nenhuma ocorrência por extenso.
    return validate_cifra_sections(result)


def toggle_repeat(data: Mapping[str, Any], sequence_index: int) -> dict:
    result = validate_cifra_sections(data)
    _check_index(sequence_index, len(result["sequence"]), "item da sequência")
    current = result["sequence"][sequence_index]["is_repeat"]
    return set_repeat(result, sequence_index, not current)


def insert_solo_marker(
    data: Mapping[str, Any],
    insertion_index: int,
    label: str = DEFAULT_SOLO_LABEL,
) -> dict:
    """Insere ``[Solo]`` antes do item ``insertion_index`` da sequência.

    ``insertion_index == len(sequence)`` coloca a marcação no fim.
    """
    result = validate_cifra_sections(data)
    size = len(result["sequence"])
    if not isinstance(insertion_index, int) or isinstance(insertion_index, bool) \
            or not 0 <= insertion_index <= size:
        raise SectionEditError(
            f"Posição do solo fora da sequência: {insertion_index!r} (0–{size})."
        )
    clean_label = str(label or "").strip()
    if not clean_label:
        raise SectionEditError("Marcação de solo sem rótulo.")
    result["solo_markers"].append(
        {"insertion_index": insertion_index, "label": clean_label}
    )
    result["solo_markers"].sort(key=lambda marker: marker["insertion_index"])
    return validate_cifra_sections(result)


def remove_solo_marker(
    data: Mapping[str, Any],
    insertion_index: int,
    label: str | None = None,
) -> dict:
    """Remove a marcação de solo da posição indicada (a primeira que casar)."""
    result = validate_cifra_sections(data)
    markers = result["solo_markers"]
    for index, marker in enumerate(markers):
        if marker["insertion_index"] == insertion_index and (
            label is None or marker["label"] == label
        ):
            del markers[index]
            return validate_cifra_sections(result)
    raise SectionEditError(f"Não há marcação de solo na posição {insertion_index}.")

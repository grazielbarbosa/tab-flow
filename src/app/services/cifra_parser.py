"""Parser de cifra: deduplicação de seções e nomeação.

Recebe o corpo da cifra (texto monoespaçado, acordes sobre a letra, seções
marcadas como ``[Intro]``, ``[Primeira Parte]``, ``[Refrão]`` etc., como
produzido por ``cifra_scraper.Cifra.body``) e devolve a estrutura ordenada
de seções deduplicadas:

- trechos idênticos (mesmos acordes e letra) aparecem uma única vez em
  ``sections``; as repetições viram apenas marcações na ``sequence``;
- a repetição é detectada pelo conteúdo normalizado, ignorando a tag;
- o nome da seção é a tag mais frequente entre as ocorrências; sem tag,
  trechos repetidos viram ``Refrão``, ``Refrão 2``... e trechos únicos
  viram ``Estrofe N``;
- linhas inteiras entre parênteses são marcadas como contracanto/backing
  vocal;
- as linhas originais são preservadas (alinhamento dos acordes) nas
  seções mantidas.

Módulo puro, só biblioteca padrão.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

_TAG_LINE = re.compile(r"^\s*\[(?P<tag>[^\]]+)\]\s*(?P<rest>.*)$")


@dataclass(frozen=True)
class ParsedLine:
    """Linha original da cifra, com marcação de backing vocal."""

    text: str
    backing_vocal: bool = False


@dataclass(frozen=True)
class Section:
    """Seção única (deduplicada) da cifra."""

    name: str
    lines: tuple[ParsedLine, ...]
    occurrences: int = 1

    @property
    def text_lines(self) -> list[str]:
        return [line.text for line in self.lines]


@dataclass(frozen=True)
class SequenceItem:
    """Posição na sequência da música.

    ``is_repeat=False`` é a ocorrência que apresenta a seção por extenso;
    ``is_repeat=True`` é só a marcação de repetição (ex.: ``[Refrão]``).
    """

    name: str
    section_index: int
    is_repeat: bool = False


@dataclass(frozen=True)
class ParsedCifra:
    sections: tuple[Section, ...] = field(default_factory=tuple)
    sequence: tuple[SequenceItem, ...] = field(default_factory=tuple)

    def render(self) -> str:
        """Texto deduplicado: seções por extenso e repetições como marcação."""
        blocks: list[str] = []
        for item in self.sequence:
            if item.is_repeat:
                blocks.append(f"[{item.name}]")
            else:
                section = self.sections[item.section_index]
                blocks.append("\n".join([f"[{section.name}]", *section.text_lines]))
        return "\n\n".join(blocks)


@dataclass
class _Block:
    tag: str | None
    lines: list[str]


def _is_backing_vocal(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) > 2 and stripped.startswith("(") and stripped.endswith(")")


def _split_blocks(body: str) -> list[_Block]:
    """Separa o corpo em blocos por marcações ``[Seção]`` e linhas em branco.

    Linha em branco sempre separa blocos. Depois, um bloco sem tag que vem
    logo após um bloco com tag é tratado como continuação daquela seção
    (cifras costumam ter linha em branco no meio da seção), a menos que o
    conteúdo dele se repita em outro bloco — aí ele é uma ocorrência
    própria, candidata a marcação de repetição.
    """
    blocks: list[_Block] = []
    current: _Block | None = None

    def flush() -> None:
        nonlocal current
        if current is not None:
            lines = current.lines
            while lines and not lines[0].strip():
                lines.pop(0)
            while lines and not lines[-1].strip():
                lines.pop()
            if any(line.strip() for line in lines):
                blocks.append(current)
        current = None

    for raw_line in body.split("\n"):
        line = raw_line.rstrip()
        tag_match = _TAG_LINE.match(line)
        if tag_match:
            flush()
            current = _Block(tag=tag_match.group("tag").strip(), lines=[])
            rest = tag_match.group("rest").rstrip()
            if rest.strip():
                # Ex.: "[Intro] G  C9  G" — os acordes fazem parte do bloco.
                current.lines.append(rest)
            continue
        if not line.strip():
            flush()
            continue
        if current is None:
            current = _Block(tag=None, lines=[])
        current.lines.append(line)
    flush()
    return _merge_continuations(blocks)


def _merge_continuations(blocks: list[_Block]) -> list[_Block]:
    counts = Counter(_content_key(block) for block in blocks)
    merged: list[_Block] = []
    for block in blocks:
        if (
            block.tag is None
            and merged
            and merged[-1].tag is not None
            and counts[_content_key(block)] == 1
        ):
            merged[-1].lines.extend(["", *block.lines])
        else:
            merged.append(block)
    return merged


def _content_key(block: _Block) -> tuple[str, ...]:
    """Conteúdo normalizado para detectar repetição, ignorando a tag.

    Espaços colapsados e caixa ignorada: diferença só de alinhamento ou de
    maiúsculas não cria seção nova; acorde ou palavra diferente, sim.
    """
    return tuple(
        " ".join(line.split()).casefold() for line in block.lines if line.strip()
    )


def _tag_key(tag: str) -> str:
    return " ".join(tag.split()).casefold()


def parse_cifra_body(body: str) -> ParsedCifra:
    """Deduplica as seções do corpo da cifra e nomeia cada uma."""
    blocks = _split_blocks(body)
    if not blocks:
        return ParsedCifra()

    # Agrupa blocos idênticos mantendo a ordem da primeira ocorrência.
    groups: dict[tuple[str, ...], list[int]] = {}
    order: list[tuple[str, ...]] = []
    for index, block in enumerate(blocks):
        key = _content_key(block)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(index)

    # Nome de cada grupo: tag mais frequente; sem tag, Refrão/Estrofe.
    names: dict[tuple[str, ...], str] = {}
    refrain_count = 0
    verse_count = 0
    for key in order:
        occurrences = groups[key]
        tags = [blocks[i].tag for i in occurrences if blocks[i].tag]
        if tags:
            # Empate fica com a tag que apareceu primeiro.
            best_key = Counter(_tag_key(tag) for tag in tags).most_common(1)[0][0]
            names[key] = next(tag for tag in tags if _tag_key(tag) == best_key)
        elif len(occurrences) > 1:
            refrain_count += 1
            names[key] = "Refrão" if refrain_count == 1 else f"Refrão {refrain_count}"
        else:
            verse_count += 1
            names[key] = f"Estrofe {verse_count}"

    # Seções distintas com o mesmo nome ganham sufixo para a marcação de
    # repetição não ficar ambígua (ex.: dois [Refrão] com conteúdo diverso).
    used: Counter[str] = Counter()
    for key in order:
        used[names[key]] += 1
        if used[names[key]] > 1:
            names[key] = f"{names[key]} {used[names[key]]}"

    sections: list[Section] = []
    section_index_by_key: dict[tuple[str, ...], int] = {}
    for key in order:
        first = blocks[groups[key][0]]
        section_index_by_key[key] = len(sections)
        sections.append(
            Section(
                name=names[key],
                lines=tuple(
                    ParsedLine(text=line, backing_vocal=_is_backing_vocal(line))
                    for line in first.lines
                ),
                occurrences=len(groups[key]),
            )
        )

    seen: set[tuple[str, ...]] = set()
    sequence: list[SequenceItem] = []
    for block in blocks:
        key = _content_key(block)
        sequence.append(
            SequenceItem(
                name=names[key],
                section_index=section_index_by_key[key],
                is_repeat=key in seen,
            )
        )
        seen.add(key)

    return ParsedCifra(sections=tuple(sections), sequence=tuple(sequence))


# Alias descritivo para quem chama pelo efeito, não pela etapa.
deduplicate_cifra = parse_cifra_body

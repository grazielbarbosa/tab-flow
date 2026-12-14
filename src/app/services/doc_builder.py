"""Montagem do Google Doc estruturado da música (issue #9).

Módulo puro (só stdlib): recebe os dados já persistidos na ``Track``
(artist/title/musical_key/cifra_sections) e produz o texto final do
documento mais os intervalos de caracteres dos acordes, para a integração
aplicar negrito via Docs API. Nenhuma chamada ao Google acontece aqui.

Limitação conhecida: ``cifra_sections["chords"]`` guarda as posições dos
acordes nas linhas do *body original* da cifra, não nas seções
deduplicadas que vão para o documento. Por isso os intervalos de negrito
são derivados das próprias linhas renderizadas, com uma heurística
determinística de "linha de acordes" (ver ``_chord_spans_in_line``):
linhas em que todos os tokens são acordes/separadores/rótulo de seção
têm os acordes marcados; linhas de letra não são marcadas. Acordes
embutidos no meio de uma linha de letra (formato raro no Cifra Club, que
alterna linha de acordes e linha de letra) não recebem negrito.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

FONT_FAMILY = "Roboto Mono"

# Acorde: raiz, qualidade, extensões e baixo opcional.
# Ex.: G, Am7, F7M, C9, G/B, D7/F#, Bb9, F#m7(b5), Csus4, Gadd9, E7(4/9)
_CHORD_RE = re.compile(
    r"^[A-G](?:#|b)?"
    r"(?:maj|min|dim|aug|sus[24]?|add\d+|m(?!aj)|ø|°)?"
    r"\d{0,2}"
    r"(?:M|\([^)]*\))*"
    r"(?:/[A-G](?:#|b)?)?$"
)
_TOKEN_RE = re.compile(r"\S+")
# Rótulos que podem abrir uma linha de acordes: [Intro], Intro:, Parte 1:
_LABEL_RE = re.compile(r"^(?:\[[^\]]+\]|[A-Za-zÀ-ÿ][\wÀ-ÿ ]{0,20}:)$")
_SEPARATORS = {"|", "-", "–", "—", "/", "\\", "(", ")", ":", "x2", "2x", "3x", "4x"}


@dataclass(frozen=True)
class BoldRange:
    """Intervalo [start, end) de caracteres para negrito no texto final."""

    start: int
    end: int

    def text_in(self, document: str) -> str:
        return document[self.start : self.end]


@dataclass(frozen=True)
class BuiltDocument:
    text: str
    bold_ranges: tuple[BoldRange, ...] = field(default_factory=tuple)
    title_range: BoldRange | None = None
    font_family: str = FONT_FAMILY


def _is_chord_token(token: str) -> bool:
    core = token.strip("(),")
    return bool(core) and bool(_CHORD_RE.match(core))


def _chord_spans_in_line(line: str) -> list[tuple[int, int]]:
    """Spans (start, end) dos acordes se a linha for uma linha de acordes.

    Linha de acordes = todos os tokens são acordes, separadores ou um
    rótulo inicial ([Intro], Intro:). Qualquer palavra de letra na linha
    desqualifica a linha inteira, evitando negrito em palavras como "A".
    """
    tokens = [(m.group(), m.start(), m.end()) for m in _TOKEN_RE.finditer(line)]
    if not tokens:
        return []
    spans: list[tuple[int, int]] = []
    for index, (token, start, end) in enumerate(tokens):
        if token in _SEPARATORS:
            continue
        if index == 0 and _LABEL_RE.match(token):
            continue
        if _is_chord_token(token):
            # Negrito só no acorde, sem parênteses/vírgula ao redor.
            core_start = start + (len(token) - len(token.lstrip("(),")))
            core_end = end - (len(token) - len(token.rstrip("(),")))
            spans.append((core_start, core_end))
            continue
        return []
    return spans


def _normalize_solo_markers(
    solo_markers: Mapping[int, Any] | Iterable[Any] | None,
) -> dict[int, list[str]]:
    """Normaliza marcações de solo para {índice_na_sequence: [rótulos]}.

    Aceita: dict {índice: rótulo|[rótulos]}, iterável de tuplas
    (índice, rótulo) ou de dicts {"insertion_index": i, "label": "[Solo]"}
    (formato compatível com o SoloPlacement da issue #8).
    """
    normalized: dict[int, list[str]] = {}
    if not solo_markers:
        return normalized
    items: Iterable[Any]
    if isinstance(solo_markers, Mapping):
        items = solo_markers.items()
    else:
        items = solo_markers
    for item in items:
        if isinstance(item, Mapping):
            index = int(item.get("insertion_index", 0))
            label = str(item.get("label") or "[Solo]")
            normalized.setdefault(index, []).append(label)
        else:
            index, label = item
            if isinstance(label, (list, tuple)):
                normalized.setdefault(int(index), []).extend(str(x) for x in label)
            else:
                normalized.setdefault(int(index), []).append(str(label))
    return normalized


def build_document(
    *,
    artist: str | None = None,
    title: str | None = None,
    musical_key: str | None = None,
    youtube_url: str | None = None,
    bpm: float | None = None,
    cifra_sections: Mapping[str, Any] | None = None,
    tabs: str | None = None,
    solo_markers: Mapping[int, Any] | Iterable[Any] | None = None,
) -> BuiltDocument:
    """Monta o texto do Doc e os intervalos de negrito dos acordes.

    Ordem: cabeçalho (Artista - Música, tom, BPM, YouTube), seções na
    ordem da ``sequence`` (repetição vira só ``[Nome]``), marcações de
    solo inseridas antes do item da sequence indicado e tablatura ao
    final. Sem timestamps.
    """
    chunks: list[str] = []
    length = 0
    bold: list[BoldRange] = []

    def emit(text: str) -> int:
        nonlocal length
        start = length
        chunks.append(text)
        length += len(text)
        return start

    # --- Cabeçalho ---
    heading = " - ".join(part for part in (artist, title) if part) or "Música"
    title_start = emit(heading + "\n")
    title_range = BoldRange(title_start, title_start + len(heading))
    if musical_key:
        emit(f"Tom: {musical_key}\n")
    if bpm:
        emit(f"BPM: {bpm:.0f}\n")
    if youtube_url:
        emit(f"YouTube: {youtube_url}\n")
    emit("\n")

    # --- Seções deduplicadas na ordem da música ---
    data = cifra_sections or {}
    sections = list(data.get("sections") or [])
    sequence = list(data.get("sequence") or [])
    if not sequence and sections:
        sequence = [
            {"name": s.get("name"), "section_index": i, "is_repeat": False}
            for i, s in enumerate(sections)
        ]
    solos = _normalize_solo_markers(solo_markers)

    def emit_solos(index: int) -> None:
        for label in solos.get(index, []):
            emit(f"{label}\n\n")

    for position, item in enumerate(sequence):
        emit_solos(position)
        name = item.get("name") or "Seção"
        emit(f"[{name}]\n")
        if not item.get("is_repeat"):
            section_index = item.get("section_index")
            section = (
                sections[section_index]
                if isinstance(section_index, int) and 0 <= section_index < len(sections)
                else {}
            )
            for line in section.get("lines") or []:
                text = line.get("text", "") if isinstance(line, Mapping) else str(line)
                line_start = emit(text + "\n")
                for start, end in _chord_spans_in_line(text):
                    bold.append(BoldRange(line_start + start, line_start + end))
        emit("\n")
    emit_solos(len(sequence))

    # --- Diagramas de acordes ---
    if cifra_sections:
        from app.services.chord_diagrams import extract_unique_chords, render_chord_sheet

        sheet = render_chord_sheet(extract_unique_chords(cifra_sections))
        if sheet.strip():
            emit("[Acordes]\n\n")
            emit(sheet.rstrip() + "\n\n")

    # --- Tablatura ao final ---
    if tabs and tabs.strip():
        emit("[Tablatura]\n\n")
        emit(tabs.strip() + "\n")

    text = "".join(chunks).rstrip("\n") + "\n"
    return BuiltDocument(
        text=text,
        bold_ranges=tuple(bold),
        title_range=title_range,
    )

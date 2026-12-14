"""Transposição de tom e sugestão de capotraste (módulo puro, stdlib).

Trabalha sobre o texto monoespaçado da cifra deduplicada: linhas de acordes
são transpostas preservando o alinhamento sobre a letra sempre que possível;
linhas de letra pura não são tocadas.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass

SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
NOTE_VALUES = {
    "C": 0, "B#": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4,
    "Fb": 4, "E#": 5, "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8,
    "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11,
}
# Tons cuja grafia usa bemóis.
FLAT_KEYS = {"F", "Bb", "Eb", "Ab", "Db", "Gb", "Dm", "Gm", "Cm", "Fm", "Bbm", "Ebm"}

# Fundamental + qualidade/extensões + baixo invertido opcional.
# A qualidade aceita o vocabulário comum de cifra: m, maj7, 7M, dim, aug,
# sus4, add9, 7(9), m7(b5), 6/9 (a barra aqui não é baixo), etc.
CHORD_PATTERN = re.compile(
    r"^(?P<root>[A-G](?:#|b)?)"
    r"(?P<quality>(?:m(?!aj)|maj|min|dim|aug|sus|add|M|°|ø)?"
    r"(?:\d{1,2})?"
    r"(?:M|maj7|maj9)?"
    r"(?:\((?:[#b]?\d{1,2}|[#b][^)]*)\)|\([^)]*\))*"
    r"(?:(?:sus|add)\d{1,2})?"
    r"(?:/\d{1,2})?)"
    r"(?:/(?P<bass>[A-G](?:#|b)?))?$"
)
_TOKEN_PATTERN = re.compile(r"\S+")
_SECTION_TAG = re.compile(r"^\[[^\]]+\]$")
_SEPARATORS = {"|", "-", "–", "(", ")", "/", "\\", "x2", "2x", "x3", "3x", "x4", "4x", "%"}


@dataclass(frozen=True)
class Chord:
    root: str
    quality: str = ""
    bass: str | None = None

    def __str__(self) -> str:
        return self.root + self.quality + (f"/{self.bass}" if self.bass else "")


@dataclass(frozen=True)
class CapoSuggestion:
    capo: int
    shape_key: str  # tom das formas tocadas (sem considerar o capotraste)
    score: int  # menor = forma mais simples


def parse_chord(text: str) -> Chord | None:
    """Faz parse de um acorde; devolve None se o texto não for um acorde."""
    match = CHORD_PATTERN.match(text.strip())
    if not match:
        return None
    return Chord(match.group("root"), match.group("quality") or "", match.group("bass"))


def _use_flats(semitones: int, target_key: str | None) -> bool:
    if target_key:
        return target_key.strip() in FLAT_KEYS
    return semitones < 0


def _transpose_note(note: str, semitones: int, flats: bool) -> str:
    value = (NOTE_VALUES[note] + semitones) % 12
    return (FLAT_NAMES if flats else SHARP_NAMES)[value]


def transpose_chord(chord: str, semitones: int, target_key: str | None = None) -> str:
    parsed = parse_chord(chord)
    if parsed is None:
        return chord
    flats = _use_flats(semitones, target_key)
    root = _transpose_note(parsed.root, semitones, flats)
    bass = _transpose_note(parsed.bass, semitones, flats) if parsed.bass else None
    return str(Chord(root, parsed.quality, bass))


def is_chord_line(line: str) -> bool:
    """True se a linha é de acordes (e não letra).

    Exige que todos os tokens sejam acordes, tags de seção ou separadores,
    com pelo menos um acorde. Assim, letra com palavras como "A" ou "E"
    (artigo/conjunção em português) não é confundida com acorde.
    """
    tokens = line.split()
    if not tokens:
        return False
    chords = 0
    for token in tokens:
        clean = token.strip("(),")
        if _SECTION_TAG.match(token) or clean in _SEPARATORS or token in _SEPARATORS:
            continue
        if parse_chord(clean):
            chords += 1
            continue
        return False
    return chords > 0


def transpose_line(line: str, semitones: int, target_key: str | None = None) -> str:
    """Transpõe os acordes da linha preservando o alinhamento quando possível.

    Cada acorde tenta ficar na coluna original; se o acorde anterior cresceu
    e invadiu o espaço, os seguintes deslocam o mínimo necessário (pelo menos
    um espaço de separação), sem sobrepor.
    """
    if semitones % 12 == 0 or not is_chord_line(line):
        return line
    pieces: list[str] = []
    cursor = 0  # próxima coluna livre na saída
    for match in _TOKEN_PATTERN.finditer(line):
        token = match.group()
        clean = token.strip("(),")
        prefix_len = len(token) - len(token.lstrip("(),"))
        suffix = token[prefix_len + len(clean):]
        if parse_chord(clean) and not _SECTION_TAG.match(token):
            new_token = token[:prefix_len] + transpose_chord(clean, semitones, target_key) + suffix
        else:
            new_token = token
        start = cursor + 1 if pieces and match.start() <= cursor else match.start()
        if start > cursor:
            pieces.append(" " * (start - cursor))
            cursor = start
        pieces.append(new_token)
        cursor += len(new_token)
    return "".join(pieces).rstrip()


def transpose_sections(sections, semitones: int, target_key: str | None = None):
    """Transpõe as seções deduplicadas sem alterar o original.

    Aceita o dict de ``Track.cifra_sections`` ({"sections": [...], ...}) ou
    uma lista de seções; cada seção tem ``lines`` com dicts {"text": ...}.
    Linhas de letra pura ficam intactas (ver ``is_chord_line``). Se houver a
    lista ``chords`` (posições no corpo original), os nomes são transpostos e
    o ``end`` ajustado ao novo comprimento.
    """
    result = copy.deepcopy(sections)
    section_list = result["sections"] if isinstance(result, dict) else result
    for section in section_list:
        for line in section.get("lines", []):
            if isinstance(line, dict) and "text" in line:
                line["text"] = transpose_line(line["text"], semitones, target_key)
    if isinstance(result, dict):
        for span in result.get("chords", []):
            new_chord = transpose_chord(span["chord"], semitones, target_key)
            span["chord"] = new_chord
            span["end"] = span["start"] + len(new_chord)
    return result


def _parse_key(key: str) -> tuple[int, bool]:
    """(valor da fundamental, é menor) a partir de 'G', 'F#m', 'Bb'..."""
    match = re.match(r"^([A-G](?:#|b)?)(m)?$", key.strip())
    if not match:
        raise ValueError(f"Tom inválido: {key!r}")
    return NOTE_VALUES[match.group(1)], bool(match.group(2))


# Simplicidade das formas por tom (menor = mais simples de tocar).
_MAJOR_SHAPE_SCORE = {"C": 0, "G": 0, "D": 1, "A": 1, "E": 1, "F": 2, "Bb": 3,
                      "Eb": 4, "Ab": 5, "Db": 6, "Gb": 6, "B": 4, "F#": 5}
_MINOR_SHAPE_SCORE = {"Am": 0, "Em": 0, "Dm": 1, "Bm": 2, "F#m": 3, "C#m": 4,
                      "Gm": 3, "Cm": 4, "Fm": 4, "Bbm": 5, "Ebm": 6, "G#m": 5}


def suggest_capo(original_key: str, target_key: str) -> list[CapoSuggestion]:
    """Posições de capotraste (0–7) para tocar em ``target_key``.

    Para cada posição, a forma tocada é o tom ``target - capo``; a lista vem
    ordenada da forma mais simples para a mais difícil (empate: capo menor).
    ``original_key`` entra para validar/documentar a transposição pedida.
    """
    _parse_key(original_key)
    target_value, target_minor = _parse_key(target_key)
    suggestions = []
    for capo in range(8):
        shape_value = (target_value - capo) % 12
        flats = target_key.strip() in FLAT_KEYS
        shape_root = (FLAT_NAMES if flats else SHARP_NAMES)[shape_value]
        shape_key = shape_root + ("m" if target_minor else "")
        table = _MINOR_SHAPE_SCORE if target_minor else _MAJOR_SHAPE_SCORE
        # Grafia alternativa (ex.: F# vs Gb) pode ter score próprio.
        alt_root = (SHARP_NAMES if flats else FLAT_NAMES)[shape_value]
        score = min(table.get(shape_key, 9), table.get(alt_root + ("m" if target_minor else ""), 9))
        suggestions.append(CapoSuggestion(capo=capo, shape_key=shape_key, score=score))
    # Sem capotraste e já em forma simples vence formas igualmente simples
    # que exigiriam capo.
    return sorted(
        suggestions,
        key=lambda s: (s.score - (1 if s.capo == 0 and s.score <= 1 else 0), s.capo),
    )


def semitones_between(original_key: str, target_key: str) -> int:
    """Semitons (com sinal, caminho mais curto) entre dois tons."""
    original, _ = _parse_key(original_key)
    target, _ = _parse_key(target_key)
    diff = (target - original) % 12
    return diff - 12 if diff > 6 else diff

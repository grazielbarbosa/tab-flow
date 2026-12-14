"""Diagramas de acordes em texto monoespaçado (issue #20).

Formas tocáveis em violão/guitarra, afinação padrão (E A D G B e):
formas abertas explícitas para os acordes mais comuns do louvor e
pestanas (shapes de E e de A) geradas para as demais tonalidades.

Módulo puro (stdlib). Acorde sem forma conhecida não quebra nada:
``render_diagram`` devolve ``None`` e ``render_chord_sheet`` lista os
acordes sem diagrama ao final.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Cordas da grave para a aguda; casas -1 = não tocar, 0 = solta.
STRING_NAMES = ("E", "A", "D", "G", "B", "e")
OPEN_PITCHES = (40, 45, 50, 55, 59, 64)  # E2 A2 D3 G3 B3 E4 (MIDI)

NOTE_TO_PC = {
    "C": 0, "B#": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3,
    "E": 4, "Fb": 4, "F": 5, "E#": 5, "F#": 6, "Gb": 6, "G": 7,
    "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11,
}

CHORD_RE = re.compile(
    r"^([A-G](?:#|b)?)"
    r"(m7\(b5\)|m7b5|7M|maj7|M7|m7|7|9|11|13|6/9|6|sus4|sus2|sus|add9|dim7|dim|aug|m|)"
    r"(?:\([^)]*\))?"
    r"(?:/([A-G](?:#|b)?))?$"
)

# Normaliza a qualidade para a chave interna das formas.
_QUALITY_ALIASES = {
    "": "", "m": "m", "7": "7", "7M": "maj7", "maj7": "maj7", "M7": "maj7",
    "m7": "m7", "9": "9", "sus4": "sus4", "sus": "sus4", "sus2": "sus2",
    "add9": "add9", "dim": "dim", "dim7": "dim7", "aug": "aug",
    "m7(b5)": "m7b5", "m7b5": "m7b5", "6": "6", "6/9": "6/9",
    "11": "11", "13": "13",
}


@dataclass(frozen=True)
class ChordShape:
    frets: tuple[int, ...]  # 6 casas, E A D G B e; -1 = não tocar
    fingers: tuple[int, ...] | None = None  # 0 = solta/não tocar

    @property
    def base_fret(self) -> int:
        played = [f for f in self.frets if f > 0]
        has_open = any(f == 0 for f in self.frets)
        return min(played) if played and min(played) > 1 and not has_open else 1


def _shape(frets: str, fingers: str | None = None) -> ChordShape:
    parsed = tuple(-1 if c in "xX" else int(c) for c in frets.replace(" ", ""))
    parsed_fingers = (
        tuple(0 if c in "xX0" else int(c) for c in fingers.replace(" ", ""))
        if fingers
        else None
    )
    return ChordShape(parsed, parsed_fingers)


# Formas abertas / usuais (casas da corda E grave para a e aguda).
OPEN_SHAPES: dict[str, ChordShape] = {
    # Maiores
    "C": _shape("x32010", "x32010"), "D": _shape("xx0232", "xx0132"),
    "E": _shape("022100", "023100"), "F": _shape("133211", "134211"),
    "G": _shape("320003", "210003"), "A": _shape("x02220", "x01230"),
    "Bb": _shape("x13331", "x12341"), "Eb": _shape("x65343"),
    # Menores
    "Am": _shape("x02210", "x02310"), "Bm": _shape("x24432", "x13421"),
    "Dm": _shape("xx0231", "xx0231"), "Em": _shape("022000", "023000"),
    "F#m": _shape("244222", "134111"), "C#m": _shape("x46654"),
    "Gm": _shape("355333", "134111"), "Cm": _shape("x35543"),
    # Dominantes 7
    "A7": _shape("x02020", "x02030"), "B7": _shape("x21202", "x21304"),
    "C7": _shape("x32310", "x32410"), "D7": _shape("xx0212", "xx0213"),
    "E7": _shape("020100", "020100"), "G7": _shape("320001", "210001"),
    # Maj7 (7M)
    "Cmaj7": _shape("x32000", "x32000"), "Dmaj7": _shape("xx0222", "xx0111"),
    "Emaj7": _shape("021100"), "Fmaj7": _shape("xx3210", "xx3210"),
    "Gmaj7": _shape("320002", "210003"), "Amaj7": _shape("x02120"),
    "Bbmaj7": _shape("x13231"), "Ebmaj7": _shape("xx1333"),
    # m7
    "Am7": _shape("x02010", "x02010"), "Bm7": _shape("x24232"),
    "Dm7": _shape("xx0211", "xx0211"), "Em7": _shape("020000", "020000"),
    "F#m7": _shape("242222"), "C#m7": _shape("x46454"),
    "Gm7": _shape("353333"), "Cm7": _shape("x35343"),
    # sus4 / sus2 / add9 / 9
    "Asus4": _shape("x02230"), "Dsus4": _shape("xx0233"),
    "Esus4": _shape("022200"), "Gsus4": _shape("330013"),
    "Asus2": _shape("x02200"), "Dsus2": _shape("xx0230"),
    "Esus2": _shape("024400"), "Cadd9": _shape("x32033", "x32034"),
    "Gadd9": _shape("300203"), "Dadd9": _shape("xx0252"),
    "A9": _shape("x02423"), "C9": _shape("x32333"), "D9": _shape("xx0210"),
    "E9": _shape("020102"), "G9": _shape("300001"),
    # Diminutos / meio-diminutos / aumentados
    "Bdim": _shape("x2313x"), "C#dim": _shape("x3424x"),
    "Ddim": _shape("xx0131"), "F#dim": _shape("2x121x"),
    "Bm7b5": _shape("x2323x"), "F#m7b5": _shape("2x221x"),
    "Caug": _shape("x32110"), "Eaug": _shape("032110"),
    # Baixo invertido frequente
    "G/B": _shape("x20033", "x10034"), "D/F#": _shape("2x0232", "2x0132"),
    "C/E": _shape("032010"), "Am/G": _shape("302210"),
    "Em/D": _shape("xx0000"), "A/C#": _shape("x42220"),
    "C/G": _shape("332010"), "F/A": _shape("x03211"),
    "G/F": _shape("1x0003"), "D/C": _shape("x30232"),
    "Bm/A": _shape("x04432"), "Em/B": _shape("x22000"),
    "A/E": _shape("002220"), "E/G#": _shape("422100"),
    "F/C": _shape("x33211"), "Bb/D": _shape("xx0331"),
}

# Pestanas: offsets a partir da casa da fundamental (r).
# Shape de E: fundamental na 6ª corda. Shape de A: na 5ª corda.
_BARRE_TEMPLATES: dict[str, dict[str, tuple[int | None, ...]]] = {
    "E": {
        "": (0, 2, 2, 1, 0, 0), "m": (0, 2, 2, 0, 0, 0),
        "7": (0, 2, 0, 1, 0, 0), "m7": (0, 2, 0, 0, 0, 0),
        "maj7": (0, 2, 1, 1, 0, 0), "sus4": (0, 2, 2, 2, 0, 0),
        "add9": (0, 2, 2, 1, 0, 2), "dim": (0, 1, 2, 1, 0, None),
        "m7b5": (0, 1, 0, 0, 0, None),
    },
    "A": {
        "": (None, 0, 2, 2, 2, 0), "m": (None, 0, 2, 2, 1, 0),
        "7": (None, 0, 2, 0, 2, 0), "m7": (None, 0, 2, 0, 1, 0),
        "maj7": (None, 0, 2, 1, 2, 0), "sus4": (None, 0, 2, 2, 3, 0),
        "dim": (None, 0, 1, 2, 1, None), "m7b5": (None, 0, 1, 0, 1, None),
    },
}
_ROOT_STRING = {"E": 0, "A": 1}  # índice da corda da fundamental


def parse_chord(chord: str) -> tuple[str, str, str | None] | None:
    """(fundamental, qualidade_normalizada, baixo) ou None se não for acorde."""
    match = CHORD_RE.match(chord.strip())
    if not match:
        return None
    root, quality, bass = match.groups()
    return root, _QUALITY_ALIASES.get(quality, quality), bass


def _barre_shape(root: str, quality: str) -> ChordShape | None:
    root_pc = NOTE_TO_PC[root]
    candidates: list[ChordShape] = []
    for shape_name, templates in _BARRE_TEMPLATES.items():
        offsets = templates.get(quality)
        if offsets is None:
            continue
        string = _ROOT_STRING[shape_name]
        root_fret = (root_pc - OPEN_PITCHES[string]) % 12
        if root_fret == 0:
            root_fret = 12  # pestana na casa 12 em vez de corda solta
        frets = tuple(-1 if o is None else root_fret + o for o in offsets)
        if max(frets) <= 15:
            candidates.append(ChordShape(frets))
    if not candidates:
        return None
    # Prefere a forma mais baixa no braço.
    return min(candidates, key=lambda s: (max(s.frets), s.base_fret))


def _slash_shape(root: str, quality: str, bass: str) -> ChordShape | None:
    """Tenta adaptar a forma base colocando o baixo na corda mais grave possível."""
    base = find_shape(root + ("" if quality == "" else quality))
    if base is None:
        return None
    bass_pc = NOTE_TO_PC[bass]
    frets = list(base.frets)
    # Se o baixo já é a nota mais grave soando, a forma serve.
    sounding = [(OPEN_PITCHES[i] + f) % 12 for i, f in enumerate(frets) if f >= 0]
    if sounding and sounding[0] == bass_pc:
        return base
    for string in (0, 1):
        fret = (bass_pc - OPEN_PITCHES[string]) % 12
        # Baixo precisa caber perto da forma (até 3 casas acima da base).
        if fret <= base.base_fret + 3:
            frets[string] = fret
            if string == 0:
                return ChordShape(tuple(frets))
            frets[0] = -1
            return ChordShape(tuple(frets))
    return None


def find_shape(chord: str) -> ChordShape | None:
    """Forma tocável do acorde, ou None se desconhecida."""
    parsed = parse_chord(chord)
    if parsed is None:
        return None
    root, quality, bass = parsed
    # Chave canônica das formas abertas (maj7 também aceita grafia 7M).
    canonical = root + quality + (f"/{bass}" if bass else "")
    if canonical in OPEN_SHAPES:
        return OPEN_SHAPES[canonical]
    if bass:
        return _slash_shape(root, quality, bass)
    return _barre_shape(root, quality)


def render_diagram(chord: str) -> str | None:
    """Diagrama monoespaçado do acorde, ou None sem forma conhecida.

    Exemplo:
        G
        E  A  D  G  B  e
        3  2  0  0  0  3
        2  1  .  .  .  3   <- dedos, quando conhecidos
    """
    shape = find_shape(chord)
    if shape is None:
        return None
    title = chord.strip()
    if shape.base_fret > 1:
        title += f" (casa {shape.base_fret})"
    lines = [title, "  ".join(STRING_NAMES)]
    lines.append("  ".join("x" if f < 0 else str(f) for f in shape.frets))
    if shape.fingers:
        lines.append(
            "  ".join("." if d == 0 else str(d) for d in shape.fingers)
        )
    return "\n".join(lines)


def render_chord_sheet(chords: list[str], per_row: int = 3) -> str:
    """Bloco de diagramas lado a lado, deduplicado, na ordem recebida."""
    seen: list[str] = []
    for chord in chords:
        name = chord.strip()
        if name and name not in seen:
            seen.append(name)
    blocks: list[list[str]] = []
    unknown: list[str] = []
    for name in seen:
        diagram = render_diagram(name)
        if diagram is None:
            unknown.append(name)
        else:
            blocks.append(diagram.split("\n"))
    rows: list[str] = []
    for start in range(0, len(blocks), per_row):
        group = blocks[start : start + per_row]
        height = max(len(block) for block in group)
        widths = [max(len(line) for line in block) for block in group]
        for i in range(height):
            cells = [
                (block[i] if i < len(block) else "").ljust(width)
                for block, width in zip(group, widths)
            ]
            rows.append("   ".join(cells).rstrip())
        rows.append("")
    text = "\n".join(rows).strip("\n")
    if unknown:
        suffix = "Sem diagrama: " + ", ".join(unknown)
        text = f"{text}\n\n{suffix}" if text else suffix
    return text


_TOKEN_RE = re.compile(r"[A-G](?:#|b)?[A-Za-z0-9()#]*(?:/[A-G](?:#|b)?)?")


def extract_unique_chords(cifra_sections: dict | list | None) -> list[str]:
    """Acordes únicos, em ordem de aparição, do JSON de seções da Track."""
    if not cifra_sections:
        return []
    chords: list[str] = []

    def add(name: str) -> None:
        if parse_chord(name) and name not in chords:
            chords.append(name)

    if isinstance(cifra_sections, dict):
        for entry in cifra_sections.get("chords") or []:
            if isinstance(entry, dict) and entry.get("chord"):
                add(str(entry["chord"]).strip())
        sections = cifra_sections.get("sections") or []
    else:
        sections = cifra_sections
    for section in sections:
        if not isinstance(section, dict):
            continue
        for line in section.get("lines") or []:
            text = line.get("text", "") if isinstance(line, dict) else str(line)
            tokens = text.split()
            # Só linha de acordes: todos os tokens precisam ser acordes
            # ou marcações como [Intro] / Intro:
            cleaned = [t.strip("[]:") for t in tokens]
            if cleaned and all(
                parse_chord(t) or t.lower() in {"intro", "refrão", "refrao"}
                for t in cleaned
            ):
                for token in cleaned:
                    add(token)
    return chords

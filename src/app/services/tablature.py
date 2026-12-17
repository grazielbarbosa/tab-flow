"""Tablatura ASCII por corda/casa a partir de notas MIDI (issue #7).

Módulo puro, só biblioteca padrão: não depende de music21 nem do restante
do pipeline. Quem chama converte o MIDI transcrito em ``Note`` (pitch,
início e duração em beats) e recebe a tablatura pronta para o Google Doc
em fonte monoespaçada.

Decisões:
- Afinação é uma tupla de pitches MIDI da corda mais grave para a mais
  aguda; os padrões são guitarra (E2 A2 D3 G3 B3 E4) e baixo (E1 A1 D2 G2).
- A escolha de corda/casa é feita por programação dinâmica sobre os
  ataques (notas simultâneas formam um acorde e ocupam cordas distintas),
  minimizando: casas altas, abertura excessiva da mão no acorde e saltos
  de posição entre ataques consecutivos. Cordas soltas têm bônus.
- Cada ataque vira uma coluna de 2 dígitos (``--`` nas cordas não
  tocadas); colunas são agrupadas por compasso com ``|`` separando e
  os compassos quebram em sistemas (pautas) de largura limitada —
  sem isso, uma música real vira uma linha de milhares de caracteres
  que estoura o Doc/PDF (validação #6, 2026-12-17).
- Nota fora do alcance do instrumento levanta ``TablatureError`` em vez
  de gerar tab errada silenciosamente.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product

# Pitches MIDI das cordas soltas, da mais grave para a mais aguda.
GUITAR_TUNING: tuple[int, ...] = (40, 45, 50, 55, 59, 64)  # E2 A2 D3 G3 B3 E4
BASS_TUNING: tuple[int, ...] = (28, 33, 38, 43)  # E1 A1 D2 G2

_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

# Limites para manter a busca de posições rápida mesmo em acordes grandes.
_MAX_CANDIDATES_PER_GROUP = 60
_MAX_OPTIONS_PER_NOTE = 3


class TablatureError(ValueError):
    """Nota impossível de tocar na afinação/alcance pedidos."""


@dataclass(frozen=True)
class Note:
    """Nota transcrita: pitch MIDI, início e duração em beats."""

    pitch_midi: int
    start_beats: float
    duration_beats: float = 1.0


# Uma posição é a atribuição de cada nota do ataque a (índice da corda, casa).
# Índice da corda segue a afinação: 0 = corda mais grave.
_Position = tuple[tuple[int, int], ...]


def _string_labels(tuning: tuple[int, ...]) -> list[str]:
    """Rótulos das cordas da mais aguda para a mais grave (ordem da tab).

    Usa o nome da nota da corda solta; quando o nome se repete (o E da
    guitarra), a corda mais aguda vai em minúscula: e, B, G, D, A, E.
    """
    names = [_NOTE_NAMES[pitch % 12] for pitch in tuning]
    labels: list[str] = []
    for index in range(len(tuning) - 1, -1, -1):
        name = names[index]
        if name in names[:index]:
            name = name.lower()
        labels.append(name)
    return labels


def _options_for_note(
    pitch: int, tuning: tuple[int, ...], max_fret: int
) -> list[tuple[int, int]]:
    options = [
        (string, pitch - open_pitch)
        for string, open_pitch in enumerate(tuning)
        if 0 <= pitch - open_pitch <= max_fret
    ]
    if not options:
        raise TablatureError(
            f"Nota MIDI {pitch} fora do alcance da afinação {tuning} "
            f"com casa máxima {max_fret}."
        )
    # Casas mais baixas primeiro; limita a explosão combinatória em acordes.
    options.sort(key=lambda option: option[1])
    return options[:_MAX_OPTIONS_PER_NOTE] if len(options) > _MAX_OPTIONS_PER_NOTE else options


def _intrinsic_cost(position: _Position) -> float:
    frets = [fret for _, fret in position]
    fretted = [fret for fret in frets if fret > 0]
    cost = float(sum(frets))
    cost -= 2.0 * (len(frets) - len(fretted))  # bônus por corda solta
    if len(fretted) > 1:
        span = max(fretted) - min(fretted)
        cost += 4.0 * span
        if span > 4:  # abertura além do alcance confortável da mão
            cost += 10.0 * (span - 4)
    return cost


def _anchor(position: _Position, previous_anchor: float) -> float:
    """Posição da mão (casa média das notas presas); soltas não movem a mão."""
    fretted = [fret for _, fret in position if fret > 0]
    if not fretted:
        return previous_anchor
    return sum(fretted) / len(fretted)


def _candidates(
    pitches: list[int], tuning: tuple[int, ...], max_fret: int
) -> list[_Position]:
    options = [_options_for_note(pitch, tuning, max_fret) for pitch in pitches]
    valid: list[_Position] = []
    for combo in product(*options):
        strings = [string for string, _ in combo]
        if len(set(strings)) == len(strings):  # uma nota por corda
            valid.append(combo)
    if not valid:
        raise TablatureError(
            f"Acorde {pitches} não cabe em cordas distintas da afinação {tuning}."
        )
    valid.sort(key=_intrinsic_cost)
    return valid[:_MAX_CANDIDATES_PER_GROUP]


def _choose_positions(
    groups: list[list[int]], tuning: tuple[int, ...], max_fret: int
) -> list[_Position]:
    """Programação dinâmica: menor custo total incluindo saltos de posição."""
    if not groups:
        return []
    # estado: (custo acumulado, âncora da mão, caminho de índices)
    states: list[tuple[float, float, tuple[int, ...]]] = []
    candidates_per_group = [_candidates(pitches, tuning, max_fret) for pitches in groups]
    for index, position in enumerate(candidates_per_group[0]):
        states.append((_intrinsic_cost(position), _anchor(position, 0.0), (index,)))
    for candidates in candidates_per_group[1:]:
        new_states: list[tuple[float, float, tuple[int, ...]]] = []
        for index, position in enumerate(candidates):
            intrinsic = _intrinsic_cost(position)
            best: tuple[float, float, tuple[int, ...]] | None = None
            for cost, anchor, path in states:
                movement = 3.0 * abs(_anchor(position, anchor) - anchor)
                total = cost + intrinsic + movement
                if best is None or total < best[0]:
                    best = (total, _anchor(position, anchor), path + (index,))
            assert best is not None
            new_states.append(best)
        states = new_states
    _, _, path = min(states, key=lambda state: state[0])
    return [candidates_per_group[i][path[i]] for i in range(len(groups))]


def generate_tablature(
    notes: list[Note] | tuple[Note, ...],
    tuning: tuple[int, ...] = GUITAR_TUNING,
    beats_per_bar: float = 4,
    max_fret: int = 24,
    max_line_chars: int = 100,
) -> str:
    """Gera a tablatura ASCII das notas na afinação dada.

    Notas com o mesmo ``start_beats`` formam um acorde (mesma coluna);
    compassos são separados por ``|`` conforme ``beats_per_bar``.
    """
    if not tuning:
        raise TablatureError("Afinação vazia.")
    if beats_per_bar <= 0:
        raise TablatureError("beats_per_bar deve ser positivo.")
    if max_fret < 0:
        raise TablatureError("max_fret não pode ser negativo.")
    if max_line_chars < 20:
        raise TablatureError("max_line_chars deve ser pelo menos 20.")
    for note in notes:
        if note.start_beats < 0 or note.duration_beats < 0:
            raise TablatureError(f"Nota com tempo negativo: {note}.")

    labels = _string_labels(tuning)
    ordered = sorted(notes, key=lambda note: (note.start_beats, -note.pitch_midi))

    # Agrupa ataques simultâneos, deduplicando pitches repetidos no acorde.
    attacks: list[tuple[float, list[int]]] = []
    for note in ordered:
        if attacks and attacks[-1][0] == note.start_beats:
            if note.pitch_midi not in attacks[-1][1]:
                attacks[-1][1].append(note.pitch_midi)
        else:
            attacks.append((note.start_beats, [note.pitch_midi]))

    positions = _choose_positions([pitches for _, pitches in attacks], tuning, max_fret)

    # Colunas por compasso: cada coluna é {índice da corda: casa}.
    bars: dict[int, list[dict[int, int]]] = {}
    for (start, _), position in zip(attacks, positions):
        bar = int(start // beats_per_bar)
        bars.setdefault(bar, []).append(dict(position))
    if not bars:
        bars = {0: []}
    bar_indexes = range(min(bars), max(bars) + 1)

    # Segmento de cada compasso por corda (mesma largura em todas).
    segments_by_bar: list[list[str]] = []
    for bar in bar_indexes:
        columns = bars.get(bar, [])
        row_segments: list[str] = []
        for row in range(len(labels)):
            string_index = len(tuning) - 1 - row  # tab começa na corda aguda
            cells = [
                f"{column[string_index]:02d}" if string_index in column else "--"
                for column in columns
            ]
            row_segments.append("-" + "-".join(cells) + "-" if cells else "--")
        segments_by_bar.append(row_segments)

    # Agrupa compassos em sistemas sem passar da largura máxima
    # (rótulo + "|" + segmentos + separadores). Um compasso sozinho
    # mais largo que o limite fica inteiro: quebrar no meio do
    # compasso desalinharia as cordas.
    systems: list[list[int]] = []
    current: list[int] = []
    current_width = 2  # rótulo da corda + "|"
    for index, row_segments in enumerate(segments_by_bar):
        segment_width = len(row_segments[0]) + 1  # segmento + "|"
        if current and current_width + segment_width > max_line_chars:
            systems.append(current)
            current = []
            current_width = 2
        current.append(index)
        current_width += segment_width
    if current:
        systems.append(current)

    blocks: list[str] = []
    for system in systems:
        lines = []
        for row, label in enumerate(labels):
            segments = [segments_by_bar[index][row] for index in system]
            lines.append(f"{label}|" + "|".join(segments) + "|")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)

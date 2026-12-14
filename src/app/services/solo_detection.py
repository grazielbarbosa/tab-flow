"""Detecção de solo instrumental pelo stem de vocal (issue #8).

Módulo puro (só stdlib): recebe a série de energia/RMS do stem ``vocals.wav``
já calculada por quem chama (librosa/numpy ficam fora daqui) e encontra
intervalos longos sem voz — candidatos a solo instrumental.

Uso típico::

    frames = [EnergyFrame(t, rms), ...]          # ou lista de floats + hop
    solos = detect_solo_intervals(frames, total_duration=214.0)
    placements = place_solos(solos, ["Intro", "Estrofe", "Refrão"],
                             total_duration=214.0)

Intervalos encostados no início/fim da música são marcados como
``kind="intro"``/``"outro"`` (e descartados se forem curtos), para o
chamador decidir se entram no documento como ``[Solo]``.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Iterable, Sequence, Union

Number = Union[int, float]


@dataclass(frozen=True)
class EnergyFrame:
    """Energia (RMS) do stem vocal em um instante, em segundos."""

    timestamp: float
    energy: float


@dataclass(frozen=True)
class SoloInterval:
    start: float
    end: float
    kind: str = "solo"  # "solo" | "intro" | "outro"

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def midpoint(self) -> float:
        return (self.start + self.end) / 2


@dataclass(frozen=True)
class SectionTiming:
    """Tempo estimado de uma seção da cifra na gravação."""

    name: str
    start: float
    end: float


@dataclass(frozen=True)
class SoloPlacement:
    """Onde um solo entra na sequência de seções da cifra."""

    interval: SoloInterval
    insertion_index: int  # inserir antes da seção neste índice (0..len(sections))
    after_section: str | None
    before_section: str | None
    confidence: str  # "high" (com tempos) | "low" (proporcional)
    label: str = "[Solo]"


def _normalize_frames(
    samples: Iterable[EnergyFrame | tuple[Number, Number] | Number],
    hop_seconds: float | None,
) -> list[EnergyFrame]:
    frames: list[EnergyFrame] = []
    for index, sample in enumerate(samples):
        if isinstance(sample, EnergyFrame):
            frames.append(sample)
        elif isinstance(sample, (tuple, list)):
            timestamp, energy = sample
            frames.append(EnergyFrame(float(timestamp), float(energy)))
        else:
            if hop_seconds is None:
                raise ValueError(
                    "Amostras sem timestamp exigem hop_seconds (segundos por frame)."
                )
            frames.append(EnergyFrame(index * hop_seconds, float(sample)))
    frames.sort(key=lambda frame: frame.timestamp)
    return frames


def _frame_duration(frames: list[EnergyFrame], hop_seconds: float | None) -> float:
    if hop_seconds is not None:
        return hop_seconds
    diffs = [
        b.timestamp - a.timestamp
        for a, b in zip(frames, frames[1:])
        if b.timestamp > a.timestamp
    ]
    return statistics.median(diffs) if diffs else 1.0


def _reference_energy(energies: list[float], percentile: float) -> float:
    """Percentil alto da energia: referência robusta do 'nível de voz'."""
    if not energies:
        return 0.0
    ordered = sorted(energies)
    rank = min(len(ordered) - 1, max(0, round(percentile / 100 * (len(ordered) - 1))))
    return ordered[rank]


def detect_solo_intervals(
    samples: Iterable[EnergyFrame | tuple[Number, Number] | Number],
    *,
    hop_seconds: float | None = None,
    total_duration: float | None = None,
    relative_threshold: float = 0.15,
    absolute_threshold: float | None = None,
    reference_percentile: float = 90.0,
    min_duration: float = 8.0,
    merge_gap: float = 2.0,
    discard_edge_shorter_than: float | None = None,
) -> list[SoloInterval]:
    """Detecta intervalos longos sem voz no stem vocal.

    - ``relative_threshold``: fração da energia de referência (percentil
      ``reference_percentile``) abaixo da qual o frame é "sem voz".
      ``absolute_threshold``, se dado, substitui o cálculo relativo.
    - ``min_duration``: duração mínima (s) para um intervalo contar.
    - ``merge_gap``: silêncios separados por até esse tanto de voz/ruído
      breve são fundidos (ex.: respiração ou vazamento no meio do solo).
    - ``discard_edge_shorter_than``: intro/outro mais curtos que isso são
      descartados (padrão: ``min_duration``); os longos voltam marcados
      com ``kind`` próprio.
    """
    frames = _normalize_frames(samples, hop_seconds)
    if not frames:
        return []
    frame_duration = _frame_duration(frames, hop_seconds)
    end_of_audio = total_duration if total_duration is not None else frames[-1].timestamp + frame_duration

    if absolute_threshold is not None:
        threshold = absolute_threshold
    else:
        reference = _reference_energy([f.energy for f in frames], reference_percentile)
        if reference <= 0:
            return []
        threshold = reference * relative_threshold

    # Trechos contínuos abaixo do limiar.
    raw: list[list[float]] = []
    for frame in frames:
        if frame.energy <= threshold:
            start, end = frame.timestamp, frame.timestamp + frame_duration
            if raw and start - raw[-1][1] <= frame_duration * 1.5:
                raw[-1][1] = end
            else:
                raw.append([start, end])

    # Funde silêncios separados por ruído/voz breve.
    merged: list[list[float]] = []
    for start, end in raw:
        if merged and start - merged[-1][1] <= merge_gap:
            merged[-1][1] = end
        else:
            merged.append([start, end])

    edge_min = min_duration if discard_edge_shorter_than is None else discard_edge_shorter_than
    intervals: list[SoloInterval] = []
    for start, end in merged:
        end = min(end, end_of_audio)
        duration = end - start
        touches_start = start <= frame_duration
        touches_end = end >= end_of_audio - frame_duration
        if touches_start or touches_end:
            if duration < edge_min:
                continue
            kind = "intro" if touches_start else "outro"
        else:
            if duration < min_duration:
                continue
            kind = "solo"
        intervals.append(SoloInterval(start=start, end=end, kind=kind))
    return intervals


def _section_name(section: object) -> str:
    return section if isinstance(section, str) else str(getattr(section, "name", section))


def place_solos(
    intervals: Sequence[SoloInterval],
    sections: Sequence[object],
    *,
    section_times: Sequence[SectionTiming | tuple[Number, Number]] | None = None,
    total_duration: float | None = None,
) -> list[SoloPlacement]:
    """Posiciona cada solo na sequência de seções da cifra.

    Com ``section_times`` (tempos estimados por seção, na mesma ordem de
    ``sections``), o solo entra antes da primeira seção que começa depois
    do meio do intervalo — confiança ``high``. Sem tempos, a posição é
    proporcional ao ponto do solo na duração total — confiança ``low``,
    para revisão manual.
    """
    names = [_section_name(section) for section in sections]
    placements: list[SoloPlacement] = []

    timings: list[tuple[float, float]] | None = None
    if section_times is not None:
        timings = [
            (t.start, t.end) if isinstance(t, SectionTiming) else (float(t[0]), float(t[1]))
            for t in section_times
        ]
        if len(timings) != len(names):
            raise ValueError("section_times deve ter um tempo por seção.")

    for interval in intervals:
        if timings is not None:
            insertion = next(
                (i for i, (start, _end) in enumerate(timings) if start > interval.midpoint),
                len(names),
            )
            confidence = "high"
        else:
            total = total_duration or max(interval.end, 1.0)
            ratio = min(1.0, max(0.0, interval.midpoint / total)) if total > 0 else 0.0
            insertion = min(len(names), max(0, round(ratio * len(names))))
            confidence = "low"
        placements.append(
            SoloPlacement(
                interval=interval,
                insertion_index=insertion,
                after_section=names[insertion - 1] if insertion > 0 else None,
                before_section=names[insertion] if insertion < len(names) else None,
                confidence=confidence,
            )
        )
    return placements

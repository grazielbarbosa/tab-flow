"""Avaliação de qualidade da transcrição de áudio (issue #24).

Módulo puro (só biblioteca padrão): recebe as notas detectadas pelo
transcritor (Basic Pitch) já convertidas para ``DetectedNote`` — pitch
MIDI, início/fim em segundos e confiança opcional — e devolve métricas,
um score 0–100 com faixa (``boa``/``revisar``/``ruim``) e avisos em
pt-BR acionáveis. Não depende de music21, numpy nem do restante do
pipeline; quem chama converte o MIDI/stem para ``DetectedNote`` (há
adaptadores para dicts e para notas em beats, como as da tablatura).

O que é medido:
- densidade (notas/min) e polifonia (notas simultâneas média/máxima);
- faixa de pitch e notas fora do alcance do instrumento;
- notas muito curtas / muito longas (artefatos típicos do Basic Pitch);
- saltos melódicos implausíveis na linha principal (nota mais aguda de
  cada ataque);
- cobertura temporal (fração do áudio com alguma nota) e maior silêncio;
- duplicatas: mesmo pitch sobreposto a si mesmo;
- confiança média/mediana quando o transcritor a fornece;
- opcionalmente, encaixe harmônico: fração das notas (ponderada pela
  duração) fora dos acordes da cifra no tempo correspondente.

Todos os limiares vivem em ``QualityThresholds`` para serem calibrados
na validação com música real (issue #6) sem mexer no cálculo. Ver
``docs/qualidade-transcricao.md``.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from statistics import median
from typing import Iterable, Mapping, Optional, Sequence

# Alcance padrão: guitarra em afinação padrão, E2 (corda solta) até
# E6 (casa 24 da corda aguda). Para baixo, passar (28, 67) etc.
GUITAR_RANGE: tuple[int, int] = (40, 88)
BASS_RANGE: tuple[int, int] = (28, 67)

_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def pitch_name(pitch_midi: int) -> str:
    """Nome legível do pitch MIDI, ex.: 64 -> 'E4'."""
    return f"{_NOTE_NAMES[pitch_midi % 12]}{pitch_midi // 12 - 1}"


@dataclass(frozen=True)
class DetectedNote:
    """Nota detectada: pitch MIDI, início/fim em segundos.

    ``confidence`` é a confiança do transcritor em 0–1, quando houver
    (o Basic Pitch expõe amplitude/confiança por nota; o MIDI puro não).
    """

    pitch_midi: int
    start_s: float
    end_s: float
    confidence: Optional[float] = None

    @property
    def duration_s(self) -> float:
        return max(0.0, self.end_s - self.start_s)

    @classmethod
    def from_dict(cls, data: Mapping) -> "DetectedNote":
        """Aceita dicts nas grafias comuns do pipeline/Basic Pitch.

        Chaves: ``pitch_midi``|``pitch``|``midi``, ``start_s``|``start``|
        ``start_time_s``, ``end_s``|``end``|``end_time_s`` ou
        ``duration_s``|``duration``, ``confidence``|``amplitude``.
        """
        def pick(*keys):
            for key in keys:
                if data.get(key) is not None:
                    return data[key]
            return None

        start = float(pick("start_s", "start", "start_time_s") or 0.0)
        end = pick("end_s", "end", "end_time_s")
        if end is None:
            end = start + float(pick("duration_s", "duration") or 0.0)
        confidence = pick("confidence", "amplitude")
        return cls(
            pitch_midi=int(pick("pitch_midi", "pitch", "midi")),
            start_s=start,
            end_s=float(end),
            confidence=None if confidence is None else float(confidence),
        )


def notes_from_beats(notes: Iterable, bpm: float) -> list[DetectedNote]:
    """Converte notas em beats (``pitch_midi``, ``start_beats``,
    ``duration_beats`` — formato da tablatura, issue #7) para segundos."""
    if bpm <= 0:
        raise ValueError("bpm deve ser positivo")
    seconds_per_beat = 60.0 / bpm
    converted = []
    for note in notes:
        start = note.start_beats * seconds_per_beat
        converted.append(
            DetectedNote(
                pitch_midi=note.pitch_midi,
                start_s=start,
                end_s=start + note.duration_beats * seconds_per_beat,
                confidence=getattr(note, "confidence", None),
            )
        )
    return converted


@dataclass(frozen=True)
class QualityThresholds:
    """Limiares iniciais — calibrar na validação da issue #6."""

    instrument_range: tuple[int, int] = GUITAR_RANGE
    very_short_s: float = 0.05      # < 50 ms: quase sempre artefato
    short_s: float = 0.10
    very_long_s: float = 4.0        # nota sustentada além disso é suspeita
    leap_semitones: int = 12        # salto > oitava na linha principal
    severe_leap_semitones: int = 19
    # Densidade plausível para guitarra/baixo de louvor (notas por minuto).
    min_notes_per_minute: float = 10.0
    max_notes_per_minute: float = 600.0
    max_polyphony: int = 6          # mais que as cordas = detecção espúria
    low_confidence: float = 0.5
    # Faixas do score.
    good_score: float = 75.0
    review_score: float = 50.0


@dataclass
class QualityReport:
    score: float                     # 0–100
    band: str                        # "boa" | "revisar" | "ruim"
    metrics: dict = field(default_factory=dict)
    subscores: dict = field(default_factory=dict)  # componente -> 0–100
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> str:
        """Resumo curto em pt-BR, pronto para log/Doc/tela."""
        m = self.metrics
        lines = [
            f"Qualidade da transcrição: {self.score:.0f}/100 ({self.band})",
            f"Notas: {m.get('note_count', 0)}"
            f" · {m.get('notes_per_minute', 0):.0f} notas/min"
            f" · cobertura {m.get('coverage_ratio', 0) * 100:.0f}%"
            f" · faixa {m.get('pitch_min_name', '—')}–{m.get('pitch_max_name', '—')}",
        ]
        lines.extend(f"- {warning}" for warning in self.warnings)
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Acordes da cifra -> classes de altura (para o encaixe harmônico)
# ---------------------------------------------------------------------------

_NOTE_TO_PC = {
    "C": 0, "B#": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3,
    "E": 4, "Fb": 4, "F": 5, "E#": 5, "F#": 6, "Gb": 6, "G": 7,
    "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11,
}

# Intervalos (semitons a partir da fundamental) por qualidade.
_QUALITY_INTERVALS = {
    "": (0, 4, 7), "m": (0, 3, 7), "5": (0, 7),
    "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11), "m7": (0, 3, 7, 10),
    "mmaj7": (0, 3, 7, 11), "6": (0, 4, 7, 9), "m6": (0, 3, 7, 9),
    "9": (0, 4, 7, 10, 2), "maj9": (0, 4, 7, 11, 2), "m9": (0, 3, 7, 10, 2),
    "add9": (0, 4, 7, 2), "madd9": (0, 3, 7, 2),
    "11": (0, 4, 7, 10, 2, 5), "13": (0, 4, 7, 10, 2, 9),
    "sus4": (0, 5, 7), "sus2": (0, 2, 7), "7sus4": (0, 5, 7, 10),
    "dim": (0, 3, 6), "dim7": (0, 3, 6, 9), "m7b5": (0, 3, 6, 10),
    "aug": (0, 4, 8), "7b9": (0, 4, 7, 10, 1), "7#5": (0, 4, 8, 10),
}

_QUALITY_ALIASES = {
    "7M": "maj7", "M7": "maj7", "maj9": "maj9", "9M": "maj9",
    "sus": "sus4", "m7(b5)": "m7b5", "ø7": "m7b5", "°": "dim", "°7": "dim7",
}

_CHORD_RE = re.compile(
    r"^([A-G](?:#|b)?)"
    r"(mmaj7|m7\(b5\)|m7b5|maj7|maj9|7M|M7|9M|madd9|add9|7sus4|sus4|sus2|sus"
    r"|dim7|dim|aug|m7|m9|m6|m|7b9|7#5|11|13|9|7|6|5|)"
    r"(?:\([^)]*\))?"
    r"(?:/([A-G](?:#|b)?))?$"
)


def chord_pitch_classes(chord: str) -> Optional[frozenset[int]]:
    """Classes de altura (0–11) de um acorde da cifra, ou ``None`` se
    o nome não for reconhecido. Inclui o baixo invertido (``G/B``)."""
    match = _CHORD_RE.match(chord.strip())
    if not match:
        return None
    root, quality, bass = match.groups()
    quality = _QUALITY_ALIASES.get(quality, quality)
    intervals = _QUALITY_INTERVALS.get(quality)
    if intervals is None or root not in _NOTE_TO_PC:
        return None
    pcs = {( _NOTE_TO_PC[root] + interval) % 12 for interval in intervals}
    if bass in _NOTE_TO_PC:
        pcs.add(_NOTE_TO_PC[bass])
    return frozenset(pcs)


@dataclass(frozen=True)
class ChordSpan:
    """Acorde vigente num intervalo do áudio (segundos)."""

    start_s: float
    end_s: float
    chord: str


# ---------------------------------------------------------------------------
# Métricas
# ---------------------------------------------------------------------------

def _ratio(part: float, whole: float) -> float:
    return part / whole if whole > 0 else 0.0


def _coverage(notes: Sequence[DetectedNote], total_s: float) -> tuple[float, float]:
    """(fração coberta, maior silêncio em s) pela união dos intervalos."""
    if not notes or total_s <= 0:
        return 0.0, total_s
    intervals = sorted((n.start_s, n.end_s) for n in notes if n.end_s > n.start_s)
    if not intervals:
        return 0.0, total_s
    covered = 0.0
    longest_gap = max(0.0, intervals[0][0])  # silêncio inicial
    cur_start, cur_end = intervals[0]
    for start, end in intervals[1:]:
        if start > cur_end:
            covered += cur_end - cur_start
            longest_gap = max(longest_gap, start - cur_end)
            cur_start, cur_end = start, end
        else:
            cur_end = max(cur_end, end)
    covered += cur_end - cur_start
    longest_gap = max(longest_gap, total_s - cur_end)
    return min(1.0, covered / total_s), longest_gap


def _polyphony(notes: Sequence[DetectedNote]) -> tuple[float, int]:
    """(média ponderada no tempo, máximo) de notas simultâneas."""
    events: list[tuple[float, int]] = []
    for note in notes:
        if note.end_s > note.start_s:
            events.append((note.start_s, 1))
            events.append((note.end_s, -1))
    if not events:
        return 0.0, 0
    # Fins antes de inícios no mesmo instante: nota que termina não
    # conta como simultânea à que começa.
    events.sort(key=lambda e: (e[0], e[1]))
    current = peak = 0
    weighted = active_time = 0.0
    previous_t = events[0][0]
    for t, delta in events:
        if current > 0 and t > previous_t:
            weighted += current * (t - previous_t)
            active_time += t - previous_t
        current += delta
        peak = max(peak, current)
        previous_t = t
    average = weighted / active_time if active_time > 0 else 0.0
    return average, peak


def _lead_line_leaps(
    notes: Sequence[DetectedNote], thresholds: QualityThresholds
) -> tuple[int, int, int]:
    """(saltos, saltos graves, total de transições) na linha principal.

    Linha principal = nota mais aguda de cada ataque (inícios a menos
    de 30 ms contam como o mesmo ataque/acorde).
    """
    attacks: list[tuple[float, int]] = []
    for note in sorted(notes, key=lambda n: n.start_s):
        if attacks and note.start_s - attacks[-1][0] < 0.03:
            if note.pitch_midi > attacks[-1][1]:
                attacks[-1] = (attacks[-1][0], note.pitch_midi)
        else:
            attacks.append((note.start_s, note.pitch_midi))
    leaps = severe = 0
    for (_, prev), (_, cur) in zip(attacks, attacks[1:]):
        jump = abs(cur - prev)
        if jump > thresholds.severe_leap_semitones:
            severe += 1
            leaps += 1
        elif jump > thresholds.leap_semitones:
            leaps += 1
    return leaps, severe, max(0, len(attacks) - 1)


def _duplicate_ratio(notes: Sequence[DetectedNote]) -> float:
    """Fração de notas que se sobrepõem a outra de mesmo pitch."""
    by_pitch: dict[int, list[DetectedNote]] = {}
    for note in notes:
        by_pitch.setdefault(note.pitch_midi, []).append(note)
    duplicated = 0
    for same_pitch in by_pitch.values():
        ordered = sorted(same_pitch, key=lambda n: n.start_s)
        furthest_end = -1.0
        for note in ordered:
            if note.start_s < furthest_end:
                duplicated += 1
            furthest_end = max(furthest_end, note.end_s)
    return _ratio(duplicated, len(notes))


def _harmonic_fit(
    notes: Sequence[DetectedNote], chords: Sequence[ChordSpan]
) -> Optional[dict]:
    """Fração (contagem e duração) de notas fora do acorde vigente.

    Nota é avaliada pelo acorde vigente no seu início; notas fora de
    qualquer intervalo de acorde, ou sob acorde não reconhecido, são
    ignoradas (não punem nem premiam). ``None`` se nada pôde ser
    avaliado.
    """
    spans = [
        (span.start_s, span.end_s, chord_pitch_classes(span.chord))
        for span in sorted(chords, key=lambda s: s.start_s)
    ]
    evaluated = outside = 0
    evaluated_s = outside_s = 0.0
    for note in notes:
        pcs = next(
            (pcs for start, end, pcs in spans if start <= note.start_s < end),
            None,
        )
        if pcs is None:
            continue
        evaluated += 1
        evaluated_s += note.duration_s
        if note.pitch_midi % 12 not in pcs:
            outside += 1
            outside_s += note.duration_s
    if evaluated == 0:
        return None
    return {
        "evaluated_notes": evaluated,
        "outside_chord_ratio": _ratio(outside, evaluated),
        "outside_chord_duration_ratio": _ratio(outside_s, evaluated_s),
    }


def _penalty(ratio: float, tolerance: float) -> float:
    """Subscore 0–100: 100 até ``tolerance``, caindo linearmente até 0
    quando a fração ruim chega a ``tolerance`` + 0,5 (50 p.p. acima)."""
    if ratio <= tolerance:
        return 100.0
    return max(0.0, 100.0 * (1.0 - (ratio - tolerance) / 0.5))


# Pesos dos componentes do score; renormalizados quando um componente
# não se aplica (ex.: sem confiança ou sem acordes da cifra).
_WEIGHTS = {
    "plausibilidade": 0.40,
    "cobertura": 0.15,
    "densidade": 0.15,
    "confianca": 0.15,
    "harmonia": 0.15,
}


def evaluate_transcription(
    notes: Iterable[DetectedNote | Mapping],
    *,
    audio_duration_s: Optional[float] = None,
    chords: Optional[Sequence[ChordSpan]] = None,
    thresholds: QualityThresholds = QualityThresholds(),
) -> QualityReport:
    """Avalia as notas detectadas e devolve score, métricas e avisos.

    ``audio_duration_s`` é a duração do áudio/stem; sem ela, usa o fim
    da última nota (cobertura/densidade ficam relativas ao trecho com
    notas). ``chords`` é a linha do tempo de acordes da cifra, quando
    conhecida (ex.: alinhamento manual na validação da #6).
    """
    parsed = [
        note if isinstance(note, DetectedNote) else DetectedNote.from_dict(note)
        for note in notes
    ]
    parsed = [n for n in parsed if n.end_s >= n.start_s]
    count = len(parsed)

    if count == 0:
        return QualityReport(
            score=0.0,
            band="ruim",
            metrics={"note_count": 0},
            warnings=[
                "Nenhuma nota detectada: confira se o stem tem áudio, "
                "se o Basic Pitch rodou no stem certo e o volume do trecho."
            ],
        )

    span_s = max(n.end_s for n in parsed) - min(0.0, min(n.start_s for n in parsed))
    total_s = audio_duration_s if audio_duration_s and audio_duration_s > 0 else span_s
    pitches = [n.pitch_midi for n in parsed]
    low, high = thresholds.instrument_range
    durations = [n.duration_s for n in parsed]

    very_short = sum(1 for d in durations if d < thresholds.very_short_s)
    short = sum(1 for d in durations if d < thresholds.short_s)
    very_long = sum(1 for d in durations if d > thresholds.very_long_s)
    out_of_range = sum(1 for p in pitches if p < low or p > high)
    leaps, severe_leaps, transitions = _lead_line_leaps(parsed, thresholds)
    coverage, longest_gap = _coverage(parsed, total_s)
    avg_polyphony, max_polyphony = _polyphony(parsed)
    duplicate_ratio = _duplicate_ratio(parsed)
    notes_per_minute = count / (total_s / 60.0) if total_s > 0 else 0.0

    confidences = [n.confidence for n in parsed if n.confidence is not None]
    confidence_metrics = {}
    if confidences:
        confidence_metrics = {
            "confidence_coverage": _ratio(len(confidences), count),
            "confidence_mean": sum(confidences) / len(confidences),
            "confidence_median": median(confidences),
            "low_confidence_ratio": _ratio(
                sum(1 for c in confidences if c < thresholds.low_confidence),
                len(confidences),
            ),
        }

    harmonic = _harmonic_fit(parsed, chords) if chords else None

    metrics = {
        "note_count": count,
        "audio_duration_s": round(total_s, 3),
        "notes_per_minute": round(notes_per_minute, 1),
        "pitch_min": min(pitches),
        "pitch_max": max(pitches),
        "pitch_min_name": pitch_name(min(pitches)),
        "pitch_max_name": pitch_name(max(pitches)),
        "pitch_span_semitones": max(pitches) - min(pitches),
        "out_of_range_ratio": _ratio(out_of_range, count),
        "very_short_ratio": _ratio(very_short, count),
        "short_ratio": _ratio(short, count),
        "very_long_ratio": _ratio(very_long, count),
        "duration_median_s": round(median(durations), 3),
        "leap_ratio": _ratio(leaps, transitions),
        "severe_leap_count": severe_leaps,
        "coverage_ratio": coverage,
        "longest_silence_s": round(longest_gap, 3),
        "avg_polyphony": round(avg_polyphony, 2),
        "max_polyphony": max_polyphony,
        "duplicate_ratio": duplicate_ratio,
        **confidence_metrics,
        **({"harmonic": harmonic} if harmonic else {}),
    }

    # --- Subscores -----------------------------------------------------
    plausibility = min(
        _penalty(metrics["very_short_ratio"], tolerance=0.05),
        _penalty(metrics["very_long_ratio"], tolerance=0.02),
        _penalty(metrics["out_of_range_ratio"], tolerance=0.0),
        _penalty(metrics["leap_ratio"], tolerance=0.05),
        _penalty(duplicate_ratio, tolerance=0.02),
        # Polifonia acima do nº de cordas: penalidade proporcional ao excesso.
        _penalty(
            min(1.0, max(0, max_polyphony - thresholds.max_polyphony)
                / thresholds.max_polyphony),
            tolerance=0.0,
        ),
    )
    # Cobertura ideal não é 100% (pausas existem): plena entre 40–95%.
    if coverage < 0.40:
        coverage_score = 100.0 * coverage / 0.40
    elif coverage > 0.98:
        coverage_score = 80.0  # sem respiro nenhum: provável ruído contínuo
    else:
        coverage_score = 100.0
    if notes_per_minute < thresholds.min_notes_per_minute:
        density_score = 100.0 * notes_per_minute / thresholds.min_notes_per_minute
    elif notes_per_minute > thresholds.max_notes_per_minute:
        density_score = max(
            0.0,
            100.0
            * (1.0 - (notes_per_minute - thresholds.max_notes_per_minute)
               / thresholds.max_notes_per_minute),
        )
    else:
        density_score = 100.0

    subscores = {
        "plausibilidade": round(plausibility, 1),
        "cobertura": round(coverage_score, 1),
        "densidade": round(density_score, 1),
    }
    if confidences:
        subscores["confianca"] = round(
            min(
                100.0 * confidence_metrics["confidence_mean"],
                _penalty(confidence_metrics["low_confidence_ratio"], tolerance=0.10),
            ),
            1,
        )
    if harmonic:
        # Notas de passagem existem: tolera até 25% fora do acorde.
        subscores["harmonia"] = round(
            _penalty(harmonic["outside_chord_duration_ratio"], tolerance=0.25), 1
        )

    total_weight = sum(_WEIGHTS[name] for name in subscores)
    score = sum(_WEIGHTS[name] * value for name, value in subscores.items()) / total_weight
    score = round(max(0.0, min(100.0, score)), 1)
    if score >= thresholds.good_score:
        band = "boa"
    elif score >= thresholds.review_score:
        band = "revisar"
    else:
        band = "ruim"

    # --- Avisos acionáveis ----------------------------------------------
    warnings: list[str] = []
    if metrics["very_short_ratio"] > 0.10:
        warnings.append(
            f"{metrics['very_short_ratio'] * 100:.0f}% das notas têm menos de "
            f"{thresholds.very_short_s * 1000:.0f} ms — provável artefato do "
            "transcritor; considere filtrar notas curtas ou subir o limiar "
            "de detecção do Basic Pitch."
        )
    if metrics["very_long_ratio"] > 0.05:
        warnings.append(
            f"{metrics['very_long_ratio'] * 100:.0f}% das notas passam de "
            f"{thresholds.very_long_s:.0f} s — possível vazamento de outro "
            "instrumento/voz no stem ou reverb sustentando a detecção."
        )
    if out_of_range:
        warnings.append(
            f"{out_of_range} nota(s) fora do alcance do instrumento "
            f"({pitch_name(low)}–{pitch_name(high)}): {metrics['pitch_min_name']}–"
            f"{metrics['pitch_max_name']} detectado — confira oitava do stem "
            "e se o stem é mesmo o instrumento esperado."
        )
    if metrics["leap_ratio"] > 0.10:
        warnings.append(
            f"{metrics['leap_ratio'] * 100:.0f}% das transições da linha "
            f"principal saltam mais de {thresholds.leap_semitones} semitons"
            + (f" ({severe_leaps} saltos graves)" if severe_leaps else "")
            + " — linha melódica implausível; revise oitavas e notas espúrias."
        )
    if duplicate_ratio > 0.05:
        warnings.append(
            f"{duplicate_ratio * 100:.0f}% das notas se sobrepõem a outra de "
            "mesmo pitch — duplicação típica de harmônico detectado como nota."
        )
    if max_polyphony > thresholds.max_polyphony:
        warnings.append(
            f"Até {max_polyphony} notas simultâneas (máximo esperado "
            f"{thresholds.max_polyphony}) — provável detecção de harmônicos "
            "ou de outro instrumento no stem."
        )
    if coverage < 0.25:
        warnings.append(
            f"Cobertura de apenas {coverage * 100:.0f}% do áudio e maior "
            f"silêncio de {longest_gap:.1f} s — trechos inteiros sem nota; "
            "confira volume do stem e se o instrumento toca o tempo todo."
        )
    if notes_per_minute > thresholds.max_notes_per_minute:
        warnings.append(
            f"Densidade de {notes_per_minute:.0f} notas/min, acima do "
            f"plausível ({thresholds.max_notes_per_minute:.0f}) — excesso de "
            "notas espúrias; suba o limiar de detecção."
        )
    elif notes_per_minute < thresholds.min_notes_per_minute:
        warnings.append(
            f"Densidade de só {notes_per_minute:.0f} notas/min — transcrição "
            "esparsa demais; confira o stem e o trecho analisado."
        )
    if confidences and confidence_metrics["confidence_mean"] < 0.6:
        warnings.append(
            f"Confiança média de {confidence_metrics['confidence_mean']:.2f} — "
            "detecção fraca; compare com outro stem ou trecho mais limpo."
        )
    if harmonic and harmonic["outside_chord_duration_ratio"] > 0.40:
        warnings.append(
            f"{harmonic['outside_chord_duration_ratio'] * 100:.0f}% do tempo "
            "com notas fora dos acordes da cifra — ou a transcrição está "
            "ruim, ou o tom/alinhamento da cifra não bate com o áudio."
        )
    if band == "boa" and not warnings:
        warnings.append("Sem sinais de problema nas métricas automáticas.")

    return QualityReport(
        score=score, band=band, metrics=metrics,
        subscores=subscores, warnings=warnings,
    )

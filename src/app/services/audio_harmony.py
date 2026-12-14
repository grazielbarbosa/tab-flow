"""Tonalidade, acordes e compasso a partir do áudio (issue #19).

Módulo puro (stdlib, só listas — sem numpy): a extração de croma/tempos
(librosa etc.) fica no pipeline de áudio; aqui entra só o resultado já
calculado, o que mantém os testes sintéticos e leves:

- ``detect_key(chroma_profile)``: perfil de croma 12D (C, C#, D, ..., B)
  -> tom maior/menor mais provável pelo método de Krumhansl-Schmuckler
  (correlação de Pearson com os perfis de Krumhansl-Kessler), com
  confiança heurística e a segunda melhor hipótese (alternativa).
- ``estimate_chords(chroma_frames, frame_duration)``: template matching
  maior/menor/7/m7/7M por janela de frames, com suavização temporal;
  devolve ``[(início, fim, acorde)]`` em segundos. Os tempos são só
  internos (conferir/completar a cifra) — nunca vão para o Doc, que não
  leva timestamps. ``"N"`` marca silêncio/sem acorde reconhecível.
- ``compare_with_cifra(...)``: relatório legível (pt-BR) das
  divergências entre o que o áudio sugere e o que a cifra diz, incluindo
  dica de transposição/capotraste quando os acordes batem deslocados.
- ``suggest_time_signature(...)``: palpite heurístico 4/4 vs 3/4 vs 6/8
  a partir de acentos por pulso (ou, bem mais fraco, dos intervalos
  entre tempos). A confiança é propositalmente baixa (teto de 0,6):
  compasso não se decide só por isso.

Limites honestos: croma de mixagem completa confunde relativo
maior/menor, acordes com extensões (9, sus, add9) caem na tríade/7 mais
próxima e baixo invertido não é detectado. A validação com música real
depende da issue #6; até lá, tratar tudo como sugestão para conferir a
cifra, nunca como verdade que sobrescreve a cifra.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Sequence

# Classes de altura: 0=C, 1=C#/Db, ..., 11=B. A grafia exibida prefere
# as tonalidades usuais de louvor (Eb, Bb, Ab maiores; C#m, G#m menores);
# a comparação interna é sempre pela classe de altura, então enarmônicos
# (C# vs Db) nunca contam como divergência.
_MAJOR_NAMES = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MINOR_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "Bb", "B")
_CHORD_MAJOR_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")

NOTE_TO_PC = {
    "C": 0, "B#": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3,
    "E": 4, "Fb": 4, "F": 5, "E#": 5, "F#": 6, "Gb": 6, "G": 7,
    "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11,
}

# Perfis de Krumhansl-Kessler (graus a partir da tônica).
_KS_MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_KS_MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)

NO_CHORD = "N"


def _validate_chroma(values: Sequence[float], *, what: str) -> list[float]:
    chroma = [float(v) for v in values]
    if len(chroma) != 12:
        raise ValueError(f"{what} deve ter 12 valores (C..B), recebeu {len(chroma)}")
    if any(not math.isfinite(v) for v in chroma):
        raise ValueError(f"{what} contém valor não finito")
    if any(v < -1e-9 for v in chroma):
        raise ValueError(f"{what} contém valor negativo")
    return [max(0.0, v) for v in chroma]


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return num / den if den > 0 else 0.0


def _key_name(tonic_pc: int, mode: str) -> str:
    if mode == "minor":
        return _MINOR_NAMES[tonic_pc] + "m"
    return _MAJOR_NAMES[tonic_pc]


# ---------------------------------------------------------------------------
# Tonalidade
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KeyCandidate:
    key: str  # "C", "Eb", "Am", "F#m"...
    tonic_pc: int  # 0=C .. 11=B
    mode: str  # "major" | "minor"
    correlation: float  # Pearson com o perfil KS, -1..1


@dataclass(frozen=True)
class KeyEstimate:
    key: str
    tonic_pc: int
    mode: str
    confidence: float  # heurística 0..1; perfil sem informação -> ~0
    correlation: float
    alternative: KeyCandidate | None = None

    @property
    def label(self) -> str:
        return f"{self.key} ({'menor' if self.mode == 'minor' else 'maior'})"


def detect_key(chroma_profile: Sequence[float]) -> KeyEstimate:
    """Tom mais provável de um perfil de croma 12D (C, C#, ..., B).

    Aceita lista/tupla (um array numpy também funciona via iteração,
    mas ``.tolist()`` no pipeline é o caminho esperado). Perfil todo
    zerado levanta ``ValueError``; perfil uniforme (sem informação)
    devolve confiança ~0 — quem chama deve olhar a confiança antes de
    usar o tom, que nesse caso é arbitrário.
    """
    chroma = _validate_chroma(chroma_profile, what="chroma_profile")
    if sum(chroma) <= 0:
        raise ValueError("chroma_profile todo zerado: sem energia para estimar o tom")

    candidates: list[KeyCandidate] = []
    for mode, profile in (("major", _KS_MAJOR), ("minor", _KS_MINOR)):
        for tonic in range(12):
            rotated = [profile[(pc - tonic) % 12] for pc in range(12)]
            candidates.append(
                KeyCandidate(
                    key=_key_name(tonic, mode),
                    tonic_pc=tonic,
                    mode=mode,
                    correlation=_pearson(chroma, rotated),
                )
            )
    candidates.sort(key=lambda c: c.correlation, reverse=True)
    best, second = candidates[0], candidates[1]

    # Confiança heurística: correlação alta E margem sobre a segunda
    # hipótese (relativo maior/menor costuma ficar colado e deve baixar
    # a confiança, não ser escondido).
    margin = best.correlation - second.correlation
    # Teto prático ~0,9: croma sintético limpo não é certeza de tom.
    confidence = 0.6 * max(0.0, best.correlation) + 0.3 * min(1.0, margin / 0.25)
    if best.correlation <= 0:
        confidence = 0.0
    return KeyEstimate(
        key=best.key,
        tonic_pc=best.tonic_pc,
        mode=best.mode,
        confidence=round(min(1.0, confidence), 3),
        correlation=round(best.correlation, 3),
        alternative=second,
    )


def aggregate_chroma(chroma_frames: Iterable[Sequence[float]]) -> list[float]:
    """Perfil médio de croma dos frames (entrada típica de ``detect_key``)."""
    total = [0.0] * 12
    count = 0
    for frame in chroma_frames:
        chroma = _validate_chroma(frame, what="frame de croma")
        for pc in range(12):
            total[pc] += chroma[pc]
        count += 1
    if count == 0:
        raise ValueError("chroma_frames vazio")
    return [v / count for v in total]


# ---------------------------------------------------------------------------
# Acordes por janela
# ---------------------------------------------------------------------------

# Qualidade -> (intervalos a partir da fundamental, pesos no template).
_TEMPLATES: dict[str, tuple[tuple[int, ...], tuple[float, ...]]] = {
    "": ((0, 4, 7), (1.0, 0.85, 0.9)),
    "m": ((0, 3, 7), (1.0, 0.85, 0.9)),
    "7": ((0, 4, 7, 10), (1.0, 0.85, 0.8, 0.65)),
    "m7": ((0, 3, 7, 10), (1.0, 0.85, 0.8, 0.65)),
    "7M": ((0, 4, 7, 11), (1.0, 0.85, 0.8, 0.65)),
}


def _chord_name(root_pc: int, quality: str) -> str:
    names = _MINOR_NAMES if quality in ("m", "m7") else _CHORD_MAJOR_NAMES
    return names[root_pc] + quality


def _template_vector(root_pc: int, quality: str) -> list[float]:
    intervals, weights = _TEMPLATES[quality]
    vector = [0.0] * 12
    for interval, weight in zip(intervals, weights):
        vector[(root_pc + interval) % 12] = weight
    return vector


_TEMPLATE_VECTORS: list[tuple[str, list[float], float]] = [
    (
        _chord_name(root, quality),
        vector := _template_vector(root, quality),
        math.sqrt(sum(v * v for v in vector)),
    )
    for root in range(12)
    for quality in _TEMPLATES
]


@dataclass(frozen=True)
class ChordSegment:
    start: float  # segundos (interno; não vai para o Doc)
    end: float
    chord: str  # "C", "Am", "G7"... ou "N" (silêncio/desconhecido)
    confidence: float  # cosseno médio dos frames do trecho, 0..1


def estimate_chords_detailed(
    chroma_frames: Sequence[Sequence[float]],
    frame_duration: float,
    *,
    window_seconds: float = 0.5,
    smoothing_window: int = 3,
    min_segment_duration: float = 0.4,
    silence_ratio: float = 0.05,
    min_cosine: float = 0.45,
) -> list[ChordSegment]:
    """Acordes por janela com confiança; ver ``estimate_chords``."""
    if frame_duration <= 0:
        raise ValueError("frame_duration deve ser positivo")
    frames = [_validate_chroma(f, what="frame de croma") for f in chroma_frames]
    if not frames:
        return []

    energies = [sum(f) for f in frames]
    max_energy = max(energies)
    silence_floor = max_energy * silence_ratio

    # Janela: média móvel centrada do croma (~window_seconds), para um
    # frame ruidoso não virar acorde sozinho.
    window = max(1, round(window_seconds / frame_duration))
    if window % 2 == 0:
        window += 1
    half = window // 2
    smoothed: list[list[float]] = []
    for i in range(len(frames)):
        lo, hi = max(0, i - half), min(len(frames), i + half + 1)
        smoothed.append(
            [sum(frames[j][pc] for j in range(lo, hi)) / (hi - lo) for pc in range(12)]
        )

    labels: list[str] = []
    scores: list[float] = []
    for i, chroma in enumerate(smoothed):
        if energies[i] <= silence_floor or max_energy <= 0:
            labels.append(NO_CHORD)
            scores.append(0.0)
            continue
        norm = math.sqrt(sum(v * v for v in chroma))
        best_chord, best_cosine = NO_CHORD, 0.0
        for name, template, template_norm in _TEMPLATE_VECTORS:
            cosine = (
                sum(c * t for c, t in zip(chroma, template)) / (norm * template_norm)
                if norm > 0
                else 0.0
            )
            if cosine > best_cosine:
                best_chord, best_cosine = name, cosine
        if best_cosine < min_cosine:
            best_chord = NO_CHORD
        labels.append(best_chord)
        scores.append(best_cosine if best_chord != NO_CHORD else 0.0)

    # Suavização temporal: voto majoritário numa janela curta de frames
    # (empate mantém o rótulo central).
    if smoothing_window > 1:
        if smoothing_window % 2 == 0:
            smoothing_window += 1
        half_s = smoothing_window // 2
        voted: list[str] = []
        for i in range(len(labels)):
            lo, hi = max(0, i - half_s), min(len(labels), i + half_s + 1)
            counts = Counter(labels[lo:hi])
            top = max(counts.values())
            winners = [c for c, n in counts.items() if n == top]
            voted.append(labels[i] if labels[i] in winners else winners[0])
        labels = voted

    # Trechos consecutivos; trecho curto demais é absorvido pelo vizinho
    # (transição/ruído), repetindo até estabilizar ou sobrar um só.
    runs: list[list] = []  # [início_frame, fim_frame_exclusivo, acorde]
    for i, label in enumerate(labels):
        if runs and runs[-1][2] == label:
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1, label])
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for idx, (start, end, _label) in enumerate(runs):
            if (end - start) * frame_duration < min_segment_duration:
                if idx == 0:
                    runs[1][0] = start
                else:
                    runs[idx - 1][1] = end
                del runs[idx]
                changed = True
                break
        # Absorver pode juntar dois trechos do mesmo acorde.
        merged: list[list] = []
        for run in runs:
            if merged and merged[-1][2] == run[2] and merged[-1][1] == run[0]:
                merged[-1][1] = run[1]
            else:
                merged.append(run)
        if len(merged) != len(runs):
            changed = True
        runs = merged

    return [
        ChordSegment(
            start=round(start * frame_duration, 6),
            end=round(end * frame_duration, 6),
            chord=label,
            confidence=round(
                sum(scores[start:end]) / (end - start) if label != NO_CHORD else 0.0, 3
            ),
        )
        for start, end, label in runs
    ]


def estimate_chords(
    chroma_frames: Sequence[Sequence[float]],
    frame_duration: float,
    **kwargs,
) -> list[tuple[float, float, str]]:
    """``[(início, fim, acorde)]`` em segundos, sem buracos nem sobreposição.

    Serve para conferir/completar a cifra; os tempos são internos e não
    devem aparecer no documento gerado.
    """
    return [
        (segment.start, segment.end, segment.chord)
        for segment in estimate_chords_detailed(chroma_frames, frame_duration, **kwargs)
    ]


# ---------------------------------------------------------------------------
# Comparação com a cifra
# ---------------------------------------------------------------------------

_CHORD_RE = re.compile(
    r"^([A-G](?:#|b)?)"
    r"(m7\(b5\)|m7b5|7M|maj7|M7|m7|7|9|11|13|6/9|6|sus4|sus2|sus|add9|dim7|dim|aug|m|)"
    r"(?:\([^)]*\))?"
    r"(?:/([A-G](?:#|b)?))?$"
)

# Qualidade da cifra -> família comparável com o que o áudio detecta.
# Extensões/sus/add caem na família mais próxima: é simplificação
# declarada do relatório, não afirmação de que o acorde é a tríade.
_QUALITY_FAMILY = {
    "": "", "m": "m", "7": "7", "m7": "m7", "7M": "7M", "maj7": "7M", "M7": "7M",
    "9": "7", "11": "7", "13": "7", "6": "", "6/9": "", "add9": "",
    "sus4": "", "sus2": "", "sus": "", "dim": "m", "dim7": "m",
    "m7b5": "m7", "m7(b5)": "m7", "aug": "",
}


def parse_chord_name(chord: str) -> tuple[int, str] | None:
    """``(classe da fundamental, família)`` ou ``None`` se não reconhecer."""
    match = _CHORD_RE.match(chord.strip())
    if not match or match.group(1) not in NOTE_TO_PC:
        return None
    return NOTE_TO_PC[match.group(1)], _QUALITY_FAMILY[match.group(2)]


def parse_key_name(key: str) -> tuple[int, str] | None:
    """``(classe da tônica, "major"|"minor")`` de "C", "Am", "Eb maior"..."""
    text = key.strip()
    text = re.sub(r"^tom\s*:\s*", "", text, flags=re.IGNORECASE)
    mode = "major"
    lowered = text.lower()
    for suffix, suffix_mode in (
        (" menor", "minor"), (" maior", "major"),
        ("menor", "minor"), ("maior", "major"),
    ):
        if lowered.endswith(suffix):
            mode = suffix_mode
            text = text[: -len(suffix)].strip()
            break
    else:
        if text.endswith("m") and not text.endswith("maj"):
            mode = "minor"
            text = text[:-1]
    if text not in NOTE_TO_PC:
        return None
    return NOTE_TO_PC[text], mode


@dataclass(frozen=True)
class HarmonyReport:
    key_match: bool | None  # None = faltou um dos lados
    related_key: bool  # relativo maior/menor (mesmo campo harmônico)
    transposition_semitones: int | None  # cifra -> áudio, se houver dica
    missing_in_audio: tuple[str, ...]  # na cifra, não detectados
    extra_in_audio: tuple[str, ...]  # detectados, fora da cifra
    divergences: tuple[str, ...]
    observations: tuple[str, ...]

    @property
    def has_divergences(self) -> bool:
        return bool(self.divergences)

    @property
    def text(self) -> str:
        lines = ["Conferência harmonia do áudio × cifra:"]
        lines += [f"- {line}" for line in self.observations]
        lines += [f"- DIVERGÊNCIA: {line}" for line in self.divergences]
        if not self.divergences:
            lines.append("- Sem divergências: o áudio confere com a cifra.")
        return "\n".join(lines)

    def __str__(self) -> str:
        return self.text


def _chord_set(chords: Iterable) -> dict[tuple[int, str], str]:
    """Conjunto normalizado {(fundamental, família): grafia exibida}."""
    result: dict[tuple[int, str], str] = {}
    for item in chords:
        name = item[2] if isinstance(item, (tuple, list)) else str(item)
        if name == NO_CHORD:
            continue
        parsed = parse_chord_name(name)
        if parsed is not None:
            result.setdefault(parsed, name)
    return result


def compare_with_cifra(
    detected_key: KeyEstimate | str | None,
    cifra_key: str | None,
    detected_chords: Iterable,
    cifra_chords: Iterable[str],
) -> HarmonyReport:
    """Relatório de divergências entre harmonia detectada e a cifra.

    ``detected_chords`` aceita a saída de ``estimate_chords`` (tuplas) ou
    só nomes; ``cifra_chords`` são os acordes da cifra (extensões e
    baixos invertidos são simplificados para a família comparável).
    """
    observations: list[str] = []
    divergences: list[str] = []

    detected_parsed: tuple[int, str] | None = None
    if isinstance(detected_key, KeyEstimate):
        detected_parsed = (detected_key.tonic_pc, detected_key.mode)
        observations.append(
            f"Tom detectado no áudio: {detected_key.label} "
            f"(confiança {detected_key.confidence:.0%}"
            + (
                f"; alternativa: {detected_key.alternative.key})"
                if detected_key.alternative
                else ")"
            )
        )
        if detected_key.confidence < 0.4:
            observations.append(
                "Confiança do tom baixa: tratar a comparação de tom como fraca."
            )
    elif detected_key:
        detected_parsed = parse_key_name(detected_key)
    cifra_parsed = parse_key_name(cifra_key) if cifra_key else None
    if cifra_key:
        observations.append(f"Tom da cifra: {cifra_key}")

    key_match: bool | None = None
    related_key = False
    transposition: int | None = None
    if detected_parsed and cifra_parsed:
        key_match = detected_parsed == cifra_parsed
        # Relativo: menor está 3 semitons abaixo do maior correspondente.
        related_key = (
            detected_parsed[1] != cifra_parsed[1]
            and (detected_parsed[0] - cifra_parsed[0]) % 12
            == (9 if detected_parsed[1] == "minor" else 3)
        )
        if key_match:
            observations.append("Tom do áudio confere com o tom da cifra.")
        elif related_key:
            observations.append(
                "Tom detectado é o relativo maior/menor do tom da cifra: "
                "mesmo campo harmônico, pode ser só o centro tonal puxando "
                "para o relativo — conferir ouvindo, não é divergência certa."
            )
        else:
            divergences.append(
                f"tom do áudio ({_key_name(*detected_parsed)}) difere do tom "
                f"da cifra ({_key_name(*cifra_parsed)})"
            )
            if detected_parsed[1] == cifra_parsed[1]:
                # Menor deslocamento com sinal: cifra D x áudio C = -2.
                transposition = ((detected_parsed[0] - cifra_parsed[0] + 6) % 12) - 6
    elif not cifra_key:
        observations.append("Cifra sem tom informado: comparação de tom pulada.")
    elif not detected_key:
        observations.append("Sem tom detectado: comparação de tom pulada.")

    detected_set = _chord_set(detected_chords)
    cifra_set = _chord_set(cifra_chords)

    def _mode_of(family: str) -> str:
        return "m" if family in ("m", "m7") else ""

    # Mesma fundamental e mesmo modo (maior/menor) com qualidade
    # diferente (cifra G9 x áudio G) é observação, não divergência:
    # extensão é justamente o que o template simplifica.
    quality_notes: list[str] = []
    missing_list: list[str] = []
    matched_detected: set[tuple[int, str]] = set()
    for (root, family), name in cifra_set.items():
        if (root, family) in detected_set:
            matched_detected.add((root, family))
            continue
        near = [
            parsed
            for parsed in detected_set
            if parsed[0] == root and _mode_of(parsed[1]) == _mode_of(family)
        ]
        if near:
            matched_detected.update(near)
            quality_notes.append(
                f"qualidade simplificada: cifra {name} x áudio "
                f"{detected_set[near[0]]} (mesma fundamental/modo)"
            )
        else:
            missing_list.append(name)
    missing = tuple(missing_list)
    extra = tuple(
        name
        for parsed, name in detected_set.items()
        if parsed not in cifra_set and parsed not in matched_detected
    )
    observations.extend(quality_notes)

    # Dica de transposição/capotraste: os acordes da cifra deslocados pelo
    # intervalo entre os tons explicam (quase) tudo que foi detectado.
    if transposition and cifra_set and detected_set:
        shifted = {
            ((root + transposition) % 12, family) for root, family in cifra_set
        }  # transposition pode ser negativo; o %12 resolve
        covered = len(shifted & set(detected_set)) / len(detected_set)
        if covered >= 0.8:
            capo = (
                f" (capotraste na casa {transposition} explicaria)"
                if transposition > 0
                else ""
            )
            observations.append(
                f"Os acordes detectados batem com a cifra deslocada de "
                f"{transposition:+d} semitom(ns){capo}: provável cifra em "
                f"outro tom que o da gravação."
            )
        else:
            transposition = None

    if cifra_set and detected_set:
        common = len(cifra_set) - len(missing)
        observations.append(
            f"Acordes em comum: {common} de {len(cifra_set)} da cifra "
            f"({len(detected_set)} detectados no áudio)."
        )
    if missing:
        divergences.append(
            "acordes da cifra não detectados no áudio: " + ", ".join(missing)
        )
    if extra:
        divergences.append(
            "acordes detectados fora da cifra: " + ", ".join(extra)
            + " (pode ser passagem/solo ou acorde simplificado na cifra)"
        )

    return HarmonyReport(
        key_match=key_match,
        related_key=related_key,
        transposition_semitones=transposition,
        missing_in_audio=missing,
        extra_in_audio=extra,
        divergences=tuple(divergences),
        observations=tuple(observations),
    )


# ---------------------------------------------------------------------------
# Compasso (heurístico, confiança baixa)
# ---------------------------------------------------------------------------

# Padrão de acento esperado por pulso regular (semínima em x/4, colcheia
# em 6/8) e prior fraco (4/4 é o mais comum no louvor).
_METER_PATTERNS: dict[str, tuple[tuple[float, ...], float]] = {
    "4/4": ((1.0, 0.0, 0.5, 0.0), 0.03),
    "3/4": ((1.0, 0.0, 0.0), 0.01),
    "6/8": ((1.0, 0.0, 0.0, 0.7, 0.0, 0.0), 0.0),
}


@dataclass(frozen=True)
class TimeSignatureEstimate:
    signature: str  # "4/4" | "3/4" | "6/8"
    confidence: float  # teto 0,6 de propósito: é palpite, não medição
    alternative: str | None
    rationale: str


def suggest_time_signature(
    beat_intervals: Sequence[float] | None = None,
    accents: Sequence[float] | None = None,
) -> TimeSignatureEstimate:
    """Palpite de compasso a partir de acentos por pulso ou intervalos.

    ``accents``: força de cada pulso regular (ex.: energia/onset por
    tempo; em 6/8, por colcheia). ``beat_intervals``: segundos entre
    tempos consecutivos — sinal bem mais fraco (intervalo quase não
    carrega o compasso), usado só na falta de acentos e com confiança
    ainda menor. Sem dados suficientes, sugere 4/4 com confiança mínima.
    """
    signal: list[float] | None = None
    source = ""
    confidence_cap = 0.6
    if accents is not None and len(accents) >= 6:
        signal = [float(a) for a in accents]
        source = "acentos por pulso"
    elif beat_intervals is not None and len(beat_intervals) >= 8:
        # Desvio relativo de cada intervalo vira um pseudo-acento fraco.
        intervals = [float(v) for v in beat_intervals]
        if any(v <= 0 or not math.isfinite(v) for v in intervals):
            raise ValueError("beat_intervals deve ter valores positivos")
        mean = sum(intervals) / len(intervals)
        signal = [abs(v - mean) / mean for v in intervals]
        source = "intervalos entre tempos (sinal fraco)"
        confidence_cap = 0.45

    if signal is None or max(signal) - min(signal) < 1e-9:
        return TimeSignatureEstimate(
            signature="4/4",
            confidence=0.2,
            alternative="3/4",
            rationale=(
                "Dados insuficientes ou sem variação de acento: 4/4 é só o "
                "palpite padrão (mais comum), confiança mínima."
            ),
        )

    scored: list[tuple[str, float]] = []
    for signature, (pattern, prior) in _METER_PATTERNS.items():
        # Melhor fase (onde cai o tempo 1) para este padrão.
        best = max(
            _pearson(signal, [pattern[(i - phase) % len(pattern)] for i in range(len(signal))])
            for phase in range(len(pattern))
        )
        scored.append((signature, best + prior))
    scored.sort(key=lambda item: item[1], reverse=True)
    (best_sig, best_score), (second_sig, second_score) = scored[0], scored[1]

    margin = best_score - second_score
    confidence = min(
        confidence_cap,
        0.25 + 0.25 * max(0.0, best_score) + 0.5 * min(0.3, margin),
    )
    return TimeSignatureEstimate(
        signature=best_sig,
        confidence=round(confidence, 3),
        alternative=second_sig,
        rationale=(
            f"Padrão de {source} combina mais com {best_sig} "
            f"(alternativa {second_sig}); heurística de confiança baixa — "
            f"confirmar ouvindo/contando antes de usar."
        ),
    )

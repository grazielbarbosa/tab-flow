"""Política de retenção dos artefatos locais do tab-flow (issue #27).

Módulo puro (stdlib): classifica arquivos do ``storage_root``, monta um
*plano* de limpeza com os expirados e só apaga num passo separado, com
confirmação explícita. Ver ``docs/conformidade.md`` para os prazos e o
porquê de cada um.

Layout esperado (o mesmo de ``audio_processor.storage_paths``)::

    <storage_root>/
        raw/<video_id>.wav          áudio bruto baixado
        stems/<video_id>/*.wav      stems do Demucs
        midi/<video_id>/**/*.mid    MIDI do Basic Pitch
        output/<video_id>/*         MusicXML/tabs gerados
        cifra-cache/*               HTML/cache do scraper (proposto)

Uso típico (job de limpeza, ex.: cron semanal ou tarefa Celery beat)::

    policy = RetentionPolicy.from_mapping(os.environ)
    plan = plan_cleanup(storage_root, policy)
    print(plan.summary())                 # revisar antes
    result = apply_cleanup(plan, root=storage_root, confirm=True)
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

__all__ = [
    "ArtifactKind",
    "ArtifactRecord",
    "CleanupItem",
    "CleanupPlan",
    "CleanupResult",
    "RetentionPolicy",
    "apply_cleanup",
    "classify_path",
    "plan_cleanup",
    "scan_directory",
]


class ArtifactKind(str, Enum):
    RAW_AUDIO = "raw"
    STEMS = "stems"
    MIDI = "midi"
    OUTPUT = "output"
    CIFRA_CACHE = "cifra-cache"
    UNKNOWN = "unknown"


# Primeiro componente do caminho relativo ao storage_root -> tipo.
_DIR_TO_KIND = {kind.value: kind for kind in ArtifactKind if kind is not ArtifactKind.UNKNOWN}

# Variável de ambiente por tipo: TABFLOW_RETENTION_RAW_DAYS etc.
_ENV_PREFIX = "TABFLOW_RETENTION_"
_ENV_SUFFIX = "_DAYS"


@dataclass(frozen=True)
class RetentionPolicy:
    """Dias de retenção por tipo de artefato; ``None`` = manter para sempre.

    Padrões (justificativa em docs/conformidade.md):
    áudio bruto e stems são cópias derivadas de conteúdo de terceiros e
    pesam muito — 7 dias, tempo de reprocessar/corrigir sem baixar de novo.
    MIDI é pequeno e derivado — 90 dias. Output (MusicXML/tabs) é o produto
    do usuário — manter. Cache de cifra — 30 dias.
    """

    raw_days: int | None = 7
    stems_days: int | None = 7
    midi_days: int | None = 90
    output_days: int | None = None
    cifra_cache_days: int | None = 30
    unknown_days: int | None = None  # nunca apagar o que não conhecemos

    def __post_init__(self) -> None:
        for name in (
            "raw_days",
            "stems_days",
            "midi_days",
            "output_days",
            "cifra_cache_days",
            "unknown_days",
        ):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} não pode ser negativo: {value}")

    def days_for(self, kind: ArtifactKind) -> int | None:
        return {
            ArtifactKind.RAW_AUDIO: self.raw_days,
            ArtifactKind.STEMS: self.stems_days,
            ArtifactKind.MIDI: self.midi_days,
            ArtifactKind.OUTPUT: self.output_days,
            ArtifactKind.CIFRA_CACHE: self.cifra_cache_days,
            ArtifactKind.UNKNOWN: self.unknown_days,
        }[kind]

    @classmethod
    def from_mapping(cls, env: Mapping[str, str]) -> "RetentionPolicy":
        """Monta a política de variáveis ``TABFLOW_RETENTION_<TIPO>_DAYS``.

        Valor vazio ou ``never``/``none``/``-`` = manter para sempre.
        Tipo ausente no mapa mantém o padrão da classe.
        """
        defaults = cls()
        values: dict[str, int | None] = {}
        fields = {
            ArtifactKind.RAW_AUDIO: "raw_days",
            ArtifactKind.STEMS: "stems_days",
            ArtifactKind.MIDI: "midi_days",
            ArtifactKind.OUTPUT: "output_days",
            ArtifactKind.CIFRA_CACHE: "cifra_cache_days",
            ArtifactKind.UNKNOWN: "unknown_days",
        }
        for kind, field_name in fields.items():
            key = f"{_ENV_PREFIX}{kind.value.upper().replace('-', '_')}{_ENV_SUFFIX}"
            raw = env.get(key)
            if raw is None:
                values[field_name] = getattr(defaults, field_name)
                continue
            raw = raw.strip().lower()
            if raw in ("", "never", "none", "-"):
                values[field_name] = None
                continue
            try:
                values[field_name] = int(raw)
            except ValueError:
                raise ValueError(f"{key} deve ser um inteiro de dias ou 'never': {raw!r}") from None
        return cls(**values)


@dataclass(frozen=True)
class ArtifactRecord:
    path: Path
    kind: ArtifactKind
    size_bytes: int
    modified_at: datetime  # sempre com tzinfo (UTC)


@dataclass(frozen=True)
class CleanupItem:
    record: ArtifactRecord
    retention_days: int
    age_days: float

    @property
    def path(self) -> Path:
        return self.record.path


@dataclass(frozen=True)
class CleanupPlan:
    items: tuple[CleanupItem, ...]
    kept_count: int
    generated_at: datetime

    @property
    def total_bytes(self) -> int:
        return sum(item.record.size_bytes for item in self.items)

    def summary(self) -> str:
        mb = self.total_bytes / (1024 * 1024)
        lines = [
            f"Plano de limpeza ({self.generated_at.isoformat()}): "
            f"{len(self.items)} arquivo(s) expirado(s), {mb:.1f} MiB, "
            f"{self.kept_count} mantido(s)."
        ]
        for item in self.items:
            lines.append(
                f"  - {item.path} [{item.record.kind.value}] "
                f"idade {item.age_days:.1f}d > retenção {item.retention_days}d"
            )
        return "\n".join(lines)


@dataclass
class CleanupResult:
    deleted: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    freed_bytes: int = 0


def classify_path(path: Path, root: Path) -> ArtifactKind:
    """Tipo do artefato pelo primeiro diretório abaixo de ``root``."""
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        return ArtifactKind.UNKNOWN
    if len(relative.parts) < 2:  # arquivo solto na raiz: não é artefato conhecido
        return ArtifactKind.UNKNOWN
    return _DIR_TO_KIND.get(relative.parts[0], ArtifactKind.UNKNOWN)


def scan_directory(root: Path) -> list[ArtifactRecord]:
    """Lista os arquivos sob ``root`` (sem seguir symlinks, sem apagar nada)."""
    records: list[ArtifactRecord] = []
    if not root.is_dir():
        return records
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        stat = path.stat()
        records.append(
            ArtifactRecord(
                path=path,
                kind=classify_path(path, root),
                size_bytes=stat.st_size,
                modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
            )
        )
    return records


def plan_cleanup(
    source: Path | Iterable[ArtifactRecord],
    policy: RetentionPolicy | None = None,
    *,
    now: datetime | None = None,
) -> CleanupPlan:
    """Monta o plano de limpeza. Não apaga nada.

    ``source`` pode ser o diretório ``storage_root`` ou registros já
    coletados (ex.: vindos do banco). Arquivo expira quando a idade
    (desde ``modified_at``) passa do prazo do tipo; prazo ``None``
    nunca expira.
    """
    policy = policy or RetentionPolicy()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now precisa de tzinfo")
    records = scan_directory(source) if isinstance(source, Path) else list(source)

    items: list[CleanupItem] = []
    kept = 0
    for record in records:
        days = policy.days_for(record.kind)
        if days is None:
            kept += 1
            continue
        modified = record.modified_at
        if modified.tzinfo is None:
            modified = modified.replace(tzinfo=timezone.utc)
        age = now - modified
        if age > timedelta(days=days):
            items.append(
                CleanupItem(
                    record=record,
                    retention_days=days,
                    age_days=age.total_seconds() / 86400,
                )
            )
        else:
            kept += 1
    items.sort(key=lambda item: item.record.modified_at)
    return CleanupPlan(items=tuple(items), kept_count=kept, generated_at=now)


def apply_cleanup(
    plan: CleanupPlan,
    *,
    root: Path | None = None,
    confirm: bool = False,
) -> CleanupResult:
    """Apaga os arquivos do plano. Passo separado, exige ``confirm=True``.

    Se ``root`` for informado, qualquer caminho fora dele é recusado
    (proteção contra plano montado com registros errados). Diretórios
    que ficarem vazios (ex.: ``stems/<video_id>/``) são removidos.
    Falha num arquivo não interrompe os demais.
    """
    if not confirm:
        raise ValueError(
            "apply_cleanup apaga arquivos: revise plan.summary() e "
            "chame com confirm=True"
        )
    resolved_root = root.resolve() if root is not None else None
    result = CleanupResult()
    parents: set[Path] = set()
    for item in plan.items:
        path = item.path
        if resolved_root is not None:
            try:
                path.resolve().relative_to(resolved_root)
            except ValueError:
                result.failed.append((path, "fora do storage_root"))
                continue
        try:
            size = path.stat().st_size if path.exists() else item.record.size_bytes
            os.remove(path)
        except FileNotFoundError:
            continue  # já apagado: objetivo cumprido
        except OSError as exc:
            result.failed.append((path, str(exc)))
            continue
        result.deleted.append(path)
        result.freed_bytes += size
        parents.add(path.parent)

    # Remove diretórios vazios deixados para trás, subindo até a raiz.
    for parent in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        current = parent
        while resolved_root is None or current.resolve() != resolved_root:
            try:
                current.rmdir()  # só remove se estiver vazio
            except OSError:
                break
            if current.parent == current:
                break
            current = current.parent
            if resolved_root is not None and resolved_root not in current.resolve().parents \
                    and current.resolve() != resolved_root:
                break
    return result

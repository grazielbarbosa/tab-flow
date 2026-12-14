"""Testes da política de retenção (issue #27)."""

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.retention import (  # noqa: E402
    ArtifactKind,
    RetentionPolicy,
    apply_cleanup,
    classify_path,
    plan_cleanup,
    scan_directory,
)

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)


def make_file(root: Path, relative: str, age_days: float, size: int = 10) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    mtime = (NOW - timedelta(days=age_days)).timestamp()
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture()
def storage(tmp_path: Path) -> Path:
    make_file(tmp_path, "raw/abc.wav", age_days=10)          # expira (7d)
    make_file(tmp_path, "raw/recente.wav", age_days=2)       # mantém
    make_file(tmp_path, "stems/abc/vocals.wav", age_days=30)  # expira (7d)
    make_file(tmp_path, "stems/abc/bass.wav", age_days=30)    # expira (7d)
    make_file(tmp_path, "midi/abc/bass/bass.mid", age_days=30)  # mantém (90d)
    make_file(tmp_path, "midi/velho/bass.mid", age_days=120)    # expira (90d)
    make_file(tmp_path, "output/abc/musica.mxl", age_days=400)  # mantém (sem prazo)
    make_file(tmp_path, "cifra-cache/pagina.html", age_days=31)  # expira (30d)
    make_file(tmp_path, "solto.txt", age_days=400)            # desconhecido: mantém
    make_file(tmp_path, "outro/x.bin", age_days=400)          # desconhecido: mantém
    return tmp_path


def test_classify_path(storage: Path) -> None:
    assert classify_path(storage / "raw/abc.wav", storage) is ArtifactKind.RAW_AUDIO
    assert classify_path(storage / "stems/abc/vocals.wav", storage) is ArtifactKind.STEMS
    assert classify_path(storage / "solto.txt", storage) is ArtifactKind.UNKNOWN
    assert classify_path(Path("/etc/passwd"), storage) is ArtifactKind.UNKNOWN


def test_plan_lists_only_expired_and_deletes_nothing(storage: Path) -> None:
    plan = plan_cleanup(storage, now=NOW)
    planned = {item.path.relative_to(storage).as_posix() for item in plan.items}
    assert planned == {
        "raw/abc.wav",
        "stems/abc/vocals.wav",
        "stems/abc/bass.wav",
        "midi/velho/bass.mid",
        "cifra-cache/pagina.html",
    }
    assert plan.kept_count == 5
    assert plan.total_bytes == 50
    # plano é só plano: nada foi apagado
    assert all(item.path.exists() for item in plan.items)
    assert "5 arquivo(s) expirado(s)" in plan.summary()


def test_boundary_age_equal_to_retention_is_kept(tmp_path: Path) -> None:
    make_file(tmp_path, "raw/limite.wav", age_days=7)
    plan = plan_cleanup(tmp_path, now=NOW)
    assert plan.items == ()


def test_custom_policy_and_never(tmp_path: Path) -> None:
    make_file(tmp_path, "raw/abc.wav", age_days=400)
    policy = RetentionPolicy(raw_days=None)
    assert plan_cleanup(tmp_path, policy, now=NOW).items == ()
    policy = RetentionPolicy(raw_days=0)
    assert len(plan_cleanup(tmp_path, policy, now=NOW).items) == 1


def test_policy_from_mapping() -> None:
    policy = RetentionPolicy.from_mapping(
        {
            "TABFLOW_RETENTION_RAW_DAYS": "1",
            "TABFLOW_RETENTION_STEMS_DAYS": "never",
            "TABFLOW_RETENTION_CIFRA_CACHE_DAYS": " 45 ",
        }
    )
    assert policy.raw_days == 1
    assert policy.stems_days is None
    assert policy.cifra_cache_days == 45
    assert policy.midi_days == 90  # padrão preservado
    with pytest.raises(ValueError):
        RetentionPolicy.from_mapping({"TABFLOW_RETENTION_RAW_DAYS": "logo"})
    with pytest.raises(ValueError):
        RetentionPolicy(raw_days=-1)


def test_apply_requires_confirmation(storage: Path) -> None:
    plan = plan_cleanup(storage, now=NOW)
    with pytest.raises(ValueError):
        apply_cleanup(plan, root=storage)
    assert all(item.path.exists() for item in plan.items)


def test_apply_deletes_and_prunes_empty_dirs(storage: Path) -> None:
    plan = plan_cleanup(storage, now=NOW)
    result = apply_cleanup(plan, root=storage, confirm=True)
    assert len(result.deleted) == 5
    assert result.failed == []
    assert result.freed_bytes == 50
    assert not (storage / "raw/abc.wav").exists()
    assert (storage / "raw/recente.wav").exists()
    assert (storage / "output/abc/musica.mxl").exists()
    # diretórios que esvaziaram somem; os com arquivo mantido ficam
    assert not (storage / "stems/abc").exists()
    assert not (storage / "midi/velho").exists()
    assert (storage / "midi/abc/bass/bass.mid").exists()
    assert storage.exists()


def test_apply_refuses_paths_outside_root(storage: Path, tmp_path: Path) -> None:
    outside = make_file(tmp_path, "fora/raw/x.wav", age_days=30)
    records = scan_directory(tmp_path / "fora")
    plan = plan_cleanup(records, now=NOW)
    # raiz distinta da pasta do arquivo "de fora" (storage == tmp_path)
    result = apply_cleanup(plan, root=storage / "raw", confirm=True)
    assert result.deleted == []
    assert len(result.failed) == 1
    assert outside.exists()


def test_scan_missing_directory(tmp_path: Path) -> None:
    assert scan_directory(tmp_path / "nao-existe") == []
    assert plan_cleanup(tmp_path / "nao-existe", now=NOW).items == ()


def test_naive_now_rejected(storage: Path) -> None:
    with pytest.raises(ValueError):
        plan_cleanup(storage, now=datetime(2026, 12, 14))

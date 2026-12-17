"""Validação de video_id e confinamento de caminhos sob o storage_root.

Módulo leve (só stdlib) para API/worker/testes usarem sem importar o
pipeline de áudio. ``video_id`` vem do banco: nunca é caminho confiável.
"""

from __future__ import annotations

import re
from pathlib import Path

# Só o alfabeto do id do YouTube. A criação da track já exige 11 chars;
# aqui também aceita ids legados curtos, mas nada de separador, ".." ou
# caminho absoluto.
_VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def validate_video_id(video_id: str) -> str:
    if not isinstance(video_id, str) or not _VIDEO_ID_PATTERN.fullmatch(video_id):
        raise ValueError(f"video_id inválido: {video_id!r}")
    return video_id


def confined_path(root: Path, *parts: str) -> Path:
    """``root/parts`` resolvido, recusando qualquer fuga de ``root``."""
    resolved_root = root.resolve()
    candidate = resolved_root.joinpath(*parts).resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        raise ValueError(f"caminho fora do storage_root: {candidate}")
    return candidate

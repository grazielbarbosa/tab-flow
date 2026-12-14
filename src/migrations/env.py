"""Ambiente de migração do Alembic (issue #13).

A URL do banco vem do app, nunca do alembic.ini:

1. variável de ambiente ``DATABASE_URL``, se definida (útil para
   apontar a migração para outro banco, ex.: teste/CI);
2. senão, ``app.core.config.settings.database_url`` — a mesma fonte
   que o app usa em runtime.

``target_metadata`` é o metadata dos modelos atuais, para
``alembic revision --autogenerate`` enxergar o schema desejado.
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# src/ no sys.path para importar o pacote `app` de qualquer cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    from app.core.config import settings

    return settings.database_url


try:
    from app.core.database import Base
    from app.models import setlist as _setlist  # noqa: F401  (registra tabelas)
    from app.models import track as _track  # noqa: F401

    target_metadata = Base.metadata
except Exception:  # autogenerate indisponível; upgrade/downgrade funcionam
    target_metadata = None


def run_migrations_offline() -> None:
    """Gera SQL sem conectar (``alembic upgrade head --sql``)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # SQLite: alterações de coluna/check exigem recriar a tabela.
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

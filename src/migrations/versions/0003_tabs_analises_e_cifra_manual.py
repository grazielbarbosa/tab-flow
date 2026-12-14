"""tabs_text, relatórios de análise e cifra manual persistidos

A tablatura do pipeline (``result["tabs"]``) não era persistida: PDF,
republicação (from_step=publicacao) e regeneração do Doc após edição
manual saíam sem a seção [Tablatura]. ``tabs_text`` guarda o texto
ASCII gerado na transcrição.

De quebra, ``harmony_report``/``quality_report`` (#19/#24) entraram no
modelo e na migração leve sem revisão Alembic equivalente — esta
revisão cobre as três colunas para o Alembic não divergir do modelo.
Também cobre a cifra manual (#27): ``cifra_text`` com o texto colado e
``cifra_text_hash`` único para deduplicação de reenvios (NULLs não
colidem, então músicas por URL não são afetadas).

Em banco que já tem alguma dessas colunas pela migração leve, adotar
com ``stamp`` ou remover as linhas já aplicadas antes do upgrade.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tracks", sa.Column("tabs_text", sa.Text(), nullable=True))
    op.add_column("tracks", sa.Column("harmony_report", sa.JSON(), nullable=True))
    op.add_column("tracks", sa.Column("quality_report", sa.JSON(), nullable=True))
    op.add_column("tracks", sa.Column("cifra_text", sa.Text(), nullable=True))
    op.add_column(
        "tracks", sa.Column("cifra_text_hash", sa.String(64), nullable=True)
    )
    op.create_index(
        "ix_tracks_cifra_text_hash", "tracks", ["cifra_text_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_tracks_cifra_text_hash", table_name="tracks")
    op.drop_column("tracks", "cifra_text_hash")
    op.drop_column("tracks", "cifra_text")
    op.drop_column("tracks", "quality_report")
    op.drop_column("tracks", "harmony_report")
    op.drop_column("tracks", "tabs_text")

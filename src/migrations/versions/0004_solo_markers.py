"""solo_markers automáticas persistidas

As marcações de solo detectadas pelo stem vocal (#8) viviam só no
``result`` do pipeline: republicação (from_step=publicacao),
regeneração do Doc após edição manual e PDF perdiam o [Solo]
automático (as manuais em cifra_sections já persistiam).
``solo_markers`` guarda a lista JSON detectada.

Em banco que já tem a coluna pela migração leve, adotar com ``stamp``
ou remover a linha do upgrade antes de rodar.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-14

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tracks", sa.Column("solo_markers", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("tracks", "solo_markers")

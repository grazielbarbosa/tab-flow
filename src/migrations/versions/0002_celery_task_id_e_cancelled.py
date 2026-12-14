"""celery_task_id + status CANCELLED (issue #22)

Pré-requisito da integração da fila: gravar o id da task Celery na
música e aceitar o status CANCELLED. No SQLite o Enum vira
``VARCHAR + CHECK``, então só adicionar o valor no Python não basta —
o banco existente rejeita 'CANCELLED'. O batch mode do Alembic recria
a tabela com o CHECK novo, copiando os dados (e preservando índices).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-14

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STATUS_ANTIGO = sa.Enum(
    "PENDING",
    "DOWNLOADING",
    "SEPARATING",
    "TRANSCRIBING",
    "UPLOADING",
    "COMPLETED",
    "FAILED",
    name="trackstatus",
    create_constraint=True,
)
STATUS_NOVO = sa.Enum(
    "PENDING",
    "DOWNLOADING",
    "SEPARATING",
    "TRANSCRIBING",
    "UPLOADING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    name="trackstatus",
    create_constraint=True,
)


def upgrade() -> None:
    with op.batch_alter_table("tracks") as batch_op:
        batch_op.add_column(sa.Column("celery_task_id", sa.String(), nullable=True))
        batch_op.alter_column(
            "status",
            existing_type=STATUS_ANTIGO,
            type_=STATUS_NOVO,
            existing_nullable=False,
        )
    op.create_index(
        "ix_tracks_celery_task_id", "tracks", ["celery_task_id"], unique=False
    )


def downgrade() -> None:
    # Atenção: falha se existir música com status CANCELLED (o CHECK
    # antigo rejeita a cópia). Reclassificar essas linhas antes.
    op.drop_index("ix_tracks_celery_task_id", table_name="tracks")
    with op.batch_alter_table("tracks") as batch_op:
        batch_op.alter_column(
            "status",
            existing_type=STATUS_NOVO,
            type_=STATUS_ANTIGO,
            existing_nullable=False,
        )
        batch_op.drop_column("celery_task_id")

"""schema inicial completo (tracks, setlists, setlist_items)

Retrata o schema que o app já cria hoje via ``Base.metadata.create_all``
+ ``ensure_schema()`` (issue #13): serve tanto para banco novo
(``alembic upgrade head``) quanto de ponto de ``stamp`` para banco
existente que já tem essas tabelas/colunas.

Revision ID: 0001
Revises:
Create Date: 2026-12-14

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Enum como está no modelo hoje (sem CANCELLED; entra na revisão 0002).
TRACK_STATUS = sa.Enum(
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


def upgrade() -> None:
    op.create_table(
        "tracks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("youtube_url", sa.String(), nullable=True),
        sa.Column("video_id", sa.String(), nullable=True),
        sa.Column("cifra_url", sa.String(), nullable=True),
        sa.Column("artist", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("musical_key", sa.String(), nullable=True),
        sa.Column("execution_key", sa.String(), nullable=True),
        sa.Column("capo", sa.Integer(), nullable=True),
        sa.Column("cifra_sections", sa.JSON(), nullable=True),
        sa.Column("upload_state", sa.JSON(), nullable=True),
        sa.Column("status", TRACK_STATUS, nullable=False),
        sa.Column("bpm", sa.Float(), nullable=True),
        sa.Column("chords_data", sa.JSON(), nullable=True),
        sa.Column("current_attempt", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.String(), nullable=True),
        sa.Column("google_doc_url", sa.String(), nullable=True),
        sa.Column("google_drive_mxl_url", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
    )
    # unique=True + index=True no modelo viram índice único.
    op.create_index("ix_tracks_youtube_url", "tracks", ["youtube_url"], unique=True)
    op.create_index("ix_tracks_video_id", "tracks", ["video_id"], unique=False)
    op.create_index("ix_tracks_cifra_url", "tracks", ["cifra_url"], unique=True)

    op.create_table(
        "setlists",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
    )

    op.create_table(
        "setlist_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "setlist_id",
            sa.Integer(),
            sa.ForeignKey("setlists.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "track_id", sa.Integer(), sa.ForeignKey("tracks.id"), nullable=False
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("execution_key", sa.String(), nullable=True),
        sa.Column("capo", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_setlist_items_setlist_id", "setlist_items", ["setlist_id"], unique=False
    )
    op.create_index(
        "ix_setlist_items_track_id", "setlist_items", ["track_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_setlist_items_track_id", table_name="setlist_items")
    op.drop_index("ix_setlist_items_setlist_id", table_name="setlist_items")
    op.drop_table("setlist_items")
    op.drop_table("setlists")
    op.drop_index("ix_tracks_cifra_url", table_name="tracks")
    op.drop_index("ix_tracks_video_id", table_name="tracks")
    op.drop_index("ix_tracks_youtube_url", table_name="tracks")
    op.drop_table("tracks")

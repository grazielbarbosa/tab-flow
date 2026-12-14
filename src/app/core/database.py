from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Colunas adicionadas após a primeira versão; bancos SQLite existentes são
# migrados no startup sem perder registros (Alembic entra na issue #13).
_ADDED_COLUMNS = {
    "cifra_url": "VARCHAR",
    "artist": "VARCHAR",
    "musical_key": "VARCHAR",
    "cifra_sections": "JSON",
    "upload_state": "JSON",
    "execution_key": "VARCHAR",
    "capo": "INTEGER",
    "celery_task_id": "VARCHAR",
    "harmony_report": "JSON",
    "quality_report": "JSON",
    "tabs_text": "TEXT",
    "solo_markers": "JSON",
    "cifra_text": "TEXT",
    "cifra_text_hash": "VARCHAR(64)",
}


def ensure_schema() -> None:
    Base.metadata.create_all(bind=engine)
    if not settings.database_url.startswith("sqlite"):
        return
    existing = {column["name"] for column in inspect(engine).get_columns("tracks")}
    with engine.begin() as connection:
        for name, ddl_type in _ADDED_COLUMNS.items():
            if name not in existing:
                connection.execute(text(f"ALTER TABLE tracks ADD COLUMN {name} {ddl_type}"))
        # Unicidade da deduplicação da cifra manual em bancos migrados
        # (bancos novos já nascem com o índice via create_all). NULLs não
        # colidem, então músicas por URL não são afetadas.
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_tracks_cifra_text_hash "
                "ON tracks (cifra_text_hash)"
            )
        )

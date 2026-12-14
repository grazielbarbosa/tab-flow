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

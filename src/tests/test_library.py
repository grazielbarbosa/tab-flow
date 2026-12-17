import os
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault(
    "SESSION_SECRET", "test-only-disposable-secret-0123456789abcdef"
)

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.library import list_library, normalize_search_text, router
from app.core.database import Base, get_db
from app.models.track import Track, TrackStatus


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(router, prefix="/api")

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client


def add_track(db, *, artist, title, status=TrackStatus.COMPLETED, days_ago=0, **kwargs):
    created_at = datetime(2026, 12, 14, 12, 0, 0) - timedelta(days=days_ago)
    track = Track(
        artist=artist,
        title=title,
        status=status,
        created_at=created_at,
        updated_at=created_at,
        **kwargs,
    )
    db.add(track)
    db.commit()
    db.refresh(track)
    return track


def seed_library(db):
    antiga = add_track(
        db,
        artist="Laura Souguellis",
        title="Em Teus Braços",
        musical_key="F",
        cifra_url="https://www.cifraclub.com.br/laura-souguellis/em-teus-bracos/",
        google_doc_url="https://docs.google.com/document/d/exemplo/edit",
        days_ago=3,
    )
    pendente = add_track(
        db,
        artist="Ministério Zoe",
        title="Aquieta Minh'alma",
        status=TrackStatus.PENDING,
        days_ago=2,
    )
    recente = add_track(
        db,
        artist="Gabriel Guedes",
        title="Santo Pra Sempre",
        bpm=72.0,
        days_ago=1,
    )
    return antiga, pendente, recente


def test_normalize_search_text_remove_acentos_e_caixa():
    assert normalize_search_text("  Em   Teus BRAÇOS ") == "em teus bracos"


def test_busca_ignora_acentos_e_caixa(db):
    antiga, _, _ = seed_library(db)

    response = list_library(q="BRACOS", status_filter=None, limit=20, offset=0, db=db)

    assert response.total == 1
    assert response.items[0].track_id == antiga.id
    assert response.items[0].google_doc_url.endswith("/edit")


def test_busca_com_termos_em_artista_e_titulo(db):
    antiga, _, _ = seed_library(db)

    response = list_library(q="laura bracos", status_filter=None, limit=20, offset=0, db=db)

    assert [item.track_id for item in response.items] == [antiga.id]


def test_filtro_por_status_e_ordenacao_recentes_primeiro(db):
    antiga, pendente, recente = seed_library(db)

    todas = list_library(q=None, status_filter=None, limit=20, offset=0, db=db)
    concluidas = list_library(
        q=None, status_filter=TrackStatus.COMPLETED, limit=20, offset=0, db=db
    )

    assert [item.track_id for item in todas.items] == [recente.id, pendente.id, antiga.id]
    assert [item.track_id for item in concluidas.items] == [recente.id, antiga.id]
    assert concluidas.total == 2


def test_paginacao_mantem_total_e_has_next(db):
    antiga, pendente, recente = seed_library(db)

    primeira = list_library(q=None, status_filter=None, limit=2, offset=0, db=db)
    segunda = list_library(q=None, status_filter=None, limit=2, offset=2, db=db)

    assert [item.track_id for item in primeira.items] == [recente.id, pendente.id]
    assert primeira.total == 3
    assert primeira.has_next is True
    assert [item.track_id for item in segunda.items] == [antiga.id]
    assert segunda.has_next is False


def test_busca_sem_resultado_e_curinga_literal(db):
    seed_library(db)

    sem_resultado = list_library(q="inexistente", status_filter=None, limit=20, offset=0, db=db)
    curinga = list_library(q="%", status_filter=None, limit=20, offset=0, db=db)

    assert sem_resultado.total == 0
    assert sem_resultado.items == []
    assert curinga.total == 0


def test_endpoint_library(client, db):
    seed_library(db)

    response = client.get("/api/library", params={"q": "santo", "status": "COMPLETED"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["limit"] == 20
    assert payload["offset"] == 0
    assert payload["has_next"] is False
    assert payload["items"][0]["artist"] == "Gabriel Guedes"
    assert payload["items"][0]["status"] == "COMPLETED"


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"status": "INVALIDO"},
    ],
)
def test_endpoint_rejeita_parametros_invalidos(client, params):
    response = client.get("/api/library", params=params)

    assert response.status_code == 422

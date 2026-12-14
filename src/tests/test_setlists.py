import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.setlists import router
from app.core.database import Base, get_db
from app.models.setlist import Setlist, SetlistItem  # noqa: F401  (registra tabelas)
from app.models.track import Track, TrackStatus

SECTIONS = {
    "sections": [
        {
            "name": "Refrão",
            "occurrences": 2,
            "lines": [
                {"text": "C               G", "backing_vocal": False},
                {"text": "Letra inventada aqui", "backing_vocal": False},
            ],
        }
    ],
    "sequence": [
        {"name": "Refrão", "section_index": 0, "is_repeat": False},
        {"name": "Refrão", "section_index": 0, "is_repeat": True},
    ],
    "chords": [],
}


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with session_factory() as db:
        db.add_all(
            [
                Track(
                    id=1,
                    artist="Artista Um",
                    title="Canção Um",
                    musical_key="C",
                    cifra_sections=SECTIONS,
                    status=TrackStatus.COMPLETED,
                ),
                Track(
                    id=2,
                    artist="Artista Dois",
                    title="Canção Dois",
                    musical_key="G",
                    cifra_sections=None,
                    status=TrackStatus.COMPLETED,
                ),
            ]
        )
        db.commit()

    app = FastAPI()
    app.include_router(router, prefix="/api")

    def override_db():
        with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    return TestClient(app)


def _create_with_items(client):
    setlist = client.post(
        "/api/setlists", json={"name": "Culto de domingo", "event_date": "2026-12-20"}
    ).json()
    client.post(f"/api/setlists/{setlist['id']}/items", json={"track_id": 1})
    client.post(
        f"/api/setlists/{setlist['id']}/items",
        json={"track_id": 2, "execution_key": "Eb", "capo": 3},
    )
    return setlist["id"]


def test_crud_e_itens_ordenados(client):
    setlist_id = _create_with_items(client)
    detail = client.get(f"/api/setlists/{setlist_id}").json()
    assert detail["item_count"] == 2
    assert [item["track_id"] for item in detail["items"]] == [1, 2]
    assert detail["items"][1]["execution_key"] == "Eb"
    assert detail["items"][1]["capo_suggestions"]

    listing = client.get("/api/setlists").json()
    assert listing[0]["name"] == "Culto de domingo"


def test_reordenar_remover_e_validar(client):
    setlist_id = _create_with_items(client)
    items = client.get(f"/api/setlists/{setlist_id}").json()["items"]
    reordered = client.put(
        f"/api/setlists/{setlist_id}/items/order",
        json={"item_ids": [items[1]["id"], items[0]["id"]]},
    ).json()
    assert [item["track_id"] for item in reordered["items"]] == [2, 1]
    assert [item["position"] for item in reordered["items"]] == [0, 1]

    bad = client.put(
        f"/api/setlists/{setlist_id}/items/order", json={"item_ids": [items[0]["id"]]}
    )
    assert bad.status_code == 422

    removed = client.delete(
        f"/api/setlists/{setlist_id}/items/{items[1]['id']}"
    ).json()
    assert [item["track_id"] for item in removed["items"]] == [1]
    assert removed["items"][0]["position"] == 0


def test_documento_com_indice_transposicao_e_negrito(client):
    setlist = client.post("/api/setlists", json={"name": "Culto"}).json()
    client.post(
        f"/api/setlists/{setlist['id']}/items",
        json={"track_id": 1, "execution_key": "D"},
    )
    client.post(f"/api/setlists/{setlist['id']}/items", json={"track_id": 2})
    response = client.post(f"/api/setlists/{setlist['id']}/document")
    assert response.status_code == 200
    document = response.json()
    text = document["text"]
    assert "[Índice]" in text
    assert "1. Artista Um - Canção Um — Tom: D" in text
    # Cifra transposta de C para D e repetição só como marcação.
    assert "D               A" in text
    assert text.count("[Refrão]") == 2
    assert text.count("Letra inventada aqui") == 1
    # Negrito cobre os acordes transpostos.
    bold_texts = {text[r["start"] : r["end"]] for r in document["bold_ranges"]}
    assert {"D", "A"} <= bold_texts
    # Música sem cifra gera aviso, não quebra.
    assert any("Canção Dois" in warning for warning in document["warnings"])


def test_documento_com_capo_mostra_formas(client):
    setlist = client.post("/api/setlists", json={"name": "Culto"}).json()
    client.post(
        f"/api/setlists/{setlist['id']}/items",
        json={"track_id": 1, "execution_key": "Eb", "capo": 3},
    )
    document = client.post(f"/api/setlists/{setlist['id']}/document").json()
    assert "Tom: Eb (capo 3, formas em C)" in document["text"]
    # Formas em C: acordes originais mantidos.
    assert "C               G" in document["text"]


def test_erros(client):
    assert client.get("/api/setlists/999").status_code == 404
    setlist = client.post("/api/setlists", json={"name": "Vazia"}).json()
    assert client.post(f"/api/setlists/{setlist['id']}/document").status_code == 422
    assert (
        client.post(f"/api/setlists/{setlist['id']}/items", json={"track_id": 999}).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/setlists/{setlist['id']}/items",
            json={"track_id": 1, "execution_key": "H"},
        ).status_code
        == 422
    )

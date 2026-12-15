"""Entrada manual de cifra (alternativa sem scraping, #27).

SQLite em memória de verdade (modelo + migração leve entregues) e fake
para o Celery via monkeypatch: nenhuma chamada a broker, rede ou Google.
Sem stubs de módulo: reimportar `app.models.track` sob stub duplicava a
classe no metadata do SQLAlchemy e quebrava testes posteriores.
"""

import types

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import jobs, routes
from app.core.database import Base
from app.models import setlist as _setlist_models  # noqa: F401  (registra tabelas)
from app.models.track import Track, TrackStatus
from app.worker import tasks


class FakeCelery:
    def __init__(self):
        self.sent = []

    def send_task(self, name, args=None, kwargs=None):
        self.sent.append((name, args, kwargs))
        return types.SimpleNamespace(id=f"task-{len(self.sent)}")


@pytest.fixture(autouse=True)
def _fake_celery(monkeypatch):
    monkeypatch.setattr(routes, "celery_app", FakeCelery())


CIFRA = """Tom: C

[Intro]
C        G
La la la la

[Refrão]
Am       F
Canta comigo agora

[Refrão]
Am       F
Canta comigo agora
"""


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    yield session
    session.close()


def _create(db, **kwargs):
    return routes.create_track(routes.TrackCreate(**kwargs), db=db)


def test_cria_track_manual_e_enfileira(db):
    response = _create(
        db, cifra_text=CIFRA, artist="  Artista  ", title="Música", execution_key="D"
    )
    assert response.cifra_source == "manual"
    assert response.artist == "Artista"
    assert response.execution_key == "D"
    track = db.get(Track, response.track_id)
    assert track.cifra_text.startswith("Tom: C")
    assert track.cifra_text_hash
    assert track.celery_task_id == "task-1"


def test_dedup_mesmo_texto_e_tons(db):
    first = _create(db, cifra_text=CIFRA, execution_key="D")
    # CRLF/espaços de borda não criam música nova.
    again = _create(db, cifra_text=CIFRA.replace("\n", "\r\n") + "\n\n", execution_key="D")
    assert again.track_id == first.track_id
    # Outro tom de execução é outra transposição: música nova.
    other = _create(db, cifra_text=CIFRA, execution_key="E")
    assert other.track_id != first.track_id


def test_url_e_texto_juntos_sao_rejeitados(db):
    with pytest.raises(HTTPException) as exc:
        _create(
            db,
            cifra_url="https://www.cifraclub.com.br/artista/musica/",
            cifra_text=CIFRA,
        )
    assert exc.value.status_code == 422


def test_texto_curto_e_tom_invalido_sao_rejeitados(db):
    with pytest.raises(HTTPException):
        _create(db, cifra_text="C  G")
    with pytest.raises(HTTPException):
        _create(db, cifra_text=CIFRA, musical_key="H")
    with pytest.raises(HTTPException):
        _create(db, cifra_text=CIFRA, execution_key="sol")


def test_sem_nenhuma_fonte_e_rejeitado(db):
    with pytest.raises(HTTPException):
        _create(db)


def test_worker_parseia_texto_sem_fetch_e_transpoe(db, monkeypatch):
    def boom(*_args, **_kwargs):  # garante que não houve scraping
        raise AssertionError("fetch_cifra não deveria ser chamado")

    monkeypatch.setattr("app.services.cifra_scraper.fetch_cifra", boom)
    response = _create(db, cifra_text=CIFRA, title="Música", execution_key="D")
    track = db.get(Track, response.track_id)

    tasks.process_cifra(track, db)

    # Tom veio da linha "Tom: C"; execução em D transpõe C->D, Am->Bm.
    assert track.musical_key == "C"
    assert track.capo is not None
    sections = track.cifra_sections
    names = [section["name"] for section in sections["sections"]]
    assert "Refrão" in names
    # Refrão repetido deduplicado: uma seção, duas ocorrências na sequência.
    refrao = next(s for s in sections["sections"] if s["name"] == "Refrão")
    assert refrao["occurrences"] == 2
    all_lines = "\n".join(
        line["text"] for section in sections["sections"] for line in section["lines"]
    )
    assert "D" in all_lines and "Bm" in all_lines
    assert "Tom:" not in all_lines
    chords = {span["chord"] for span in sections["chords"]}
    assert {"D", "A", "Bm", "G"} <= chords


def test_worker_sem_transposicao_mantem_acordes(db):
    response = _create(db, cifra_text=CIFRA)
    track = db.get(Track, response.track_id)
    tasks.process_cifra(track, db)
    chords = {span["chord"] for span in track.cifra_sections["chords"]}
    assert {"C", "G", "Am", "F"} <= chords
    assert track.capo is None


def test_reprocessar_cifra_manual(db):
    response = _create(db, cifra_text=CIFRA)
    track = db.get(Track, response.track_id)
    track.status = TrackStatus.COMPLETED
    track.cifra_sections = {"sections": [], "sequence": []}
    db.commit()

    fake_celery = types.SimpleNamespace(
        send_task=lambda name, args=None, kwargs=None: types.SimpleNamespace(id="task-9")
    )
    result = jobs.reprocess_track(
        track.id, db, from_step="cifra", celery=fake_celery
    )
    assert result.celery_task_id == "task-9"
    assert track.cifra_sections is None
    assert track.status == TrackStatus.PENDING

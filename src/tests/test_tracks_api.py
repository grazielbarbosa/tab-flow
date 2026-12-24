import pytest
from fastapi import HTTPException

from app.api.routes import TrackCreate, create_track


class FakeQuery:
    def __init__(self, result=None):
        self._result = result

    def filter(self, *args):
        return self

    def first(self):
        return self._result

    def scalar(self):
        # Cota de jobs (#65): nenhuma música ativa neste fake.
        return 0


class FakeDB:
    def __init__(self):
        self.added = []

    def query(self, model):
        return FakeQuery()

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        pass

    def refresh(self, obj):
        obj.id = 1

    def delete(self, obj):
        self.added.remove(obj)

    def rollback(self):
        pass


def test_create_track_exige_ao_menos_uma_url(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        create_track(TrackCreate(), db=FakeDB())
    assert exc.value.status_code == 422


def test_create_track_so_cifra(monkeypatch):
    sent = {}
    monkeypatch.setattr(
        "app.api.routes.celery_app.send_task",
        lambda name, args: sent.update(name=name, args=args),
    )
    db = FakeDB()
    response = create_track(
        TrackCreate(cifra_url="https://www.cifraclub.com.br/artista/musica/"), db=db
    )
    assert response.track_id == 1
    assert db.added[0].cifra_url.endswith("/artista/musica/")
    assert db.added[0].youtube_url is None
    assert sent["args"] == [1]


def test_create_track_rejeita_cifra_invalida():
    with pytest.raises(HTTPException) as exc:
        create_track(TrackCreate(cifra_url="https://example.com/a/b/"), db=FakeDB())
    assert exc.value.status_code == 422

"""GET /health e middleware de request_id (issue #26).

Usa fakes de broker/banco: não precisa de Redis nem de worker de verdade.
"""

from fastapi.testclient import TestClient

import app.main as main
from app.core.database import get_db


class _Inspect:
    def __init__(self, replies):
        self._replies = replies

    def ping(self):
        return self._replies


class _FakeCelery:
    def __init__(self, replies):
        self.control = type(
            "Control", (), {"inspect": lambda self_, timeout=None: _Inspect(replies)}
        )()


def test_health_ok_com_worker_respondendo(monkeypatch):
    monkeypatch.setattr(main, "celery_app", _FakeCelery({"celery@host": {"ok": "pong"}}))
    client = TestClient(main.app)
    response = client.get("/health", headers={"X-Request-Id": "req-teste"})
    assert response.status_code == 200
    assert response.json()["status"] in ("ok", "degraded")  # fila depende do banco local
    assert response.headers["x-request-id"] == "req-teste"


def test_health_degraded_sem_worker_mas_200(monkeypatch):
    monkeypatch.setattr(main, "celery_app", _FakeCelery({}))
    client = TestClient(main.app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.headers["x-request-id"]  # gerado pelo middleware


def test_health_down_sem_banco_retorna_503(monkeypatch):
    monkeypatch.setattr(main, "celery_app", _FakeCelery({}))

    class BrokenDB:
        def execute(self, *args, **kwargs):
            raise RuntimeError("banco fora do ar")

    def broken_db():
        yield BrokenDB()

    main.app.dependency_overrides[get_db] = broken_db
    try:
        response = TestClient(main.app, raise_server_exceptions=False).get("/health")
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["status"] == "down"

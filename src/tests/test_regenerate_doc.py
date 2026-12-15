"""Gatilho de regeneração do Doc editado (issue #18).

Stubs mínimos substituem FastAPI/pydantic/SQLAlchemy/Celery/Google antes
de importar ``app.api.sections`` e ``app.worker.tasks``; nenhuma chamada
real a broker ou Google.
"""

import enum
import sys
import types
from pathlib import Path

import pytest


class TrackStatus(str, enum.Enum):
    PENDING = "PENDING"
    DOWNLOADING = "DOWNLOADING"
    SEPARATING = "SEPARATING"
    TRANSCRIBING = "TRANSCRIBING"
    UPLOADING = "UPLOADING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class FakeDB:
    def __init__(self, track):
        self.track = track
        self.commits = 0
        self.closed = False

    def get(self, _model, track_id):
        return self.track if self.track and self.track.id == track_id else None

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def refresh(self, _track):
        pass

    def close(self):
        self.closed = True


def _track(**overrides):
    data = dict(
        id=1,
        status=TrackStatus.COMPLETED,
        cifra_sections={"sections": [], "sequence": []},
        upload_state={"document_id": "doc-1", "doc_regeneration_pending": True},
        celery_task_id=None,
        error_message=None,
        current_attempt=1,
    )
    data.update(overrides)
    return types.SimpleNamespace(**data)


def _install_stubs():
    src = Path(__file__).resolve().parents[1]
    for name, rel in (
        ("app", "app"),
        ("app.api", "app/api"),
        ("app.core", "app/core"),
        ("app.models", "app/models"),
        ("app.services", "app/services"),
        ("app.worker", "app/worker"),
    ):
        package = types.ModuleType(name)
        package.__path__ = [str(src / rel)]
        sys.modules[name] = package

    # --- FastAPI / pydantic / SQLAlchemy (só o que sections.py usa) ---
    fastapi = types.ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code, detail):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class APIRouter:
        def __init__(self, **_kwargs):
            pass

        def get(self, *_a, **_k):
            return lambda fn: fn

        def put(self, *_a, **_k):
            return lambda fn: fn

    fastapi.APIRouter = APIRouter
    fastapi.Depends = lambda fn: fn
    fastapi.HTTPException = HTTPException
    sys.modules["fastapi"] = fastapi

    pydantic = types.ModuleType("pydantic")

    class BaseModel:
        def __init__(self, **kwargs):
            for key in dir(type(self)):
                if not key.startswith("_") and not callable(getattr(type(self), key)):
                    setattr(self, key, getattr(type(self), key))
            for key, value in kwargs.items():
                setattr(self, key, value)

    pydantic.BaseModel = BaseModel
    pydantic.Field = lambda default=None, **_k: default
    sys.modules["pydantic"] = pydantic

    sqlalchemy = types.ModuleType("sqlalchemy")
    orm = types.ModuleType("sqlalchemy.orm")
    orm.Session = object
    sqlalchemy.orm = orm
    sys.modules["sqlalchemy"] = sqlalchemy
    sys.modules["sqlalchemy.orm"] = orm

    # --- Celery / Google ---
    celery = types.ModuleType("celery")
    celery_exceptions = types.ModuleType("celery.exceptions")

    class MaxRetriesExceededError(Exception):
        pass

    celery_exceptions.MaxRetriesExceededError = MaxRetriesExceededError
    celery.exceptions = celery_exceptions
    sys.modules["celery"] = celery
    sys.modules["celery.exceptions"] = celery_exceptions

    googleapiclient = types.ModuleType("googleapiclient")
    google_errors = types.ModuleType("googleapiclient.errors")

    class HttpError(Exception):
        pass

    google_errors.HttpError = HttpError
    googleapiclient.errors = google_errors
    sys.modules["googleapiclient"] = googleapiclient
    sys.modules["googleapiclient.errors"] = google_errors

    # --- Módulos do app ---
    config = types.ModuleType("app.core.config")
    config.settings = types.SimpleNamespace(storage_root="/tmp")
    sys.modules["app.core.config"] = config

    database = types.ModuleType("app.core.database")
    database.SessionLocal = lambda: None  # substituído por teste
    database.get_db = lambda: None
    sys.modules["app.core.database"] = database

    errors = types.ModuleType("app.core.errors")
    errors.describe_error = lambda exc, stage=None: ("Erro público.", f"detalhe: {exc}")
    sys.modules["app.core.errors"] = errors

    observability = types.ModuleType("app.core.observability")
    import contextlib
    import logging

    observability.correlation = lambda **_k: contextlib.nullcontext()
    observability.get_logger = lambda name: logging.getLogger(name)
    observability.record_failure = lambda *_a, **_k: None
    observability.record_status = lambda *_a, **_k: None
    observability.stage_timer = lambda *_a, **_k: contextlib.nullcontext()
    sys.modules["app.core.observability"] = observability

    track_mod = types.ModuleType("app.models.track")
    track_mod.Track = object
    track_mod.TrackStatus = TrackStatus
    sys.modules["app.models.track"] = track_mod

    audio = types.ModuleType("app.services.audio_processor")

    class RetryableAudioError(Exception):
        pass

    audio.RetryableAudioError = RetryableAudioError
    sys.modules["app.services.audio_processor"] = audio

    editing = types.ModuleType("app.services.section_editing")

    class SectionEditError(ValueError):
        pass

    editing.SectionEditError = SectionEditError
    editing.validate_cifra_sections = lambda data: data
    sys.modules["app.services.section_editing"] = editing

    celery_app_mod = types.ModuleType("app.worker.celery_app")

    class FakeCeleryApp:
        def __init__(self):
            self.sent = []
            self.fail = False

        def task(self, **_kwargs):
            return lambda fn: fn

        def send_task(self, name, args=None, kwargs=None):
            if self.fail:
                raise ConnectionError("broker fora")
            self.sent.append((name, args, kwargs))
            return types.SimpleNamespace(id="task-123")

    celery_app_mod.celery_app = FakeCeleryApp()
    sys.modules["app.worker.celery_app"] = celery_app_mod
    return celery_app_mod.celery_app


# Snapshot de sys.modules: os stubs acima valem só para importar o módulo
# sob teste; restaurar depois evita poluir a coleta dos demais testes
# (ex.: stub de fastapi quebrando `from fastapi import FastAPI` alheio).
_saved_modules = dict(sys.modules)

FAKE_CELERY = _install_stubs()
for _m in ("app.api.sections", "app.worker.tasks"):
    sys.modules.pop(_m, None)  # reimporta sob os stubs

from app.api import sections  # noqa: E402
from app.worker import tasks  # noqa: E402

for _name in list(sys.modules):
    if _name not in _saved_modules:
        del sys.modules[_name]
sys.modules.update(_saved_modules)
del _saved_modules


@pytest.fixture(autouse=True)
def _reset_celery():
    FAKE_CELERY.sent.clear()
    FAKE_CELERY.fail = False
    yield


def _payload(mark=True):
    return sections.SectionsUpdate(
        cifra_sections={"sections": [{"name": "Refrão"}], "sequence": []},
        mark_doc_for_regeneration=mark,
    )


# --- PUT /sections -------------------------------------------------------


def test_put_enfileira_regeneracao_e_grava_task_id():
    track = _track(upload_state={"document_id": "doc-1"})
    db = FakeDB(track)
    response = sections.update_sections(1, _payload(), db=db)
    assert FAKE_CELERY.sent == [("app.worker.tasks.regenerate_doc", [1], None)]
    assert response.doc_regeneration_enqueued is True
    assert response.celery_task_id == "task-123"
    assert response.doc_regeneration_pending is True
    assert track.celery_task_id == "task-123"
    assert track.upload_state["document_id"] == "doc-1"


def test_put_sem_marcacao_nao_enfileira():
    track = _track(upload_state={"document_id": "doc-1"})
    response = sections.update_sections(1, _payload(mark=False), db=FakeDB(track))
    assert FAKE_CELERY.sent == []
    assert response.doc_regeneration_enqueued is False
    assert response.doc_regeneration_pending is False


def test_put_broker_fora_503_mantendo_edicao_e_flag():
    FAKE_CELERY.fail = True
    track = _track(upload_state={"document_id": "doc-1"})
    with pytest.raises(sections.HTTPException) as excinfo:
        sections.update_sections(1, _payload(), db=FakeDB(track))
    assert excinfo.value.status_code == 503
    # Edição salva e pendência marcada para disparo posterior.
    assert track.cifra_sections["sections"][0]["name"] == "Refrão"
    assert track.upload_state["doc_regeneration_pending"] is True
    assert track.celery_task_id is None


# --- Task regenerate_doc ---------------------------------------------------


class FakeSelf:
    def __init__(self, retries=0):
        self.request = types.SimpleNamespace(id="task-123", retries=retries)
        self.retried = None

    def retry(self, exc=None, countdown=None):
        self.retried = (exc, countdown)
        raise _RetrySignal()


class _RetrySignal(Exception):
    pass


def _run_task(track, upload_results, fake_self=None):
    db = FakeDB(track)
    tasks.SessionLocal = lambda: db
    workspace = types.ModuleType("app.services.google_workspace")
    workspace.upload_results = upload_results
    saved = sys.modules.get("app.services.google_workspace")
    sys.modules["app.services.google_workspace"] = workspace
    try:
        tasks.regenerate_doc(fake_self or FakeSelf(), track.id)
    finally:
        # Restaura para não poluir testes posteriores (solo/tabs).
        if saved is None:
            sys.modules.pop("app.services.google_workspace", None)
        else:
            sys.modules["app.services.google_workspace"] = saved
    return db


def test_task_regenera_e_restaura_completed():
    track = _track(status=TrackStatus.FAILED, error_message="erro antigo")
    calls = []

    def upload_results(t, result, db):
        calls.append(result)
        t.status = TrackStatus.UPLOADING  # como o upload_results real

    _run_task(track, upload_results)
    assert calls == [{}]
    assert track.status == TrackStatus.COMPLETED
    assert track.error_message is None
    assert track.celery_task_id == "task-123"


def test_task_respeita_cancelada():
    track = _track(status=TrackStatus.CANCELLED)
    calls = []
    _run_task(track, lambda *a: calls.append(a))
    assert calls == []
    assert track.status == TrackStatus.CANCELLED


def test_task_cancelada_durante_publicacao_nao_sobrescreve():
    track = _track()

    def upload_results(t, result, db):
        t.status = TrackStatus.CANCELLED  # cancelou no meio

    _run_task(track, upload_results)
    assert track.status == TrackStatus.CANCELLED


def test_task_erro_http_reagenda_retry():
    track = _track()
    fake_self = FakeSelf(retries=1)

    def upload_results(t, result, db):
        raise tasks.HttpError("503 do Google")  # classe stub capturada no import

    with pytest.raises(_RetrySignal):
        _run_task(track, upload_results, fake_self)
    assert fake_self.retried[1] == 2
    assert track.status == TrackStatus.COMPLETED  # ainda não falhou


def test_task_erro_generico_marca_failed_com_mensagem_publica():
    track = _track()

    def upload_results(t, result, db):
        raise RuntimeError("token=segredo")

    with pytest.raises(RuntimeError):
        _run_task(track, upload_results)
    assert track.status == TrackStatus.FAILED
    assert track.error_message == "Erro público."

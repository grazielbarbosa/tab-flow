"""Cancelar, reprocessar e fila (issue #22) com fakes de Celery/DB.

As dependências (fastapi/pydantic/sqlalchemy/celery e os módulos do app)
são substituídas por stubs mínimos antes de importar ``app.api.jobs``,
como em test_upload_idempotency.py; nenhuma chamada real acontece.
"""

import enum
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


def _install_stubs():
    fastapi = types.ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code, detail, headers=None):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail
            self.headers = headers

    class APIRouter:
        def _decorator(self, *args, **kwargs):
            return lambda fn: fn

        post = _decorator
        get = _decorator

    fastapi.APIRouter = APIRouter
    fastapi.HTTPException = HTTPException
    fastapi.Depends = lambda dependency=None: dependency
    fastapi.status = types.SimpleNamespace(HTTP_202_ACCEPTED=202)

    pydantic = types.ModuleType("pydantic")

    class BaseModel:
        def __init__(self, **kwargs):
            for key, value in kwargs.items():
                setattr(self, key, value)

    pydantic.BaseModel = BaseModel

    sqlalchemy = types.ModuleType("sqlalchemy")
    orm = types.ModuleType("sqlalchemy.orm")
    orm.Session = object
    sqlalchemy.orm = orm
    # func.count(...) da contagem agregada da fila (#65): o FakeDB
    # distingue a query de contagem pelo nº de argumentos.
    sqlalchemy.func = types.SimpleNamespace(count=lambda column: ("count", column))

    src = Path(__file__).resolve().parents[1]
    for name, rel in (
        ("app", "app"),
        ("app.api", "app/api"),
        ("app.core", "app/core"),
        ("app.models", "app/models"),
        ("app.worker", "app/worker"),
    ):
        package = types.ModuleType(name)
        package.__path__ = [str(src / rel)]
        sys.modules[name] = package

    database = types.ModuleType("app.core.database")
    database.get_db = lambda: None

    track_mod = types.ModuleType("app.models.track")

    class TrackStatus(str, enum.Enum):
        PENDING = "PENDING"
        DOWNLOADING = "DOWNLOADING"
        SEPARATING = "SEPARATING"
        TRANSCRIBING = "TRANSCRIBING"
        UPLOADING = "UPLOADING"
        COMPLETED = "COMPLETED"
        FAILED = "FAILED"
        CANCELLED = "CANCELLED"

    track_mod.TrackStatus = TrackStatus

    class _FakeColumn:
        def in_(self, values):
            return ("in", tuple(values))

        def asc(self):
            return self

    class Track:
        status = _FakeColumn()
        created_at = _FakeColumn()
        id = _FakeColumn()

    track_mod.Track = Track

    # Cota de jobs (#65): stub sem efeito aqui — a cota real é testada
    # com banco de verdade em test_rate_limit_quota.py.
    quota_mod = types.ModuleType("app.core.job_quota")
    quota_mod.ACTIVE_STATUSES = (
        TrackStatus.PENDING,
        TrackStatus.DOWNLOADING,
        TrackStatus.SEPARATING,
        TrackStatus.TRANSCRIBING,
        TrackStatus.UPLOADING,
    )
    quota_mod.ensure_job_quota = lambda db, max_active=None: None

    celery_mod = types.ModuleType("app.worker.celery_app")
    celery_mod.celery_app = None  # testes injetam o fake explicitamente

    sys.modules.update(
        {
            "fastapi": fastapi,
            "pydantic": pydantic,
            "sqlalchemy": sqlalchemy,
            "sqlalchemy.orm": orm,
            "app.core.database": database,
            "app.core.job_quota": quota_mod,
            "app.models.track": track_mod,
            "app.worker.celery_app": celery_mod,
        }
    )
    return HTTPException, TrackStatus


# Snapshot de sys.modules: os stubs valem só para importar o módulo sob
# teste; restaurar depois evita poluir a coleta dos demais testes
# (ex.: stub de fastapi quebrando `from fastapi import FastAPI` alheio).
_saved_modules = dict(sys.modules)

HTTPException, TrackStatus = _install_stubs()
sys.modules.pop("app.api.jobs", None)  # reimporta sob os stubs
from app.api.jobs import cancel_track, queue_overview, reprocess_track  # noqa: E402

for _name in list(sys.modules):
    if _name not in _saved_modules:
        del sys.modules[_name]
sys.modules.update(_saved_modules)
del _saved_modules


class FakeControl:
    def __init__(self):
        self.revoked = []

    def revoke(self, task_id, terminate=False, signal=None):
        self.revoked.append((task_id, terminate, signal))


class FakeCelery:
    def __init__(self, fail_send=False):
        self.control = FakeControl()
        self.sent = []
        self.fail_send = fail_send

    def send_task(self, name, args=None, kwargs=None):
        if self.fail_send:
            raise ConnectionError("broker fora do ar")
        self.sent.append((name, args, kwargs))
        return types.SimpleNamespace(id="task-nova-123")


class FakeQuery:
    """Emula só o encadeamento usado pela fila agregada (#65).

    A semântica SQL de verdade (GROUP BY/filtro/limite) é testada com
    SQLite real em test_rate_limit_quota.py; aqui o fake devolve o que o
    banco devolveria para os tracks do cenário.
    """

    def __init__(self, items):
        self._items = list(items)
        self._limit = None

    def group_by(self, *args):
        return self

    def filter(self, *args):
        active = {
            TrackStatus.PENDING,
            TrackStatus.DOWNLOADING,
            TrackStatus.SEPARATING,
            TrackStatus.TRANSCRIBING,
            TrackStatus.UPLOADING,
        }
        self._items = [t for t in self._items if t.status in active]
        return self

    def order_by(self, *args):
        self._items.sort(key=lambda t: (t.created_at, t.id))
        return self

    def limit(self, value):
        self._limit = value
        return self

    def all(self):
        items = self._items
        return items[: self._limit] if self._limit is not None else list(items)


class FakeDB:
    def __init__(self, tracks):
        self.tracks = {t.id: t for t in tracks}
        self.commits = 0

    def get(self, model, track_id):
        return self.tracks.get(track_id)

    def query(self, *args):
        if len(args) > 1:
            # query(Track.status, func.count(Track.id)).group_by(...)
            counts = {}
            for track in self.tracks.values():
                counts[track.status] = counts.get(track.status, 0) + 1
            return FakeQuery(list(counts.items()))
        return FakeQuery(self.tracks.values())

    def commit(self):
        self.commits += 1


def make_track(**overrides):
    now = datetime.now(timezone.utc)
    data = dict(
        id=1,
        status=TrackStatus.SEPARATING,
        cifra_url="https://www.cifraclub.com.br/artista/musica/",
        cifra_text=None,
        youtube_url="https://www.youtube.com/watch?v=abcdefghijk",
        artist="Artista",
        title="Música",
        cifra_sections={"sections": []},
        celery_task_id="task-abc",
        error_message=None,
        current_attempt=1,
        created_at=now - timedelta(minutes=10),
        updated_at=now - timedelta(minutes=2),
    )
    data.update(overrides)
    return types.SimpleNamespace(**data)


def test_cancel_revoga_task_e_marca_cancelled():
    track = make_track()
    celery = FakeCelery()
    response = cancel_track(1, FakeDB([track]), celery=celery)
    assert response.status == TrackStatus.CANCELLED
    assert response.revoked is True
    assert celery.control.revoked == [("task-abc", True, "SIGTERM")]
    assert track.status == TrackStatus.CANCELLED


def test_cancel_sem_task_id_nao_revoga():
    track = make_track(status=TrackStatus.PENDING, celery_task_id=None)
    celery = FakeCelery()
    response = cancel_track(1, FakeDB([track]), celery=celery)
    assert response.revoked is False
    assert celery.control.revoked == []


@pytest.mark.parametrize(
    "status_", [TrackStatus.COMPLETED, TrackStatus.FAILED, TrackStatus.CANCELLED]
)
def test_cancel_terminal_retorna_409(status_):
    with pytest.raises(HTTPException) as exc:
        cancel_track(1, FakeDB([make_track(status=status_)]), celery=FakeCelery())
    assert exc.value.status_code == 409


def test_cancel_inexistente_retorna_404():
    with pytest.raises(HTTPException) as exc:
        cancel_track(99, FakeDB([]), celery=FakeCelery())
    assert exc.value.status_code == 404


def test_reprocess_cifra_limpa_secoes_e_registra_task_id():
    track = make_track(status=TrackStatus.COMPLETED)
    celery = FakeCelery()
    response = reprocess_track(1, FakeDB([track]), from_step="cifra", celery=celery)
    assert track.cifra_sections is None
    assert track.status == TrackStatus.PENDING
    assert track.celery_task_id == "task-nova-123"
    assert response.celery_task_id == "task-nova-123"
    assert celery.sent == [
        ("app.worker.tasks.process_track_pipeline", [1], {"from_step": "cifra"})
    ]


def test_reprocess_audio_mantem_cifra():
    track = make_track(status=TrackStatus.FAILED, error_message="falhou")
    reprocess_track(1, FakeDB([track]), from_step="audio", celery=FakeCelery())
    assert track.cifra_sections == {"sections": []}
    assert track.error_message is None
    assert track.current_attempt == 0


def test_reprocess_ativo_retorna_409():
    with pytest.raises(HTTPException) as exc:
        reprocess_track(1, FakeDB([make_track()]), from_step="audio", celery=FakeCelery())
    assert exc.value.status_code == 409


@pytest.mark.parametrize(
    "from_step,overrides",
    [
        ("cifra", {"cifra_url": None}),
        ("audio", {"youtube_url": None}),
        ("publicacao", {"youtube_url": None, "cifra_sections": None}),
        ("inexistente", {}),
    ],
)
def test_reprocess_invalido_retorna_422(from_step, overrides):
    track = make_track(status=TrackStatus.FAILED, **overrides)
    with pytest.raises(HTTPException) as exc:
        reprocess_track(1, FakeDB([track]), from_step=from_step, celery=FakeCelery())
    assert exc.value.status_code == 422


def test_reprocess_fila_fora_retorna_503_e_marca_failed():
    track = make_track(status=TrackStatus.COMPLETED)
    with pytest.raises(HTTPException) as exc:
        reprocess_track(1, FakeDB([track]), from_step="audio", celery=FakeCelery(fail_send=True))
    assert exc.value.status_code == 503
    assert track.status == TrackStatus.FAILED


def test_queue_contagens_posicoes_e_tempos():
    now = datetime.now(timezone.utc)
    tracks = [
        make_track(id=1, status=TrackStatus.SEPARATING,
                   created_at=now - timedelta(minutes=10),
                   updated_at=now - timedelta(minutes=2)),
        make_track(id=2, status=TrackStatus.PENDING,
                   created_at=now - timedelta(minutes=5),
                   updated_at=now - timedelta(minutes=5)),
        make_track(id=3, status=TrackStatus.PENDING,
                   created_at=now - timedelta(minutes=1),
                   updated_at=now - timedelta(minutes=1)),
        make_track(id=4, status=TrackStatus.COMPLETED),
        make_track(id=5, status=TrackStatus.CANCELLED),
    ]
    overview = queue_overview(FakeDB(tracks), now=now)
    assert overview.counts["PENDING"] == 2
    assert overview.counts["SEPARATING"] == 1
    assert overview.counts["COMPLETED"] == 1
    assert overview.counts["CANCELLED"] == 1
    assert overview.counts["FAILED"] == 0
    assert [item.track_id for item in overview.active] == [1, 2, 3]
    assert overview.active[0].position is None
    assert overview.active[1].position == 1
    assert overview.active[2].position == 2
    assert overview.active[0].elapsed_seconds == pytest.approx(600, abs=1)
    assert overview.active[0].step_elapsed_seconds == pytest.approx(120, abs=1)

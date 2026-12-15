"""Retry da publicação não duplica Doc, texto nem uploads (issue #10).

Usa fakes dos serviços Google; nenhuma chamada real. As dependências
pesadas (google-*, sqlalchemy, pydantic-settings) são substituídas por
stubs mínimos antes de importar o módulo.
"""

import enum
import json
import sys
import types
from pathlib import Path

import pytest


def _install_stubs():
    config = types.ModuleType("app.core.config")
    config.settings = types.SimpleNamespace(
        google_client_secrets_file="client_secret.json",
        google_credentials_file="./storage/google_credentials.json",
        google_redirect_uri="http://localhost:8000/api/auth/google/callback",
    )
    track_mod = types.ModuleType("app.models.track")

    class TrackStatus(str, enum.Enum):
        UPLOADING = "UPLOADING"

    track_mod.TrackStatus = TrackStatus
    track_mod.Track = object
    src = Path(__file__).resolve().parents[1]
    for name, rel in (
        ("app", "app"),
        ("app.core", "app/core"),
        ("app.models", "app/models"),
        ("app.services", "app/services"),
    ):
        package = types.ModuleType(name)
        package.__path__ = [str(src / rel)]
        sys.modules[name] = package
    sys.modules["app.core.config"] = config
    sys.modules["app.models.track"] = track_mod


# Snapshot de sys.modules: os stubs valem só para importar o módulo sob
# teste; restaurar depois evita poluir a coleta dos demais testes
# (ex.: stub de fastapi quebrando `from fastapi import FastAPI` alheio).
_saved_modules = dict(sys.modules)

_install_stubs()
sys.modules.pop("app.services.google_workspace", None)  # reimporta sob os stubs
from app.services.google_workspace import upload_results  # noqa: E402

for _name in list(sys.modules):
    if _name not in _saved_modules:
        del sys.modules[_name]
sys.modules.update(_saved_modules)
del _saved_modules


class FakeRequest:
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


class FakeDocs:
    def __init__(self):
        self.created = 0
        self.inserted = []
        self.fail_next_insert = False
        self._text = {}

    def documents(self):
        return self

    def create(self, body):
        def run():
            self.created += 1
            doc_id = f"doc-{self.created}"
            self._text[doc_id] = ""
            return {"documentId": doc_id}

        return FakeRequest(run)

    def get(self, documentId):
        text = self._text.get(documentId, "")
        content = [
            {"paragraph": {"elements": [{"textRun": {"content": text}}]}}
        ] if text else []
        return FakeRequest(lambda: {"body": {"content": content}})

    def batchUpdate(self, documentId, body):
        def run():
            if self.fail_next_insert:
                self.fail_next_insert = False
                raise RuntimeError("falha transitória ao inserir")
            text = body["requests"][0]["insertText"]["text"]
            self.inserted.append(text)
            self._text[documentId] += text
            return {}

        return FakeRequest(run)


class FakeDrive:
    def __init__(self, fail_on=()):
        self.uploaded = []
        self.fail_on = set(fail_on)

    def files(self):
        return self

    def create(self, body, media_body, fields):
        name = body["name"]

        def run():
            if name in self.fail_on:
                self.fail_on.discard(name)
                raise RuntimeError("falha transitória no upload")
            self.uploaded.append(name)
            return {"id": f"id-{name}", "webViewLink": f"https://drive/{name}"}

        return FakeRequest(run)


class FakeDB:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def make_track():
    return types.SimpleNamespace(
        title="Música Teste",
        artist="Artista Teste",
        video_id="abc123",
        bpm=72.0,
        status=None,
        google_doc_url=None,
        google_drive_mxl_url=None,
        upload_state=None,
        musical_key="C",
        execution_key=None,
        youtube_url=None,
        cifra_sections=None,
        tabs_text=None,
        solo_markers=None,
    )


def make_result():
    return {
        "tabs": "Guitar\ne|-03-|",
        "mxl": [Path("bass.mxl"), Path("other.mxl")],
    }


def run(track, docs, drive):
    upload_results(
        track, make_result(), FakeDB(), docs=docs, drive=drive,
        media_upload_factory=lambda path: ("media", path),
    )


def test_falha_apos_criar_doc_retry_nao_duplica():
    track, docs, drive = make_track(), FakeDocs(), FakeDrive()
    docs.fail_next_insert = True
    with pytest.raises(RuntimeError):
        run(track, docs, drive)
    assert track.google_doc_url.endswith("/doc-1/edit")  # persistido na hora

    run(track, docs, drive)  # retry
    assert docs.created == 1
    assert len(docs.inserted) == 1
    assert drive.uploaded == ["bass.mxl", "other.mxl"]


def test_falha_apos_primeiro_upload_retry_pula_enviado():
    track, docs, drive = make_track(), FakeDocs(), FakeDrive(fail_on={"other.mxl"})
    with pytest.raises(RuntimeError):
        run(track, docs, drive)
    assert json.loads(track.google_drive_mxl_url) == ["https://drive/bass.mxl"]

    run(track, docs, drive)
    assert docs.created == 1
    assert len(docs.inserted) == 1
    assert drive.uploaded == ["bass.mxl", "other.mxl"]  # bass não reenviado
    assert json.loads(track.google_drive_mxl_url) == [
        "https://drive/bass.mxl",
        "https://drive/other.mxl",
    ]


def test_texto_ja_inserido_sem_flag_nao_duplica():
    # Falha entre inserir o texto e persistir a flag.
    track, docs, drive = make_track(), FakeDocs(), FakeDrive()
    run(track, docs, drive)
    track.upload_state["doc_content_inserted"] = False
    run(track, docs, drive)
    assert docs.created == 1
    assert len(docs.inserted) == 1


def test_registro_antigo_sem_upload_state_reutiliza_doc():
    track, docs, drive = make_track(), FakeDocs(), FakeDrive()
    docs._text["doc-antigo"] = (
        "Artista Teste - Música Teste\nTom: C\nBPM: 72\n\n"
        "[Tablatura]\n\nGuitar\ne|-03-|\n"
    )
    track.google_doc_url = "https://docs.google.com/document/d/doc-antigo/edit"
    run(track, docs, drive)
    assert docs.created == 0
    assert docs.inserted == []
    assert track.upload_state["document_id"] == "doc-antigo"

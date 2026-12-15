"""Regeneração do Doc após edição manual das seções (issue #18).

Fakes do Docs/Drive API simulando índices 1-based, deleteContentRange e
insertText; nenhuma chamada real. Stubs mínimos substituem config,
modelo e doc_builder antes de importar o módulo.
"""

import enum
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

    doc_builder = types.ModuleType("app.services.doc_builder")

    def build_document(**kwargs):
        markers = kwargs.get("solo_markers") or []
        lines = [f"{kwargs.get('artist')} - {kwargs.get('title')}"]
        lines += [f"{m['insertion_index']}:{m['label']}" for m in markers]
        sections = (kwargs.get("cifra_sections") or {}).get("sections") or []
        lines += [f"[{s['name']}]" for s in sections]
        text = "\n".join(lines) + "\n"
        return types.SimpleNamespace(
            text=text,
            bold_ranges=(types.SimpleNamespace(start=0, end=5),),
            title_range=types.SimpleNamespace(start=0, end=len(lines[0])),
            font_family="Roboto Mono",
        )

    doc_builder.build_document = build_document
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
    sys.modules["app.services.doc_builder"] = doc_builder


# Snapshot de sys.modules: os stubs valem só para importar o módulo sob
# teste; restaurar depois evita poluir a coleta dos demais testes
# (ex.: stub de fastapi quebrando `from fastapi import FastAPI` alheio).
_saved_modules = dict(sys.modules)

_install_stubs()
sys.modules.pop("app.services.google_workspace", None)  # reimporta sob os stubs
from app.services.google_workspace import _merged_solo_markers, upload_results  # noqa: E402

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
    """Doc = texto com quebra final implícita, como no Docs API."""

    def __init__(self):
        self.created = 0
        self.batches = []
        self._text = {}

    def documents(self):
        return self

    def create(self, body):
        def run():
            self.created += 1
            doc_id = f"doc-{self.created}"
            self._text[doc_id] = "\n"
            return {"documentId": doc_id}

        return FakeRequest(run)

    def get(self, documentId):
        text = self._text.get(documentId, "\n")
        content = [{
            "startIndex": 1,
            "endIndex": 1 + len(text),
            "paragraph": {"elements": [{"textRun": {"content": text}}]},
        }]
        return FakeRequest(lambda: {"body": {"content": content}})

    def batchUpdate(self, documentId, body):
        def run():
            self.batches.append(body["requests"])
            text = self._text[documentId]
            for request in body["requests"]:
                if "deleteContentRange" in request:
                    rng = request["deleteContentRange"]["range"]
                    text = text[: rng["startIndex"] - 1] + text[rng["endIndex"] - 1:]
                elif "insertText" in request:
                    insert = request["insertText"]
                    if "endOfSegmentLocation" in insert:
                        text = text[:-1] + insert["text"] + "\n" if text.endswith("\n") else text + insert["text"]
                    else:
                        index = insert["location"]["index"] - 1
                        text = text[:index] + insert["text"] + text[index:]
            self._text[documentId] = text
            return {}

        return FakeRequest(run)

    def text(self, doc_id="doc-1"):
        return self._text[doc_id]


class FakeDrive:
    def files(self):
        return self

    def create(self, body, media_body, fields):  # pragma: no cover
        raise AssertionError("não deveria enviar .mxl nestes testes")


class FakeDb:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def make_track(**overrides):
    track = types.SimpleNamespace(
        id=1, artist="Artista", title="Música", video_id="vid",
        musical_key="C", execution_key=None, youtube_url=None, bpm=None,
        cifra_sections={"sections": [{"name": "Refrão editado"}], "sequence": []},
        upload_state={}, google_doc_url=None, google_drive_mxl_url=None,
        status=None,
    )
    for key, value in overrides.items():
        setattr(track, key, value)
    return track


def publish(track, docs, result=None):
    upload_results(track, result or {}, FakeDb(), docs=docs, drive=FakeDrive(),
                   media_upload_factory=lambda path: path)


def test_regeneracao_substitui_conteudo_e_limpa_flag():
    docs = FakeDocs()
    docs._text["doc-1"] = "Artista - Música\n[Refrão antigo]\n"
    docs.created = 1
    track = make_track(upload_state={
        "document_id": "doc-1",
        "doc_content_inserted": False,
        "doc_regeneration_pending": True,
        "mxl_uploads": {"a.mxl": {"id": "1", "url": "https://drive/a"}},
    })
    publish(track, docs)
    assert "[Refrão antigo]" not in docs.text()
    assert "[Refrão editado]" in docs.text()
    assert docs.text().count("Artista - Música") == 1
    assert docs.created == 1  # mesmo Doc, nenhum novo
    assert track.upload_state["doc_regeneration_pending"] is False
    assert track.upload_state["doc_content_inserted"] is True
    assert track.upload_state["mxl_uploads"]  # uploads preservados
    # Um único batchUpdate com delete + insert + formatação.
    assert len(docs.batches) == 1
    kinds = [next(iter(r)) for r in docs.batches[0]]
    assert kinds[0] == "deleteContentRange"
    assert kinds[1] == "insertText"
    assert "updateTextStyle" in kinds
    delete = docs.batches[0][0]["deleteContentRange"]["range"]
    assert delete == {"startIndex": 1, "endIndex": len("Artista - Música\n[Refrão antigo]\n")}


def test_regeneracao_idempotente_quando_texto_ja_e_o_novo():
    docs = FakeDocs()
    track = make_track(upload_state={
        "document_id": "doc-1", "doc_content_inserted": False,
        "doc_regeneration_pending": True, "mxl_uploads": {},
    })
    docs._text["doc-1"] = "Artista - Música\n[Refrão editado]\n"
    publish(track, docs)
    assert docs.batches == []  # nada a substituir
    assert track.upload_state["doc_regeneration_pending"] is False


def test_regeneracao_sem_documento_cria_e_insere():
    docs = FakeDocs()
    track = make_track(upload_state={
        "doc_content_inserted": False, "doc_regeneration_pending": True,
        "mxl_uploads": {},
    })
    publish(track, docs)
    assert docs.created == 1
    assert "[Refrão editado]" in docs.text()
    assert track.upload_state["doc_regeneration_pending"] is False


def test_sem_pendencia_nao_reescreve_doc_publicado():
    docs = FakeDocs()
    docs._text["doc-1"] = "conteúdo publicado\n"
    track = make_track(upload_state={
        "document_id": "doc-1", "doc_content_inserted": True, "mxl_uploads": {},
    })
    publish(track, docs)
    assert docs.batches == []
    assert docs.text() == "conteúdo publicado\n"


def test_solo_manual_vence_automatico_na_mesma_posicao():
    track = make_track(cifra_sections={
        "sections": [], "sequence": [],
        "solo_markers": [{"insertion_index": 2, "label": "[Solo manual]"}],
    })
    result = {"solo_markers": [
        {"insertion_index": 2, "label": "[Solo]"},
        {"insertion_index": 0, "label": "[Intro]"},
        {"insertion_index": 0, "label": "[Intro]"},  # duplicata
    ]}
    assert _merged_solo_markers(track, result) == [
        {"insertion_index": 0, "label": "[Intro]"},
        {"insertion_index": 2, "label": "[Solo manual]"},
    ]


def test_solo_markers_formatos_alternativos():
    track = make_track(cifra_sections={"solo_markers": {1: "[Solo]"}})
    assert _merged_solo_markers(track, {"solo_markers": [(3, ["[Solo]", "[Bis]"])]}) == [
        {"insertion_index": 1, "label": "[Solo]"},
        {"insertion_index": 3, "label": "[Solo]"},
        {"insertion_index": 3, "label": "[Bis]"},
    ]
    assert _merged_solo_markers(make_track(cifra_sections=None), {}) == []

"""Persistência das tablaturas (tabs_text) com fakes.

Cobre: pipeline grava tabs_text (sem apagar com retranscrição vazia),
upload usa a persistida quando o result não traz tabs, PDF inclui
[Tablatura] e a republicação monta o result do cache com as tabs.
"""

from types import SimpleNamespace


def _track(**overrides):
    base = dict(
        id=1, title="Música", artist="Artista", video_id="vid",
        musical_key="C", execution_key=None, youtube_url=None,
        cifra_url=None, bpm=72.0, cifra_sections=None,
        tabs_text="Guitarra (other)\ne|--0--|", upload_state=None,
        status=None, error_message=None, google_doc_url=None,
        google_drive_mxl_url=None, celery_task_id=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_built_document_usa_tabs_persistidas_sem_result():
    from app.services.google_workspace import _built_document

    doc = _built_document(_track(), {})
    assert "[Tablatura]" in doc.text
    assert "e|--0--|" in doc.text


def test_built_document_prefere_tabs_do_result():
    from app.services.google_workspace import _built_document

    doc = _built_document(_track(), {"tabs": "Baixo (bass)\nG|--2--|"})
    assert "G|--2--|" in doc.text
    assert "e|--0--|" not in doc.text


def test_built_document_sem_tabs_nao_quebra():
    from app.services.google_workspace import _built_document

    doc = _built_document(_track(tabs_text=None), {})
    assert "[Tablatura]" not in doc.text


def test_load_cached_result_traz_tabs_persistidas(monkeypatch, tmp_path):
    from app.worker import tasks

    monkeypatch.setattr(tasks.settings, "storage_root", str(tmp_path))
    result = tasks.load_cached_result(_track())
    assert result["tabs"] == "Guitarra (other)\ne|--0--|"


def test_pdf_inclui_tablatura_persistida(monkeypatch):
    from app.api import pdf as pdf_api

    track = _track(cifra_sections={
        "sections": [{"name": "Refrão", "occurrences": 1,
                      "lines": [{"text": "C", "backing_vocal": False},
                                {"text": "letra", "backing_vocal": False}]}],
        "sequence": [{"name": "Refrão", "section_index": 0, "is_repeat": False}],
        "chords": [],
    })
    captured = {}

    def fake_build_document(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(text="doc", bold_ranges=[], title_range=None)

    monkeypatch.setattr(pdf_api, "build_document", fake_build_document)
    monkeypatch.setattr(pdf_api, "render_pdf", lambda doc: b"%PDF-fake")
    db = SimpleNamespace(get=lambda model, pk: track)
    response = pdf_api.track_pdf(1, db=db)
    assert captured["tabs"] == track.tabs_text
    assert response.body == b"%PDF-fake"


def test_process_audio_persiste_tabs(monkeypatch, tmp_path):
    from app.services import audio_processor as ap

    track = _track(tabs_text=None, video_id="vid")
    commits = []
    db = SimpleNamespace(commit=lambda: commits.append(1))
    monkeypatch.setattr(ap, "storage_paths", lambda vid: {
        "raw": tmp_path / "raw.wav", "stems_out": tmp_path / "stems",
        "stems": tmp_path / "stems" / vid, "midi": tmp_path / "midi",
        "output": tmp_path / "output",
    })
    (tmp_path / "raw.wav").write_bytes(b"wav")
    monkeypatch.setattr(ap, "separate_stems", lambda *a: None)
    monkeypatch.setattr(ap, "transcribe_stems", lambda *a: {
        "tabs": "Guitarra (other)\ne|--3--|", "mxl": [], "midi": [],
    })
    monkeypatch.setattr(ap, "attach_pipeline_analyses", lambda *a: None)

    ap.process_audio(track, db)
    assert track.tabs_text == "Guitarra (other)\ne|--3--|"

    # Retranscrição vazia não apaga a tablatura boa.
    monkeypatch.setattr(ap, "transcribe_stems", lambda *a: {"tabs": ""})
    ap.process_audio(track, db)
    assert track.tabs_text == "Guitarra (other)\ne|--3--|"

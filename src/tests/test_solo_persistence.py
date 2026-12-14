"""Persistência das marcações automáticas de solo (solo_markers).

Cobre: pipeline grava solo_markers (sem apagar com detecção vazia),
Doc soma manuais + persistidas + result sem duplicar (manual vence na
posição), republicação monta o result do cache com as marcações, PDF
inclui o [Solo] persistido e o GET expõe a coluna.
"""

from types import SimpleNamespace

AUTO = [{"insertion_index": 1, "label": "[Solo]", "kind": "solo",
         "start": 42.0, "end": 58.0, "confidence": "low"}]

SECTIONS = {
    "sections": [
        {"name": "Verso", "occurrences": 1,
         "lines": [{"text": "C", "backing_vocal": False},
                   {"text": "letra", "backing_vocal": False}]},
        {"name": "Refrão", "occurrences": 1,
         "lines": [{"text": "G", "backing_vocal": False},
                   {"text": "refrão", "backing_vocal": False}]},
    ],
    "sequence": [
        {"name": "Verso", "section_index": 0, "is_repeat": False},
        {"name": "Refrão", "section_index": 1, "is_repeat": False},
    ],
    "chords": [],
}


def _track(**overrides):
    base = dict(
        id=1, title="Música", artist="Artista", video_id="vid",
        musical_key="C", execution_key=None, youtube_url=None,
        cifra_url=None, cifra_text=None, bpm=72.0,
        cifra_sections=dict(SECTIONS), tabs_text=None,
        solo_markers=list(AUTO), harmony_report=None, quality_report=None,
        upload_state=None, status=None, error_message=None,
        google_doc_url=None, google_drive_mxl_url=None, celery_task_id=None,
        capo=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_built_document_usa_solo_persistido_sem_result():
    from app.services.google_workspace import _built_document

    doc = _built_document(_track(), {})
    assert doc.text.count("[Solo]") == 1
    # Antes do Refrão (insertion_index=1).
    assert doc.text.index("[Solo]") < doc.text.index("[Refrão]")


def test_merged_nao_duplica_result_e_persistido():
    from app.services.google_workspace import _merged_solo_markers

    merged = _merged_solo_markers(_track(), {"solo_markers": list(AUTO)})
    assert merged == [{"insertion_index": 1, "label": "[Solo]"}]


def test_merged_manual_vence_persistido_na_posicao():
    from app.services.google_workspace import _merged_solo_markers

    sections = dict(SECTIONS)
    sections["solo_markers"] = [{"insertion_index": 1, "label": "[Solo guitarra]"}]
    merged = _merged_solo_markers(_track(cifra_sections=sections), {})
    assert merged == [{"insertion_index": 1, "label": "[Solo guitarra]"}]


def test_merged_sem_fontes_nao_quebra():
    from app.services.google_workspace import _merged_solo_markers

    track = _track(solo_markers=None, cifra_sections=None)
    assert _merged_solo_markers(track, {}) == []


def test_load_cached_result_traz_solo_persistido(monkeypatch, tmp_path):
    from app.worker import tasks

    monkeypatch.setattr(tasks.settings, "storage_root", str(tmp_path))
    result = tasks.load_cached_result(_track())
    assert result["solo_markers"] == AUTO


def test_pdf_inclui_solo_persistido(monkeypatch):
    from app.api import pdf as pdf_api

    captured = {}

    def fake_build_document(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(text="doc", bold_ranges=[], title_range=None)

    monkeypatch.setattr(pdf_api, "build_document", fake_build_document)
    monkeypatch.setattr(pdf_api, "render_pdf", lambda doc: b"%PDF-fake")
    db = SimpleNamespace(get=lambda model, pk: _track())
    response = pdf_api.track_pdf(1, db=db)
    assert captured["solo_markers"] == [{"insertion_index": 1, "label": "[Solo]"}]
    assert response.body == b"%PDF-fake"


def test_get_expoe_solo_markers():
    from app.api.routes import track_response
    from app.models.track import TrackStatus

    response = track_response(_track(status=TrackStatus.COMPLETED))
    assert response.solo_markers == AUTO


def test_process_audio_persiste_solo(monkeypatch, tmp_path):
    from app.services import audio_processor as ap

    track = _track(solo_markers=None, video_id="vid")
    db = SimpleNamespace(commit=lambda: None)
    monkeypatch.setattr(ap, "storage_paths", lambda vid: {
        "raw": tmp_path / "raw.wav", "stems_out": tmp_path / "stems",
        "stems": tmp_path / "stems" / vid, "midi": tmp_path / "midi",
        "output": tmp_path / "output",
    })
    (tmp_path / "raw.wav").write_bytes(b"wav")
    monkeypatch.setattr(ap, "separate_stems", lambda *a: None)
    monkeypatch.setattr(ap, "transcribe_stems", lambda *a: {"tabs": "x"})

    def attach(track_, result, paths):
        result["solo_markers"] = list(AUTO)

    monkeypatch.setattr(ap, "attach_pipeline_analyses", attach)
    ap.process_audio(track, db)
    assert track.solo_markers == AUTO

    # Detecção vazia/falha não apaga as marcações boas.
    monkeypatch.setattr(
        ap, "attach_pipeline_analyses",
        lambda t, r, p: r.update(solo_markers=[]),
    )
    ap.process_audio(track, db)
    assert track.solo_markers == AUTO

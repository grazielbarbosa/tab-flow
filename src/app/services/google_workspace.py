"""Integração com Google Docs/Drive com publicação idempotente (issue #10).

O retry do Celery repete o pipeline inteiro; sem estado parcial, cada
tentativa criaria um Google Doc novo e reenviaria os .mxl. Para evitar:

- o ``document_id`` é persistido em ``Track.upload_state`` (e a URL em
  ``google_doc_url``) imediatamente após a criação do Doc;
- a inserção do conteúdo é marcada (``doc_content_inserted``) e, antes de
  inserir, o conteúdo atual do Doc é conferido — se o texto já estiver lá
  (falha entre inserir e persistir a flag), não duplica;
- cada upload .mxl concluído é persistido (nome -> id/URL) e pulado no
  retry; ``google_drive_mxl_url`` continua sendo a lista JSON de URLs,
  atualizada a cada upload, para compatibilidade com registros antigos.

Registros antigos (sem ``upload_state``) são aproveitados: o document_id é
extraído de ``google_doc_url`` e a lista antiga de URLs é mantida.

Regeneração após edição manual das seções (issue #18): quando
``upload_state["doc_regeneration_pending"]`` está ligado, o corpo do Doc
existente é **substituído** (``deleteContentRange`` + inserção do texto
novo com formatação, no mesmo ``batchUpdate``) em vez de anexado, e a
flag é limpa. Marcações de solo editadas em
``cifra_sections["solo_markers"]`` são somadas às automáticas — as do
``result["solo_markers"]`` e as persistidas em ``Track.solo_markers``
(republicação/regeneração sem reprocessar o áudio); em conflito na
mesma posição da sequência, a manual vence.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from app.core.config import settings
from app.models.track import TrackStatus
from app.services.doc_builder import build_document

if TYPE_CHECKING:  # pragma: no cover
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import Flow
    from sqlalchemy.orm import Session

    from app.models.track import Track

# Escopos mínimos: documents (criar/editar os Docs gerados) e drive.file
# (só arquivos criados pelo app — upload dos .mxl). Nada de drive completo.
SCOPES = [
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/drive.file",
]
DOC_URL_PATTERN = re.compile(r"docs\.google\.com/document/d/([^/]+)")


def _save_credentials(credentials: "Credentials") -> Path:
    """Grava o token com permissão 600, diretório 700 e escrita atômica.

    O arquivo contém refresh_token: nunca logar seu conteúdo. A escrita vai
    para um temporário no mesmo diretório e é renomeada (os.replace), para
    um crash no meio não deixar token truncado.
    """
    path = Path(settings.google_credentials_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".google-credentials-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            tmp.write(credentials.to_json())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path


def google_auth_status() -> dict[str, Any]:
    """Estado da autenticação sem expor token nem caminho completo."""
    path = Path(settings.google_credentials_file)
    if not path.exists():
        return {"authenticated": False, "reason": "sem token salvo"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"authenticated": False, "reason": "arquivo de token ilegível"}
    return {
        "authenticated": bool(data.get("refresh_token") or data.get("token")),
        "has_refresh_token": bool(data.get("refresh_token")),
        "scopes": data.get("scopes") or SCOPES,
        "expiry": data.get("expiry"),
    }


def disconnect_google(revoke: bool = True) -> dict[str, Any]:
    """Revoga o token no Google (best-effort) e apaga o arquivo local."""
    path = Path(settings.google_credentials_file)
    revoked = False
    if revoke and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            token = data.get("refresh_token") or data.get("token")
            if token:
                request = urllib.request.Request(
                    "https://oauth2.googleapis.com/revoke",
                    data=urllib.parse.urlencode({"token": token}).encode(),
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    revoked = response.status == 200
        except Exception:
            revoked = False  # apagar local continua valendo
    removed = path.exists()
    path.unlink(missing_ok=True)
    return {"disconnected": True, "revoked_remotely": revoked, "token_removed": removed}


def build_oauth_flow(state: str | None = None) -> "Flow":
    from google_auth_oauthlib.flow import Flow

    flow = Flow.from_client_secrets_file(settings.google_client_secrets_file, SCOPES, state=state)
    flow.redirect_uri = settings.google_redirect_uri
    return flow


def exchange_google_code(code: str, state: str | None = None) -> "Credentials":
    flow = build_oauth_flow(state)
    flow.fetch_token(code=code)
    credentials = flow.credentials
    _save_credentials(credentials)
    return credentials


def get_google_credentials() -> "Credentials":
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    credentials_path = Path(settings.google_credentials_file)
    credentials = (
        Credentials.from_authorized_user_file(str(credentials_path), SCOPES)
        if credentials_path.exists()
        else None
    )
    if credentials and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
        _save_credentials(credentials)
    if not credentials or not credentials.valid:
        raise RuntimeError("Google credentials are not configured")
    return credentials


def _upload_state(track: "Track") -> dict[str, Any]:
    """Estado parcial da publicação, semeado a partir de registros antigos."""
    state = dict(track.upload_state or {})
    state.setdefault("mxl_uploads", {})
    state.setdefault("doc_content_inserted", False)
    if not state.get("document_id") and track.google_doc_url:
        match = DOC_URL_PATTERN.search(track.google_doc_url)
        if match:
            state["document_id"] = match.group(1)
    return state


def _persist(track: "Track", db: "Session", state: dict[str, Any]) -> None:
    """Grava o estado parcial e mantém os campos legados em sincronia."""
    track.upload_state = state
    if state.get("document_id"):
        track.google_doc_url = (
            f"https://docs.google.com/document/d/{state['document_id']}/edit"
        )
    urls = [
        entry["url"]
        for entry in state.get("mxl_uploads", {}).values()
        if isinstance(entry, dict) and entry.get("url")
    ]
    if urls:
        track.google_drive_mxl_url = json.dumps(urls)
    db.commit()


def _normalize_markers(markers: Any) -> list[dict[str, Any]]:
    """Normaliza solo_markers (dict/lista de dicts/tuplas) p/ lista de dicts."""
    if not markers:
        return []
    items = markers.items() if isinstance(markers, dict) else markers
    normalized: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            index = item.get("insertion_index", 0)
            label = item.get("label") or "[Solo]"
        else:
            index, label = item
            if isinstance(label, (list, tuple)):
                normalized.extend(
                    {"insertion_index": int(index), "label": str(one)}
                    for one in label
                )
                continue
        normalized.append({"insertion_index": int(index), "label": str(label)})
    return normalized


def _merged_solo_markers(track: "Track", result: dict) -> list[dict[str, Any]]:
    """Marcações manuais + automáticas (result e persistidas).

    Fontes automáticas: ``result["solo_markers"]`` (pipeline recém-rodado)
    e ``track.solo_markers`` (persistidas, p/ republicação/regeneração).
    Em conflito na mesma posição da sequência, a manual vence: as
    automáticas daquela posição são descartadas. Duplicatas exatas
    (mesma posição e rótulo) — ex.: a mesma marcação no result e na
    coluna — entram uma vez só.
    """
    manual = _normalize_markers((track.cifra_sections or {}).get("solo_markers"))
    manual_positions = {marker["insertion_index"] for marker in manual}
    automatic = [
        marker
        for marker in _normalize_markers(result.get("solo_markers"))
        + _normalize_markers(getattr(track, "solo_markers", None))
        if marker["insertion_index"] not in manual_positions
    ]
    merged: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for marker in manual + automatic:
        key = (marker["insertion_index"], marker["label"])
        if key not in seen:
            seen.add(key)
            merged.append(marker)
    merged.sort(key=lambda marker: marker["insertion_index"])
    return merged


def _built_document(track: "Track", result: dict):
    return build_document(
        artist=track.artist,
        title=track.title or track.video_id,
        # Seções já transpostas p/ o tom de execução (#15): o cabeçalho
        # acompanha; sem tom de execução, vale o original.
        musical_key=getattr(track, "execution_key", None) or track.musical_key,
        youtube_url=track.youtube_url,
        bpm=track.bpm,
        cifra_sections=track.cifra_sections,
        # result sem tabs (republicação/regeneração): usa a persistida.
        tabs=result.get("tabs") or getattr(track, "tabs_text", None),
        solo_markers=_merged_solo_markers(track, result),
    )


def _existing_document_text(docs: Any, document_id: str) -> str:
    document = docs.documents().get(documentId=document_id).execute()
    parts: list[str] = []
    for element in document.get("body", {}).get("content", []):
        for run in element.get("paragraph", {}).get("elements", []):
            content = run.get("textRun", {}).get("content")
            if content:
                parts.append(content)
    return "".join(parts)


def _document_end_index(docs: Any, document_id: str) -> int:
    """Maior endIndex do corpo (índices do Docs API são 1-based).

    O último caractere é a quebra de linha final do segmento, que não
    pode ser apagada; quem substitui apaga até ``end_index - 1``.
    """
    document = docs.documents().get(documentId=document_id).execute()
    end_index = 1
    for element in document.get("body", {}).get("content", []):
        if isinstance(element, dict) and isinstance(element.get("endIndex"), int):
            end_index = max(end_index, element["endIndex"])
    return end_index


def _formatting_requests(built: Any, text: str) -> list[dict]:
    """Fonte monoespaçada no texto todo + negrito em título/acordes."""
    requests: list[dict] = [
        {
            "updateTextStyle": {
                "range": {"startIndex": 1, "endIndex": 1 + len(text)},
                "textStyle": {"weightedFontFamily": {"fontFamily": built.font_family}},
                "fields": "weightedFontFamily",
            }
        }
    ]
    bold_ranges = list(built.bold_ranges)
    if built.title_range:
        bold_ranges.append(built.title_range)
    for bold in bold_ranges:
        if bold.end > len(text):
            continue  # intervalo além do texto inserido (defensivo)
        requests.append(
            {
                "updateTextStyle": {
                    "range": {"startIndex": 1 + bold.start, "endIndex": 1 + bold.end},
                    "textStyle": {"bold": True},
                    "fields": "bold",
                }
            }
        )
    return requests


def _replace_document_content(
    track: "Track", result: dict, db: "Session", docs: Any, state: dict, document_id: str
) -> None:
    """Substitui o corpo do Doc pelo texto atual (issue #18).

    Idempotente entre retries: se o Doc já contém exatamente o texto
    novo (falha entre o batchUpdate e persistir a flag), só limpa a
    pendência. Apagar + inserir + formatar vão num único batchUpdate.
    """
    built = _built_document(track, result)
    document_text = built.text
    existing = _existing_document_text(docs, document_id)
    if existing.strip() != document_text.strip():
        # A quebra final do segmento sobrevive ao delete; inserir sem a
        # quebra final do texto novo evita uma linha em branco extra.
        insert_text = document_text[:-1] if document_text.endswith("\n") else document_text
        requests: list[dict] = []
        end_index = _document_end_index(docs, document_id)
        if end_index > 2:  # há conteúdo além da quebra final
            requests.append(
                {
                    "deleteContentRange": {
                        "range": {"startIndex": 1, "endIndex": end_index - 1}
                    }
                }
            )
        requests.append(
            {"insertText": {"location": {"index": 1}, "text": insert_text}}
        )
        requests.extend(_formatting_requests(built, insert_text))
        docs.documents().batchUpdate(
            documentId=document_id, body={"requests": requests}
        ).execute()
    state["doc_regeneration_pending"] = False
    state["doc_content_inserted"] = True
    _persist(track, db, state)


def _ensure_document(track: "Track", result: dict, db: "Session", docs: Any, state: dict) -> str:
    document_id = state.get("document_id")
    if not document_id:
        document = docs.documents().create(
            body={"title": f"{track.artist} - {track.title}" if track.artist and track.title else (track.title or track.video_id)}
        ).execute()
        document_id = document["documentId"]
        state["document_id"] = document_id
        state["doc_content_inserted"] = False
        _persist(track, db, state)  # antes de qualquer outra chamada externa

    if state.get("doc_regeneration_pending"):
        # Edição manual das seções (#18): substituir, nunca anexar.
        _replace_document_content(track, result, db, docs, state, document_id)
        return document_id

    if not state.get("doc_content_inserted"):
        built = _built_document(track, result)
        document_text = built.text
        # Falha entre inserir e persistir a flag: o texto já está no Doc.
        if document_text.strip() and document_text.strip() in _existing_document_text(
            docs, document_id
        ):
            state["doc_content_inserted"] = True
            _persist(track, db, state)
        else:
            requests: list[dict] = [
                {"insertText": {"endOfSegmentLocation": {}, "text": document_text}}
            ]
            requests.extend(_formatting_requests(built, document_text))
            docs.documents().batchUpdate(
                documentId=document_id, body={"requests": requests}
            ).execute()
            state["doc_content_inserted"] = True
            _persist(track, db, state)
    return document_id


def _upload_mxl_files(
    track: "Track",
    result: dict,
    db: "Session",
    drive: Any,
    state: dict,
    media_upload_factory: Callable[[str], Any],
) -> None:
    uploads: dict[str, Any] = state.setdefault("mxl_uploads", {})
    for mxl_path in result.get("mxl", []):
        if mxl_path.name in uploads:
            continue  # já enviado numa tentativa anterior
        uploaded = (
            drive.files()
            .create(
                body={"name": mxl_path.name},
                media_body=media_upload_factory(str(mxl_path)),
                fields="id,webViewLink",
            )
            .execute()
        )
        uploads[mxl_path.name] = {
            "id": uploaded.get("id"),
            "url": uploaded.get("webViewLink"),
        }
        _persist(track, db, state)  # cada upload persistido na hora


def upload_results(
    track: "Track",
    result: dict,
    db: "Session",
    docs: Any | None = None,
    drive: Any | None = None,
    media_upload_factory: Callable[[str], Any] | None = None,
) -> None:
    """Publica Doc + .mxl de forma idempotente entre retries.

    ``docs``/``drive``/``media_upload_factory`` são injetáveis para teste;
    em produção são construídos a partir das credenciais OAuth.
    """
    if docs is None or drive is None or media_upload_factory is None:
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload

        credentials = get_google_credentials()
        docs = docs or build("docs", "v1", credentials=credentials)
        drive = drive or build("drive", "v3", credentials=credentials)
        media_upload_factory = media_upload_factory or (
            lambda path: MediaFileUpload(
                path, mimetype="application/vnd.recordare.musicxml"
            )
        )

    track.status = TrackStatus.UPLOADING
    db.commit()
    state = _upload_state(track)
    _ensure_document(track, result, db, docs, state)
    _upload_mxl_files(track, result, db, drive, state, media_upload_factory)
    _persist(track, db, state)

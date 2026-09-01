from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google_auth_oauthlib.flow import Flow
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.track import Track, TrackStatus

SCOPES = [
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/drive.file",
]


def build_oauth_flow(state: str | None = None) -> Flow:
    flow = Flow.from_client_secrets_file(settings.google_client_secrets_file, SCOPES, state=state)
    flow.redirect_uri = settings.google_redirect_uri
    return flow


def exchange_google_code(code: str, state: str | None = None) -> Credentials:
    flow = build_oauth_flow(state)
    flow.fetch_token(code=code)
    credentials = flow.credentials
    credentials_path = Path(settings.google_credentials_file)
    credentials_path.parent.mkdir(parents=True, exist_ok=True)
    credentials_path.write_text(credentials.to_json(), encoding="utf-8")
    return credentials


def get_google_credentials() -> Credentials:
    credentials_path = Path(settings.google_credentials_file)
    credentials = Credentials.from_authorized_user_file(str(credentials_path), SCOPES) if credentials_path.exists() else None
    if credentials and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
        credentials_path.write_text(credentials.to_json(), encoding="utf-8")
    if not credentials or not credentials.valid:
        flow = InstalledAppFlow.from_client_secrets_file(settings.google_client_secrets_file, SCOPES)
        credentials = flow.run_local_server(port=0)
        credentials_path.parent.mkdir(parents=True, exist_ok=True)
        credentials_path.write_text(credentials.to_json(), encoding="utf-8")
    return credentials


def upload_results(track: Track, result: dict, db: Session) -> None:
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    track.status = TrackStatus.UPLOADING
    db.commit()
    credentials = get_google_credentials()
    docs = build("docs", "v1", credentials=credentials)
    document = docs.documents().create(body={"title": track.title or track.video_id}).execute()
    document_id = document["documentId"]
    tabs = result.get("tabs", "")
    docs.documents().batchUpdate(
        documentId=document_id,
        body={
            "requests": [
                {"insertText": {"endOfSegmentLocation": {}, "text": f"{track.title or track.video_id}\nBPM: {track.bpm or 'Unknown'}\n{tabs}\n"}},
                {"updateTextStyle": {"range": {"startIndex": 1, "endIndex": len(tabs) + len(track.title or track.video_id) + 15}, "textStyle": {"weightedFontFamily": {"fontFamily": "Courier New"}}, "fields": "weightedFontFamily"}},
            ]
        },
    ).execute()

    drive = build("drive", "v3", credentials=credentials)
    drive_url = None
    for mxl_path in result["mxl"]:
        uploaded = drive.files().create(body={"name": mxl_path.name}, media_body=MediaFileUpload(str(mxl_path), mimetype="application/vnd.recordare.musicxml"), fields="id,webViewLink").execute()
        drive_url = uploaded.get("webViewLink")
    track.google_doc_url = f"https://docs.google.com/document/d/{document_id}/edit"
    track.google_drive_mxl_url = drive_url
    db.commit()

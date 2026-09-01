# Software Design Document (SDD) & Implementation Spec
# Project: Automated MIR Pipeline & Google Workspace Sync

## 1. System Architecture Overview
A microservices-based Python application tailored for high-fidelity Music Information Retrieval (MIR). The system ingests YouTube URLs, extracts audio, isolates instrumental stems using Meta's Demucs, performs neural pitch-to-MIDI transcription via Basic Pitch, and synchronizes the generated Sheet Music (MusicXML) and ASCII Tabs to Google Docs/Drive via OAuth2.
Deployment Target: Oracle Cloud Infrastructure (OCI) ARM Ampere A1 (Dockerized).

## 2. Technology Stack & Exact Dependencies
- **Backend API:** `fastapi`, `uvicorn[standard]`
- **Worker Service:** `celery`, `redis` (Message Broker)
- **Database ORM:** `sqlalchemy`, `alembic` (SQLite engine)
- **Audio Processing:**
  - `yt-dlp` (Audio extraction)
  - `demucs` (Stem separation - Meta HTDemucs)
  - `librosa` (BPM & DSP analysis)
  - `basic-pitch` (Neural Audio-to-MIDI)
  - `music21` (MIDI to MusicXML structure formatting)
- **Google Integration:** `google-api-python-client`, `google-auth-oauthlib`, `google-auth-httplib2`

## 3. Containerization (Docker Compose)
The application must run in a unified docker-compose environment with three services:
1. `api`: FastAPI application running on port 8000.
2. `worker`: Celery worker instance processing the audio queues.
3. `redis`: Redis alpine image for task brokering.
*Constraint:* The `Dockerfile` must install OS-level dependencies required for audio processing: `ffmpeg` and `libsndfile1`.

## 4. Database Schema (SQLAlchemy Models)
Create a `Track` model with the following fields:
- `id`: Integer, Primary Key
- `youtube_url`: String, Unique, Indexed
- `video_id`: String, Not Null
- `title`: String, Nullable
- `status`: Enum ('PENDING', 'DOWNLOADING', 'SEPARATING', 'TRANSCRIBING', 'UPLOADING', 'COMPLETED', 'FAILED')
- `bpm`: Float, Nullable
- `chords_data`: JSON, Nullable
- `current_attempt`: Integer, Default 0
- `error_message`: String, Nullable
- `google_doc_url`: String, Nullable
- `google_drive_mxl_url`: String, Nullable
- `created_at`: DateTime, Default func.now()
- `updated_at`: DateTime, Default func.now(), onupdate func.now()

## 5. API Endpoints (FastAPI)
- `POST /api/tracks`: Accepts `{"url": "https://youtube..."}`. Checks if URL exists. If new, creates DB record, enqueues Celery task `process_track_pipeline(track_id)`, and returns HTTP 202 with `track_id`.
- `GET /api/tracks/{id}`: Returns current status, step, and generated Google Workspace URLs.
- `GET /api/auth/google`: Initiates OAuth2 flow.
- `GET /api/auth/google/callback`: Handles OAuth2 callback and stores user credentials locally.

## 6. Celery Worker Pipeline (The Core Logic)
The Celery task `process_track_pipeline(track_id)` must execute sequentially. Implement an exponential backoff retry mechanism (max 5 retries) for the `yt-dlp` and Google API steps.

**Step 1: Ingestion**
- Execute `yt-dlp` via Python subprocess to download audio as `/storage/raw/{video_id}.wav`.
- Update DB status to `DOWNLOADING`.

**Step 2: Stem Separation**
- Update DB status to `SEPARATING`.
- Execute Demucs CLI: `python -m demucs.separate -n htdemucs /storage/raw/{video_id}.wav -o /storage/stems/`
- Expected outputs: `bass.wav`, `vocals.wav`, `drums.wav`, `other.wav`.

**Step 3: Analysis & Transcription**
- Update DB status to `TRANSCRIBING`.
- Run `librosa.beat.beat_track` on `raw.wav` to get BPM.
- Execute Basic Pitch CLI on `bass.wav` and `other.wav`: `basic-pitch /storage/midi/ /storage/stems/{video_id}/bass.wav`
- Use `music21` to parse the resulting `.mid` files, apply the detected BPM for tempo quantization, and export as `.mxl` (MusicXML).
- Generate Mono-spaced ASCII Tabs from MIDI pitch data for guitar and bass.

**Step 4: Google Workspace Integration**
- Update DB status to `UPLOADING`.
- Required Scopes: `https://www.googleapis.com/auth/documents`, `https://www.googleapis.com/auth/drive.file`.
- Create a new Google Doc via Docs API. Insert Title, BPM, and format the ASCII Tabs using `Courier New` font.
- Upload the `.mxl` files to Google Drive via Drive API v3.
- Update DB status to `COMPLETED` and save document URLs.

## 7. Directory Structure
Ensure the implementation follows this structure:
```text
.
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
├── app/
│   ├── main.py
│   ├── core/
│   │   ├── config.py (Pydantic BaseSettings)
│   │   └── database.py (SQLAlchemy session maker)
│   ├── models/
│   │   └── track.py
│   ├── api/
│   │   └── routes.py
│   ├── services/
│   │   ├── audio_processor.py (Subprocess wrappers for Demucs/BasicPitch)
│   │   └── google_workspace.py (OAuth2 and Docs/Drive API)
│   └── worker/
│       ├── celery_app.py
│       └── tasks.py
└── storage/ (Volume mounted)
    ├── raw/
    ├── stems/
    └── output/
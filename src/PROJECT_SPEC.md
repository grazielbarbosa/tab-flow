# TabFlow — Especificação do produto e da arquitetura

> Decisão registrada em 2026-12-14 (issue #1): fundir os dois recortes do
> projeto — **cifra deduplicada** (originária do protótipo Next.js) e
> **transcrição de áudio** (pipeline Python já existente neste repositório) —
> em um único produto, com o Python como base.

## 1. Problema e produto

Preparar o material de uma música para tocar/estudar exige hoje juntar
manualmente cifra, estrutura da música e solos. O TabFlow automatiza isso:

- **Entradas:** URL da cifra no Cifras.club + URL do vídeo no YouTube.
- **Saída:** um Google Doc por música, titulado `Artista - Música`, com:
  - cabeçalho com artista, música e link do YouTube;
  - cifra em fonte monoespaçada (Roboto Mono), acordes alinhados sobre a
    letra e em negrito;
  - **seções sem repetição:** trechos idênticos (mesmos acordes e letra)
    aparecem uma única vez; as repetições viram apenas a marcação, por
    exemplo `[Refrão]`;
  - linhas inteiras entre parênteses tratadas como contracanto/backing vocal;
  - **solos instrumentais** detectados pelo áudio e inseridos na posição
    certa da sequência, com tablatura;
  - nenhum timestamp no documento.
- Arquivos MusicXML (`.mxl`) da transcrição são enviados ao Google Drive e
  linkados a partir do registro da música.

Uso pessoal/local, sem login nem multiusuário por ora.

## 2. Arquitetura

```
Cifras.club ──► scraper ──► parser/dedup ──┐
                                           ├──► alinhamento ──► Google Doc
YouTube ──► yt-dlp ──► Demucs (stems) ─────┤        │
                       librosa (BPM)       │        └──► Drive (.mxl)
                       Basic Pitch (MIDI) ─┘
                       music21 (MusicXML/tabs)
```

- **API (FastAPI):** recebe as URLs, valida/canonicaliza, deduplica por
  música, cria o registro e enfileira o processamento. Nunca processa áudio
  nem chama o Google dentro do request HTTP.
- **Worker (Celery + Redis):** executa o pipeline em etapas, com retry e
  backoff para falhas transitórias (download e APIs do Google).
- **Banco (SQLite via SQLAlchemy):** estado da música e artefatos gerados.
- **Google Workspace (OAuth2):** Docs para o documento final, Drive para os
  `.mxl`. Escopos: `documents` e `drive.file`.

### Decisões

- **Sem API paga de áudio por ora.** A detecção de solo deve usar o stem de
  vocal do Demucs (intervalos longos sem voz = candidatos a solo). A API
  Music AI/Moises, cogitada no protótipo Next.js, só volta à mesa se a
  qualidade local não bastar.
- **Repetição é detectada pelo conteúdo** (acordes + letra), ignorando as
  tags do site. O nome da seção usa a tag mais frequente entre as
  ocorrências; sem tag, `Refrão`, `Refrão 2`, `Estrofe N`.
- **Idempotência por etapa:** retry não pode duplicar Google Doc nem uploads
  (issue #10).

## 3. Pipeline e estados

Estados da música (`TrackStatus`): `PENDING → DOWNLOADING → SEPARATING →
TRANSCRIBING → UPLOADING → COMPLETED | FAILED`.

| Etapa | O que faz | Estado |
|---|---|---|
| Ingestão da cifra | scraping do Cifras.club, extração de artista/título/tom/corpo | planejado (#3) |
| Parser/dedup | seções deduplicadas, nomeação, backing vocal | planejado (#4) |
| Download | yt-dlp extrai o áudio do YouTube para `storage/raw/{video_id}.wav` | implementado |
| Separação | Demucs HTDemucs gera `bass/vocals/drums/other.wav` | implementado |
| Análise/transcrição | librosa (BPM), Basic Pitch nos stems `bass`/`other` → MIDI, music21 → MusicXML e tablatura | implementado (tab simplificada, #7) |
| Detecção de solo | intervalos sem voz no stem vocal alinhados às seções | planejado (#8) |
| Publicação | Google Doc estruturado + upload dos `.mxl` | parcial (#9) |

Artefatos intermediários ficam em cache em disco (`storage/`) para não
reprocessar nem repetir chamadas externas.

## 4. Modelo de dados

`Track` (atual): `id`, `youtube_url` (única), `video_id`, `title`, `status`,
`bpm`, `chords_data` (JSON), `current_attempt`, `error_message`,
`google_doc_url`, `google_drive_mxl_url` (JSON com as URLs), timestamps.

A fusão adiciona (issue #5): URL da cifra, artista, tom e as seções
deduplicadas em JSON, além do estado das etapas de cifra.

## 5. API

- `POST /api/tracks` — cria a música e enfileira o pipeline (202). Hoje
  aceita `{ "url": "<youtube>" }`; passa a aceitar as duas URLs (#5).
- `GET /api/tracks/{id}` — estado, etapa, BPM e URLs geradas.
- `GET /api/auth/google` e `GET /api/auth/google/callback` — OAuth2 com
  `state` validado em sessão assinada.

## 6. Stack e implantação

- Python 3.11, FastAPI/uvicorn, Celery + Redis, SQLAlchemy/Alembic (SQLite).
- Áudio: yt-dlp, Demucs, librosa, Basic Pitch, music21; `ffmpeg` e
  `libsndfile1` no sistema.
- Google: `google-api-python-client`, `google-auth-oauthlib`.
- Docker Compose com três serviços (`api`, `worker`, `redis`), alvo de
  implantação em OCI ARM Ampere A1. Credenciais fora da imagem, via
  secrets/`.env` (nunca versionadas).

## 7. Fora de escopo (por ora)

- Login/multiusuário e hospedagem pública.
- API paga Music AI/Moises (ver Decisões).
- Edição manual da cifra dentro do app; o documento final é o Google Doc.

## 8. Histórico

Este documento substitui a spec anterior, que descrevia apenas o pipeline de
áudio (MIR → MusicXML/tabs → Google). O protótipo Next.js de cifra
deduplicada não foi migrado como código: suas regras de negócio (dedup,
nomeação de seções, backing vocal, formato do Doc) foram incorporadas a esta
spec e serão implementadas em Python nas issues #3, #4 e #9.

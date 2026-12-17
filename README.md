# TabFlow

Transforma uma música em material pronto para tocar: a partir da **URL da
cifra no Cifras.club** e da **URL do vídeo no YouTube**, gera um **Google
Doc** com a cifra mapeada em seções **sem trechos repetidos** (repetições
viram marcações como `[Refrão]`), acordes alinhados e em negrito, e os
**solos instrumentais detectados pelo áudio** inseridos na posição certa da
sequência, com tablatura. Os arquivos MusicXML da transcrição vão para o
Google Drive.

A especificação completa — problema, arquitetura, pipeline e decisões — está
em [`src/PROJECT_SPEC.md`](src/PROJECT_SPEC.md). O andamento fica nas
[issues](../../issues): o épico é a #1.

## Como funciona

1. Você informa as URLs da cifra e do YouTube.
2. A cifra é extraída e deduplicada por seções.
3. O áudio é baixado (yt-dlp), separado em stems (Demucs), analisado
   (librosa/BPM) e transcrito (Basic Pitch → MIDI → music21/MusicXML).
4. Os solos são detectados pelo stem de vocal e alinhados às seções.
5. O Google Doc estruturado é criado e os `.mxl` são enviados ao Drive.

> Estado atual: o pipeline de áudio e a publicação básica no Google já
> existem; scraper/parser da cifra, detecção de solo, tablatura real e o Doc
> estruturado estão nas issues #3–#9.

## Stack

Python 3.11 · FastAPI · Celery + Redis · SQLAlchemy/SQLite · yt-dlp ·
Demucs · librosa · Basic Pitch · music21 · Google Docs/Drive API · Docker
Compose.

## Como rodar

Pré-requisitos: Docker com o engine Linux em execução e um projeto no Google
Cloud com as APIs Docs/Drive habilitadas e credenciais OAuth
(`client_secret.json`).

```bash
cd src
cp .env.example .env        # ajuste SESSION_SECRET e demais variáveis
# coloque o client_secret.json em src/ (nunca versione esse arquivo)
docker compose up --build
```

A API sobe em `http://localhost:8000`. Primeiro autorize o Google em
`GET /api/auth/google` e siga a URL retornada. Depois:

```bash
# criar uma música (formato atual: só YouTube; as duas URLs vêm na issue #5)
curl -X POST http://localhost:8000/api/tracks \
  -H 'Content-Type: application/json' \
  -d '{"url": "https://www.youtube.com/watch?v=VIDEO_ID"}'

# acompanhar o processamento
curl http://localhost:8000/api/tracks/1
```

Sem Docker, a partir de `src/`: `pip install -r requirements.txt`, suba um
Redis local e rode `uvicorn app.main:app --port 8000` e
`celery -A app.worker.celery_app.celery_app worker --loglevel=info` em
terminais separados (requer `ffmpeg` instalado).

## Variáveis de ambiente

Definidas em `src/app/core/config.py`; o Compose já fixa banco, Redis,
armazenamento e caminhos OAuth. As principais:

| Variável | Padrão | Uso |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./storage/tabflow.db` | banco |
| `REDIS_URL` | `redis://localhost:6379/0` | broker/backend Celery |
| `STORAGE_ROOT` | `./storage` | áudios, stems, MIDI, saídas |
| `GOOGLE_CLIENT_SECRETS_FILE` | `client_secret.json` | credenciais OAuth do app |
| `GOOGLE_CREDENTIALS_FILE` | `./storage/google_credentials.json` | token do usuário |
| `GOOGLE_REDIRECT_URI` | `http://localhost:8000/api/auth/google/callback` | callback OAuth |
| `SESSION_SECRET` | — (obrigatória; aleatória, ≥ 32 caracteres, senão não sobe) | assinatura da sessão |
| `SESSION_HTTPS_ONLY` | `false` | `true` em produção com HTTPS |
| `SUBPROCESS_TIMEOUT_SECONDS` | `3600` | timeout de yt-dlp/Demucs/Basic Pitch |

Nunca versione `.env`, `client_secret.json` nem o arquivo de credenciais.

## Desenvolvimento

- Uma issue por vez, branch própria e PR para a `main`.
- Validação mínima: `python -m compileall -q app` e `pytest` a partir de
  `src/`; `docker compose config` para a infraestrutura.
- Convenções e riscos conhecidos: [`AGENTS.md`](AGENTS.md).

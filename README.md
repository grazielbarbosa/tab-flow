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

1. Você informa a URL da cifra no Cifra Club **ou** cola o texto da
   cifra, e/ou a URL do vídeo no YouTube (ao menos uma entrada).
2. A cifra é extraída/lida e deduplicada por seções.
3. O áudio é baixado (yt-dlp), separado em stems (Demucs), analisado
   (librosa/BPM) e transcrito (Basic Pitch → MIDI → music21/MusicXML).
4. Os solos são detectados pelo stem de vocal e alinhados às seções.
5. O Google Doc estruturado é criado e os `.mxl` são enviados ao Drive.

> Estado atual: scraper/parser da cifra (com alternativa de texto
> colado), pipeline de áudio, detecção de solo, tablatura simplificada,
> Doc estruturado, PDF, biblioteca e setlists já existem. O que falta é
> validação com música real e calibração pelo ouvido (issue #6, que
> destrava #8/#19/#24), autenticação antes de expor (#64), supply
> chain/infra (#66), endurecimento do repositório (#73), alinhamento de
> premissas (#74), estudo de publicação na Cloudflare (#75) e deploy
> (#25). Detalhe na seção 8 da Spec.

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
# criar uma música: cifra_url ou cifra_text (colado) e/ou youtube_url
curl -X POST http://localhost:8000/api/tracks \
  -H 'Content-Type: application/json' \
  -d '{"cifra_url": "https://www.cifraclub.com.br/artista/musica/", "youtube_url": "https://www.youtube.com/watch?v=VIDEO_ID"}'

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
| `RATE_LIMIT_WINDOW_SECONDS` / `RATE_LIMIT_MUTATING_PER_WINDOW` / `RATE_LIMIT_EXPENSIVE_PER_WINDOW` | `60` / `60` / `10` | rate limit por IP (issue #65) |
| `MAX_ACTIVE_JOBS` | `20` | cota de músicas ativas/pendentes |
| `MAX_VIDEO_DURATION_SECONDS` / `MAX_VIDEO_FILESIZE_MB` | `1800` / `500` | tetos do yt-dlp |

Nunca versione `.env`, `client_secret.json` nem o arquivo de credenciais.

## Desenvolvimento

- Uma issue por PR, branch própria e PR para a `main`; merge é do dono.
- Validação mínima: `python -m compileall -q app` e `pytest` a partir de
  `src/` (deps leves em `requirements-dev.txt`); `docker compose config`
  para a infraestrutura. O CI roda compileall + pytest em push/PR.
- Processo, convenções e riscos conhecidos: [`AGENTS.md`](AGENTS.md);
  histórico de mudanças em [`docs/changes/`](docs/changes/).

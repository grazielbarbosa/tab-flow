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
| Ingestão da cifra | scraping do Cifra Club, extração de artista/título/tom/corpo | implementado (#3); 403 é final e a alternativa é colar o texto |
| Parser/dedup | seções deduplicadas, nomeação, backing vocal | implementado (#4) |
| Download | yt-dlp extrai o áudio do YouTube para `storage/raw/{video_id}.wav` | implementado |
| Separação | Demucs HTDemucs gera `bass/vocals/drums/other.wav` | implementado |
| Análise/transcrição | librosa (BPM), Basic Pitch nos stems `bass`/`other` → MIDI, music21 → MusicXML e tablatura | implementado (tab simplificada, #7) |
| Detecção de solo | intervalos sem voz no stem vocal alinhados às seções | implementado (#8); calibração de limiares depende de validação de ouvido (#6) |
| Publicação | Google Doc estruturado + upload dos `.mxl`; PDF local | implementado (#9/#21); publicação real depende de credenciais OAuth do usuário |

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
  Python 3.11 é requisito do pipeline de áudio: o Basic Pitch 0.4 exige
  `tensorflow<2.15.1` em Linux, sem wheels para Python 3.12 — em 3.12 o
  `pip install -r requirements.txt` não resolve (validado em 2026-12-17,
  issue #6). Não subir a versão do Python sem revalidar o Basic Pitch.
- Áudio: yt-dlp, Demucs, librosa, Basic Pitch, music21; `ffmpeg` e
  `libsndfile1` no sistema.
- Google: `google-api-python-client`, `google-auth-oauthlib`.
- Docker Compose com três serviços (`api`, `worker`, `redis`), alvo de
  implantação em OCI ARM Ampere A1. Credenciais fora da imagem, via
  secrets/`.env` (nunca versionadas).

## 7. Segurança

Revisão OWASP em 2026-12-17. Estado e regras permanentes:

- **Sem autenticação por ora:** a API cria/cancela/reprocessa/edita/apaga
  e revoga o Google sem login. Por isso o Compose local publica a porta
  só em `127.0.0.1:8000` e a API **não deve ser exposta** (rede local ou
  internet) antes de autenticação/proteção obrigatória — decisão
  registrada em issue própria, ligada ao deploy OCI (#25), junto com
  CSRF/TrustedHost. Rate limiting/cotas, pinagem de dependências,
  container não-root, Redis com senha, Actions por SHA e
  `/health`/`/docs` protegidos em produção também são issues próprias.
- **`SESSION_SECRET` forte ou não sobe:** ausente, placeholder conhecido,
  repetido ou com menos de 32 caracteres recusa a subida da API e do
  worker. Exceção só explícita de teste local
  (`ALLOW_INSECURE_SESSION_SECRET=true`), nunca em produção. Sessão com
  `same_site="lax"`; o `state` do OAuth não volta no corpo da resposta e
  é comparado com `secrets.compare_digest`.
- **Headers em toda resposta:** CSP compatível com o HTML inline atual
  (`frame-ancestors 'none'`, `object-src 'none'`), `nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy` restritiva e `Cache-Control: no-store` em `/api`
  e `/health`. `X-Request-Id` do cliente só é reaproveitado se curto e
  sem caracteres de controle.
- **Scraper confinado:** só HTTPS nos hosts permitidos, inclusive nos
  redirects (máx. 5); sem userinfo, sem porta ≠ 443, sem segmentos
  `../controle`; leitura limitada (página 5 MB, `robots.txt` 256 KB) e
  URL final pós-redirect revalidada.
- **Entrada com tetos:** `cifra_sections` (seções/linhas/acordes/
  marcadores/tamanho total), itens e reorder de setlist, paginação da
  lista de setlists e teto da lista de ativas da fila.
- **Worker:** yt-dlp com `--no-playlist` e separador `--` antes da URL;
  `video_id` vindo do banco é validado e todo caminho é confinado sob
  `STORAGE_ROOT`; `apply_cleanup` exige `root` explícito.
- **Logs/UI:** extras de log passam pela mesma redação de segredos da
  mensagem; links externos da UI só viram `href` via `safeHttpUrl`
  (http/https).
- Mantido do desenho anterior: sem `shell=True`/`eval`/`pickle`, Celery
  com serialização JSON, erros públicos genéricos, token Google com
  permissão restrita, sem CORS e sem upload de arquivo do usuário.

## 8. Fora de escopo (por ora)

- Login/multiusuário e hospedagem pública.
- API paga Music AI/Moises (ver Decisões).
- Edição manual da cifra dentro do app; o documento final é o Google Doc.

## 9. Histórico

Este documento substitui a spec anterior, que descrevia apenas o pipeline de
áudio (MIR → MusicXML/tabs → Google). O protótipo Next.js de cifra
deduplicada não foi migrado como código: suas regras de negócio (dedup,
nomeação de seções, backing vocal, formato do Doc) foram incorporadas a esta
spec e serão implementadas em Python nas issues #3, #4 e #9.

## 9. Validação com música real (2026-12-17, issue #6)

Primeira execução ponta a ponta fora de testes sintéticos, com
"Colossenses e Suas Linhas de Amor" (fhop music/Marco Telles, vídeo de
495 s), em ambiente sem Docker (Python 3.12 + venv; Basic Pitch via
backend ONNX, por causa da restrição de Python acima). Resultado por
etapa, tempos e o que não pôde rodar estão em
`docs/changes/2026-12-17-validacao-ponta-a-ponta.md` e no comentário da
issue #6. Correções que nasceram dessa validação e fazem parte do
comportamento esperado:

- A tablatura tolera outliers da transcrição: notas fora do alcance do
  instrumento e ataques com mais notas que cordas são omitidos com
  rodapé declarando a quantidade, em vez de a tablatura inteira falhar.
- A tablatura quebra em sistemas de largura limitada (≤ ~100
  caracteres por linha, salvo compasso único mais largo), para caber
  no Google Doc/PDF.
- Se o Basic Pitch não gerar MIDI para um stem, o pipeline falha com
  erro explícito (a CLI dele sai com código 0 mesmo ao falhar).
- Subprocessos de áudio usam o Python do próprio processo
  (`sys.executable -m yt_dlp` / `-m demucs.separate`), sem depender de
  `python`/`yt-dlp` no PATH.

Pendências que a validação não fechou: cifra real bloqueada por
HTTP 403 do Cifra Club neste ambiente (caminho manual continua sendo a
alternativa), publicação no Google sem credenciais OAuth disponíveis
e calibração de solo/harmonia/qualidade pelo ouvido do usuário.

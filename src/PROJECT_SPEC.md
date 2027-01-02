# TabFlow — Especificação do produto e da arquitetura

> Decisão registrada em 2026-12-14 (issue #1): fundir os dois recortes do
> projeto — **cifra deduplicada** (originária do protótipo Next.js) e
> **transcrição de áudio** (pipeline Python já existente neste repositório) —
> em um único produto, com o Python como base.
>
> **Premissa permanente (2026-12-17): esta Spec está sempre atualizada.
> Todo incremento, decisão ou progresso verificado atualiza a Spec e
> adiciona um arquivo em `docs/changes/AAAA-MM-DD-nome-da-mudanca.md` no
> mesmo PR. Spec desatualizada é defeito.** O histórico vive na
> documentação do repositório, não na memória de conversa do assistente.
> Ver regras em `AGENTS.md`.
>
> **Premissa permanente (2026-12-20): branch mergeada deve ser
> deletada** — remota e local, quando aplicável, após o merge
> confirmado. Branch com trabalho não mergeado nunca é deletada por
> esta regra; o registro é o commit de merge, o PR e a issue. Regra
> permanente nº 4 em `AGENTS.md`.
>
> **Processo (2026-12-25, issue #74):** conferir PRs/issues/merges
> antes de afirmar estado ou refazer trabalho; nenhum agente mergeia o
> próprio PR; issue de tela só fecha com print do dono no aparelho
> real; evidência registrada antes de fechar issue, com validação
> sintética separada de real; dependências bloqueantes explícitas e
> PRs que editam Spec/`docs/changes/` sequenciados; backlog local não
> publicado é publicado antes de issue nova nos mesmos arquivos.
> Regras permanentes nº 5–10 em `AGENTS.md`.

## 1. Problema e produto

Preparar o material de uma música para tocar/estudar exige juntar
manualmente cifra, estrutura da música e solos. O TabFlow automatiza isso:

- **Entradas:** URL da cifra no Cifra Club e/ou texto da cifra colado
  manualmente, URL do vídeo no YouTube e, opcionalmente, o tom de execução
  (transposição + sugestão de capotraste).
- **Saída principal:** um Google Doc por música, titulado
  `Artista - Música`, com cabeçalho (artista, música, tom, link do
  YouTube), cifra em Roboto Mono com acordes alinhados e em negrito,
  **seções sem repetição** (repetição vira marcação, ex. `[Refrão]`),
  contracanto/backing vocal, **solos** detectados pelo áudio inseridos na
  sequência com tablatura utilizável e diagramas de acordes, sem
  timestamps.
- **Saídas adicionais:** MusicXML (`.mxl`) no Google Drive, PDF imprimível
  por música e por setlist, biblioteca com busca e setlist do culto com
  transposição por item.
- Uso pessoal/local, sem login nem multiusuário por ora. Repositório
  **público para leitura** desde 2026-12-15 (sem `LICENSE`: leitura/clone,
  sem direito de reuso).

## 2. Arquitetura

```
Cifra Club ──► scraper educado ──► parser/dedup ──┐
Cifra colada ─────────────────────► parser/dedup ─┤
                                                  ├──► doc_builder ──► Google Doc
YouTube ──► yt-dlp ──► Demucs (stems) ────────────┤        │
                       librosa (BPM/harmonia)     │        ├──► Drive (.mxl)
                       Basic Pitch (MIDI)         │        └──► PDF local
                       music21 (MusicXML/tabs)    │
                       solo pelo stem vocal ──────┘
```

- **API (FastAPI):** valida/canonicaliza, deduplica, cria o registro e
  enfileira. Nunca processa áudio nem chama o Google no request HTTP.
- **Worker (Celery + Redis):** pipeline em etapas com retry/backoff,
  cancelamento e reprocessamento por etapa.
- **Banco (SQLite via SQLAlchemy + Alembic).**
- **Google (OAuth2):** escopos mínimos `auth/documents` + `auth/drive.file`;
  token em arquivo 600/diretório 700, escrita atômica, desconectar revoga.
- **Frontend:** página estática sem framework, dados via `textContent`.

### Decisões

- **Sem API paga de áudio por ora.** Solo pelo stem vocal do Demucs;
  Music AI/Moises só volta se a qualidade local não bastar.
- **Repetição detectada pelo conteúdo**, ignorando tags do site; nome pela
  tag mais frequente; sem tag, `Refrão`, `Refrão 2`, `Estrofe N`.
- **Idempotência por etapa:** retry não duplica Doc nem uploads; edição de
  seções regenera o Doc num único batchUpdate idempotente.
- **Harmonia/qualidade são conferência**, nunca sobrescrevem a cifra.
- **Conformidade** (`docs/conformidade.md`): só URL colada pelo usuário,
  sem varredura/lote, sem login/cookies/PRO, User-Agent identificável,
  403 = falha final, sem redistribuir cifra/áudio, retenção de artefatos
  (raw/stems 7d, MIDI 90d, cache de cifra 30d), Doc privado.

## 3. Pipeline e estados

`PENDING → DOWNLOADING → SEPARATING → TRANSCRIBING → UPLOADING →
COMPLETED | FAILED | CANCELLED`.

| Etapa | O que faz | Estado |
|---|---|---|
| Ingestão da cifra | scraping educado do Cifra Club (cache 30d, intervalo ≥2s, teto 50/dia, robots) ou texto colado; extração de artista/título/tom/corpo | implementado (#3); 403 é final e a alternativa é colar o texto |
| Parser/dedup | seções deduplicadas, nomeação, backing vocal | implementado (#4) |
| Download | yt-dlp extrai o áudio do YouTube para `storage/raw/{video_id}.wav` | implementado |
| Separação | Demucs HTDemucs gera `bass/vocals/drums/other.wav` | implementado |
| Análise/transcrição | librosa (BPM), Basic Pitch nos stems `bass`/`other` → MIDI, music21 → MusicXML e tablatura corda/casa | implementado (tab simplificada, #7) |
| Detecção de solo | intervalos sem voz no stem vocal alinhados às seções, marcações persistidas | implementado (#8); calibração de limiares depende de validação de ouvido (#6) |
| Harmonia e qualidade | tom/acordes/compasso estimados e score de qualidade da transcrição | implementado; calibração pendente (#19, #24) |
| Publicação | Google Doc estruturado + upload dos `.mxl`; PDF local | implementado (#9/#21); publicação real depende de credenciais OAuth do usuário |

Artefatos intermediários ficam em cache em disco (`storage/`) para não
reprocessar nem repetir chamadas externas.

## 4. Modelo de dados

`Track`: `cifra_url`, `cifra_text`/`cifra_text_hash`, `youtube_url`/
`video_id`, `artist`, `title`, `musical_key`, `execution_key`, `capo`,
`cifra_sections` JSON, `tabs_text`, `solo_markers` JSON,
`harmony_report`/`quality_report` JSON, `bpm`, `upload_state` JSON,
`celery_task_id`, `status`, URLs do Google. `Setlist`/`SetlistItem` com
ordem e tom por item. Alembic 0001–0004 (`docs/migracoes.md`).

## 5. API

- `POST /api/tracks` (202); `GET /api/tracks/{id}`; `GET .../pdf`.
- `GET/PUT /api/tracks/{id}/sections` (409 durante processamento; PUT
  enfileira regeneração do Doc).
- Fila: cancelar, reprocessar por etapa, `GET /api/queue` (contagens
  agregadas via `GROUP BY`, ativas filtradas/limitadas no banco).
- Rate limit por IP nos endpoints mutáveis (#65): janela deslizante em
  memória, tier caro (criar/reprocessar/regenerar Doc) com teto menor
  que o mutável geral; estouro é 429 com `Retry-After`. Cota de músicas
  ativas/pendentes na criação e no reprocesso (429 com `Retry-After`
  quando cheia; duplicata devolve a existente sem consumir cota).
  Tetos configuráveis por env (ver `AGENTS.md`).
- `GET /api/library` (busca sem acento/caixa, paginação).
- Setlists: CRUD, reordenação, `POST /api/setlists/{id}/document`.
- Google: auth/callback (`state` em sessão assinada), status, desconectar.
- `GET /health` (detalhado; atrás do Access quando configurado, sem
  rota pública — #64); `/docs`/`/redoc`/`/openapi.json` desligados
  por padrão (`DOCS_ENABLED=true` só local ou atrás do Access).
  Logs JSON com correlação, campos extras por allowlist
  e um evento largo RED por requisição (método, rota-template, status,
  duração — nunca caminho cru, query ou payload) e por etapa do worker
  (#74; detalhe em `docs/observabilidade.md`).

## 6. Stack, implantação e CI

- Python 3.11, FastAPI/uvicorn, Celery + Redis, SQLAlchemy/Alembic
  (SQLite). Python 3.11 é requisito do pipeline de áudio: o Basic Pitch
  0.4 exige `tensorflow<2.15.1` em Linux, sem wheels para Python 3.12 —
  em 3.12 o `pip install -r requirements.txt` não resolve (validado em
  2026-12-17, issue #6). Não subir a versão do Python sem revalidar o
  Basic Pitch.
- Áudio: yt-dlp, Demucs, librosa, Basic Pitch, music21; `ffmpeg` e
  `libsndfile1` no sistema.
- Google: `google-api-python-client`, `google-auth-oauthlib`.
- Docker Compose em `src/` (três serviços: `api`, `worker`, `redis`);
  deploy OCI Always Free ARM em `docs/deploy-oci.md` (Caddy/HTTPS,
  proteção antes de expor, backup). Override alinhado ao compose real
  no PR #63 (mergeado 2026-12-17); subir na OCI e validar
  ARM/HTTPS/restauração pendente (#25).
- **CI ativo desde 2026-12-17:** `.github/workflows/ci.yml` roda
  `compileall` + pytest (deps leves, Python 3.11) em push/PR para
  `main`; primeiro run verde em 30s; issue #11 fechada.
- **Dependabot configurado (issue #73):** `.github/dependabot.yml`
  cobre `pip` em `/src` (`requirements.txt` + `requirements-dev.txt`) e
  `github-actions`, cadência semanal, limite conservador de PRs abertos
  e **sem auto-merge** — PR do Dependabot é revisado pelo dono, com
  atenção às restrições do pipeline de áudio (Python 3.11,
  `tensorflow<2.15.1`). Pinagem/lock continua sendo a #66. Pendentes da
  #73, só pelo dono: commitar o workflow do gitleaks
  (a integração do agente não tem permissão `workflows`), toggles do
  Dependabot/dependency graph e do secret scanning nativo no painel
  (o repositório é público para leitura desde 2026-12-15, então o
  secret scanning nativo está disponível — corrigido na publicação
  deste backlog em 2026-12-24), scan do histórico completo e, por
  último, o ruleset "Protect main" exigindo os checks do CI e do
  gitleaks.
- Credenciais fora da imagem, via secrets/`.env`, nunca versionadas.

## 7. Segurança (OWASP)

Revisão OWASP em 2026-12-17. Estado e regras permanentes:

- **Controle de acesso na origem (#64, 2027-01-02):** TrustedHost
  (`TRUSTED_HOSTS`, padrão `localhost,127.0.0.1`; host estranho é 400)
  e CSRF (método mutável com `Origin` estranha/`null` ou
  `Sec-Fetch-Site: cross-site` é 403) sempre ativos, mesmo no uso
  local. Com `CF_ACCESS_TEAM_DOMAIN`+`CF_ACCESS_AUD` configurados, a
  origem valida o JWT do Cloudflare Access (RS256 contra o JWKS do
  team domain, `iss`/`aud`/`exp`/`nbf`, allowlist opcional de
  e-mails) em **toda** rota, sem exceção pública — `/health` e
  `/docs` incluídos; sem token/inválido é 401 genérico, e-mail fora
  da allowlist 403, JWKS indisponível sem cache 503 (fecha, nunca
  abre). Configuração parcial ou `REQUIRE_ACCESS_AUTH=true` sem os
  dois valores recusa a subida. `/docs`/`/redoc`/`/openapi.json`
  desligados por padrão. Toda recusa vira evento de segurança no log
  (`event=security_refusal` + `reason` categórico, sem host/origin/
  e-mail/token — fecha os eventos de segurança que restavam da #74).
  Sem o Access configurado continua valendo: Compose local só em
  `127.0.0.1:8000` e **não expor** (rede local ou internet) — a
  validação real com team domain/AUD do dono e o hostname público em
  `TRUSTED_HOSTS` entram no deploy (#25), e a #64 só fecha com essa
  evidência. Pinagem de dependências, container não-root, Redis com
  senha e Actions por SHA seguem na #66.
- **Rate limiting/cotas (#65, mergeado no PR #85 em 2026-12-24):** limite
  por IP do socket nos endpoints mutáveis (janela deslizante em memória,
  por processo; `X-Forwarded-For` ignorado sem proxy confiável — rever
  junto com a #64 no deploy), cota de jobs ativos e tetos do yt-dlp
  (`--match-filter duration`, `--max-filesize`; vídeo recusado vira erro
  claro não-retryable, sem baixar). Escalar para réplicas/workers exige
  mover o limiter para o Redis antes.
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
- **Logs/UI:** extras de log só saem por allowlist de campos conhecidos
  e escalares (#74) — token/payload/query/dado pessoal em extra é
  descartado, valores são sanitizados contra log injection, traceback
  leva só frames + categoria do erro e a redação de segredos da mensagem
  segue como defesa em profundidade; links externos da UI só viram
  `href` via `safeHttpUrl` (http/https). Métricas em memória zerando no
  restart são decisão aceita para processo único (#74); persistir só se
  houver réplicas/deploy multi-processo (#25/#75).
- Mantido do desenho anterior: sem `shell=True`/`eval`/`pickle`, Celery
  com serialização JSON, erros públicos genéricos, token Google com
  permissão restrita, sem CORS e sem upload de arquivo do usuário.


Auditoria OWASP Top 10/ASVS em 2026-12-17. Correções de baixo risco no
PR #67 (mergeado em 2026-12-17): redirect do scraper só para HTTPS/hosts
permitidos com tetos de leitura, headers de segurança/`no-store`, recusa
de subida com `SESSION_SECRET` fraco, limites de payload, yt-dlp
`--no-playlist`/`--`, confinamento de caminhos, Compose local em
`127.0.0.1`. Decisões maiores: autenticação/proteção antes de expor +
CSRF/TrustedHost (#64), rate limiting/cotas (#65), pinagem de
dependências/não-root/Redis com senha (#66). **Checklist OWASP é
requisito verificável antes de fechar feature/PR** (`AGENTS.md`).
Controle de acesso na origem implementado em 2027-01-02 (#64, ver
bullet acima); expor continua proibido até o Access real estar
configurado e validado no deploy (#25).

## 8. Estado e pendências

- Abertas (conferido em 2027-01-02): épico #1; validação real #6 —
  calibração de solo (#8), harmonia (#19) e qualidade (#24) depende
  dela; deploy #25 (VM OCI + `cloudflared`, redimensionada para
  2 OCPU/12 GB após a redução do Always Free em jun/2026;
  `docs/deploy-oci.md` ainda precisa refletir isso); segurança #64
  (controle de acesso na origem implementado em 2027-01-02 — falta
  validar com team domain/AUD reais no deploy para fechar) e #66
  (supply chain/infra); endurecimento do repositório #73 (Dependabot
  mergeado no PR #77 em 2026-12-24; painel, workflow do gitleaks,
  scan do histórico e ruleset com o dono); governança #74 (processo/
  documentação no PR #100 em 2026-12-25; logs por allowlist + evento
  RED + métricas em memória no PR #103 em 2027-01-01; eventos de
  segurança com a #64 em 2027-01-02; resta monitoramento ativo após
  o deploy, agora issue própria #105) e backup/restauração #106
  (pós-#75, depende da #25/#66). Estudo de publicação na Cloudflare
  #75 **decidido e fechado em 2027-01-01**: dono aprovou o caminho B
  (Tunnel + Access sobre a OCI, custo zero; Containers/híbrido
  ≈ US$ 6,67/mês no cenário de 50 músicas/mês), PR #104 mergeado;
  pendente confirmar domínio utilizável na conta Cloudflare.
  Fechadas com evidência: #65 (rate limiting/cotas, PR #85 mergeado
  em 2026-12-24), #71 (PR #72 mergeado) e #75 (decisão registrada).
  Nenhum PR aberto em 2027-01-02 antes desta mudança.
- Validação real em 2026-12-17 (“Colossenses e Suas Linhas de Amor”):
  áudio ponta a ponta rodou (yt-dlp, Demucs, Basic Pitch via ONNX,
  music21, solo, harmonia, qualidade, PDF); cifra real bloqueada por
  HTTP 403 do Cifra Club neste ambiente e publicação Google sem
  credenciais — #6 continua aberta para esses dois critérios e para a
  calibração pelo ouvido do dono. Bugs reais corrigidos no PR #68.
  Detalhe em `docs/changes/2026-12-17-validacao-real-colossenses.md`.
- Fora de escopo: login/multiusuário, hospedagem pública, API paga.

## 9. Histórico

Um arquivo por mudança em `docs/changes/`
(`AAAA-MM-DD-nome-da-mudanca.md`). O protótipo Next.js de cifra
deduplicada não foi migrado como código; suas regras de negócio (dedup,
nomeação de seções, backing vocal, formato do Doc) foram implementadas
em Python (#3, #4, #9).

## 10. Validação com música real (2026-12-17, issue #6)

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

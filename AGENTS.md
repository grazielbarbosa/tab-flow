# AGENTS.md

## Escopo e raiz do projeto

- A raiz deste repositório Git é `tab-flow/`.
- O código executável e os arquivos de infraestrutura ficam em `tab-flow/src/`.
- Execute comandos da aplicação a partir de `tab-flow/src/`, salvo indicação contrária.
- A especificação funcional é `src/PROJECT_SPEC.md`; alterações que mudem o comportamento do pipeline devem continuar compatíveis com ela.
- O README resume o uso; a Spec é a fonte do estado real. Não trate documentação ausente como evidência de comportamento não implementado — confira o código e as issues.

## Estrutura

- `src/app/main.py`: cria a aplicação FastAPI, registra routers e cria as tabelas no startup.
- `src/app/api/routes.py`: criação e consulta de tracks (cifra por URL ou
  texto colado e/ou YouTube).
- `src/app/api/jobs.py`, `library.py`, `sections.py`, `setlists.py`,
  `pdf.py`: fila/cancelar/reprocessar, biblioteca, edição de seções,
  setlists e PDF.
- `src/app/api/auth.py`: início e callback do OAuth do Google.
- `src/app/core/observability.py`, `rate_limit.py`, `job_quota.py`,
  `errors.py`, `paths.py`, `access_control.py`: logs/métricas, rate
  limit por IP, cota de jobs, erros públicos, confinamento de
  caminhos e controle de acesso na origem (TrustedHost, CSRF, JWT do
  Cloudflare Access — issue #64).
- `src/app/services/`: scraper/parser da cifra, áudio/harmonia, Doc/PDF e
  Google Workspace.
- `src/tests/`: suíte pytest (deps leves em `src/requirements-dev.txt`);
  o CI roda `compileall` + pytest em push/PR para a `main`.
- `src/app/core/config.py`: configurações via `pydantic-settings` e variáveis de ambiente.
- `src/app/core/database.py`: engine SQLAlchemy, `SessionLocal`, `Base` e dependency de sessão.
- `src/app/models/track.py`: `Track` e `TrackStatus`.
- `src/app/worker/celery_app.py`: aplicação Celery usando Redis como broker/backend.
- `src/app/worker/tasks.py`: task `process_track_pipeline`.
- `src/app/services/audio_processor.py`: yt-dlp, Demucs, librosa, Basic Pitch e music21.
- `src/app/services/google_workspace.py`: OAuth, Google Docs e Google Drive.
- `src/docker-compose.yml`: serviços `api`, `worker` e `redis`.
- `src/storage/`: volume de áudio, MIDI, MusicXML e banco SQLite local.

## Comandos

A partir de `tab-flow/src/`:

```powershell
pip install -r requirements.txt
pip install -r requirements-dev.txt
python -m compileall -q app
python -m pytest
uvicorn app.main:app --host 0.0.0.0 --port 8000
celery -A app.worker.celery_app.celery_app worker --loglevel=info
docker compose config
docker compose up --build
```

`docker compose up --build` exige Docker Desktop com o engine Linux em execução. `docker compose config` valida a configuração sem iniciar os containers. Há suíte pytest em `src/tests/` (deps leves em `requirements-dev.txt`, as mesmas do CI); não há configuração de lint, formatter ou type checker neste momento. Não alegue cobertura sem executar a suíte e declarar o resultado.

## Configuração

`src/app/core/config.py` aceita estas variáveis:

- `DATABASE_URL` (padrão: `sqlite:///./storage/tabflow.db`)
- `REDIS_URL` (padrão: `redis://localhost:6379/0`)
- `STORAGE_ROOT` (padrão: `./storage`)
- `GOOGLE_CLIENT_SECRETS_FILE` (padrão: `client_secret.json`)
- `GOOGLE_CREDENTIALS_FILE` (padrão: `./storage/google_credentials.json`)
- `GOOGLE_REDIRECT_URI` (padrão: `http://localhost:8000/api/auth/google/callback`)
- `SESSION_SECRET` (obrigatória no Compose; use um segredo forte em produção)
- `SESSION_HTTPS_ONLY` (padrão: `false`; use `true` em produção com HTTPS)
- `SUBPROCESS_TIMEOUT_SECONDS` (padrão: `3600`)
- `TRUSTED_HOSTS` (padrão `localhost,127.0.0.1`; no deploy incluir o
  hostname público), `ALLOWED_ORIGINS`, `DOCS_ENABLED` (padrão
  `false`), `CF_ACCESS_TEAM_DOMAIN` + `CF_ACCESS_AUD` (juntos ligam a
  validação do JWT do Access na origem; um só recusa a subida),
  `CF_ACCESS_ALLOWED_EMAILS`, `REQUIRE_ACCESS_AUTH` (trava de deploy)
  — issue #64
- `RATE_LIMIT_WINDOW_SECONDS` / `RATE_LIMIT_MUTATING_PER_WINDOW` /
  `RATE_LIMIT_EXPENSIVE_PER_WINDOW` / `MAX_ACTIVE_JOBS` /
  `MAX_VIDEO_DURATION_SECONDS` / `MAX_VIDEO_FILESIZE_MB` (padrões
  `60`/`60`/`10`/`20`/`1800`/`500`; rate limit por IP, cota de jobs e
  tetos do yt-dlp — issue #65)

O Compose define banco, Redis, armazenamento, sessão e caminhos OAuth para API e worker. Crie `.env` a partir de `.env.example` e forneça `src/client_secret.json` externamente; nunca versione segredos.

## Fluxo funcional

- `POST /api/tracks` (202) recebe `cifra_url` **ou** `cifra_text`
  (texto colado, com `artist`/`title`/`musical_key` opcionais) e/ou
  `youtube_url` — ao menos uma entrada —, mais `execution_key` opcional;
  `url` é o formato antigo de YouTube, ainda aceito. Cria/deduplica a
  `Track` e enfileira `app.worker.tasks.process_track_pipeline` no
  Celery. Rate limit por IP e cota de jobs ativos valem na criação
  (issue #65).
- `GET /api/tracks/{id}` retorna estado, etapa, BPM, seções e URLs
  geradas. Biblioteca, seções, setlists, fila e PDF têm rotas próprias
  (ver Estrutura e a seção 5 da Spec).
- OAuth usa os escopos Google Docs e Drive definidos em `google_workspace.py`.
- O worker processa, em ordem, ingestão da cifra, download, separação,
  análise/transcrição e upload, com idempotência por etapa.
- Os estados válidos são `PENDING`, `DOWNLOADING`, `SEPARATING`,
  `TRANSCRIBING`, `UPLOADING`, `COMPLETED`, `FAILED` e `CANCELLED`.

## Regras para alterações

- Preserve a separação entre API e worker: a API enfileira trabalho; processamento de áudio e chamadas Google não devem rodar no request HTTP.
- Mantenha Redis como broker/backend Celery e SQLite como engine padrão, a menos que a especificação seja atualizada.
- Subprocessos devem receber argumentos como lista e permanecer sem `shell=True`. Ao melhorar robustez, adicione timeouts, limites e mensagens de erro úteis.
- Alterações de schema incluem migração Alembic (`src/migrations/`, ver `docs/migracoes.md`); `ensure_schema`/`create_all` no startup não substituem a migração.
- Não use dados mockados, stubs permanentes ou respostas falsas para yt-dlp, Demucs, Basic Pitch, music21, Google Docs ou Drive.
- Para novas integrações externas, teste falhas, retries e idempotência sem fazer chamadas reais durante testes automatizados.
- Não exponha tokens, conteúdo de `client_secret.json`, credenciais Google ou stack traces nas respostas HTTP. O OAuth usa sessão assinada e exige `state`; produção deve usar `SESSION_HTTPS_ONLY=true`.
- Normalize e valide URLs antes de persistir; mantenha a restrição unique e trate concorrência na criação de tracks.
- Preserve os diretórios compartilhados e use caminhos derivados de `STORAGE_ROOT`.
- Mantenha os containers sem credenciais embutidas na imagem e evite publicar Redis fora do necessário.

## Riscos conhecidos a considerar

- Redis possui healthcheck e `depends_on` condicionado à saúde, mas chamadas ainda devem tratar indisponibilidade.
- API e worker compartilham um SQLite no volume, sujeito a locks e limitações de concorrência.
- O retry do Celery e o reprocesso por etapa dependem da idempotência de cada etapa; mudança nessa área preserva e testa essa propriedade.
- O OAuth armazena credenciais localmente em arquivo com permissão restrita; TrustedHost/CSRF e validação do JWT do Access na origem entraram na issue #64 (auth só liga com `CF_ACCESS_TEAM_DOMAIN`+`CF_ACCESS_AUD`; sem isso, uso local em loopback e nada de expor).
- A tablatura é corda/casa simplificada e tolera outliers da transcrição; calibração depende da validação de ouvido (issue #6).
- O campo `google_drive_mxl_url` guarda um JSON com as URLs dos arquivos MusicXML enviados.
- `requirements.txt` ainda não tem pin exato/lock (issue #66); `requirements-dev.txt` usa faixas compatíveis. Mudanças de dependência são avaliadas para Python 3.11 (Basic Pitch/tensorflow) e OCI ARM; PR do Dependabot não tem auto-merge.
- `storage/`, SQLite, `__pycache__/`, `.env` e arquivos de credenciais são ignorados pelo `.gitignore`; preserve apenas `storage/.gitkeep`.

## Validação antes de concluir

1. Execute `python -m compileall -q app` após alterações Python.
2. Execute a suíte (`python -m pytest` a partir de `src/`, deps de
   `requirements-dev.txt`) ou os testes focados da mudança; não
   substitua comportamento real por asserts em mocks.
3. Execute `docker compose config` e, quando o Docker engine estiver disponível, `docker compose up --build`.
4. Verifique os endpoints e o registro da task Celery sem depender de dados previamente criados.
5. Relate comandos não executados e dependências externas indisponíveis; não declare a integração operacional sem uma validação correspondente.

## Regras permanentes de documentação e segurança (2026-12-17)

Estas regras valem para toda mudança, humana ou de agente, sem exceção
silenciosa. Se uma delas não puder ser cumprida num PR, o corpo do PR
declara isso explicitamente e por quê.

1. **Spec sempre atualizada.** `src/PROJECT_SPEC.md` reflete o estado real
   do produto. Todo incremento, decisão ou progresso verificado atualiza a
   Spec **no mesmo PR** da mudança. Spec desatualizada é defeito, não
   dívida aceitável.
2. **Histórico em `docs/changes/`, um arquivo por mudança.**
   `docs/changes/AAAA-MM-DD-nome-da-mudanca.md`, criado/atualizado no
   mesmo PR, com o que mudou, por quê, validação feita e o que ficou
   pendente. O histórico vive na documentação do repositório, **não** na
   memória de conversa do assistente: quem clonar o repo entende a
   evolução sem depender de chat nenhum.
3. **Checklist de segurança OWASP antes de fechar feature/PR.** Requisito
   verificável, não intenção: conferir e registrar no corpo do PR (ou no
   arquivo de `docs/changes/`) os itens aplicáveis de OWASP Top 10/ASVS —
   autenticação e controle de acesso, injeção, SSRF em URLs de entrada,
   path traversal, subprocessos sem `shell=True`, segredos fora do git,
   exposição de dados em logs/erros, limites de tamanho/rate limit,
   headers de segurança, dependências. Achado fora do escopo do PR vira
   issue com severidade, não comentário perdido. Referência: auditoria de
   2026-12-17 (PR #67, issues #64–#66).
4. **Branch mergeada deve ser deletada** (premissa do dono, 2026-12-20,
   válida para todos os projetos). Após o merge confirmado, deletar a
   branch mergeada — remota e local, quando aplicável. Branch com
   trabalho não mergeado nunca é deletada por esta regra. O registro do
   trabalho é o commit de merge, o PR e a issue, não a branch.

5. **Conferir o trabalho de outro agente antes de afirmar ou refazer.**
   Antes de começar e imediatamente antes de entregar status ou abrir
   PR que registre estado, enumerar PRs/issues abertos e merges
   recentes no GitHub. Estado lembrado de conversa não vale: o dono
   mergeia enquanto testa, e trabalho já feito, em PR ou implementado
   localmente, não se duplica nem se refaz.
6. **Nenhum agente mergeia o próprio PR.** Merge é sempre do dono, após
   revisão. PR aberto aguardando revisão não bloqueia issue
   independente; comentário de revisão do dono em PR aberto é tratado
   primeiro, na mesma branch.
7. **Issue de tela só fecha com print do dono no aparelho real**,
   registrado na documentação. Teste automatizado não substitui a
   evidência do que o dono vê.
8. **Evidência antes de fechar issue.** Registrar o que foi provado, o
   que não pôde rodar e por quê (Docker, APIs reais do Google,
   download real, credencial ausente). Validação sintética (testes,
   fixtures) é declarada separada de validação real (insumo real,
   ambiente real, conferência do dono); fonte que recusa acesso para
   sem disfarce.
9. **Dependências e paralelismo explícitos.** Issue declara o que a
   bloqueia; só se começa quando o bloqueador fecha ou o dono
   reordena. Issues paralelas só com arquivos distintos: PRs que
   editam a Spec ou `docs/changes/` são sequenciados, ou declaram
   ordem de merge e quem resolve o conflito nos arquivos compartilhados.
10. **Backlog local não publicado vem primeiro.** Commit/patch local de
    rodada anterior é publicado antes de iniciar issue nova que toque
    os mesmos arquivos de Spec/histórico, para não acumular rebase.
    Preservado localmente não é publicado, e o relatório diz isso com
    essas palavras.

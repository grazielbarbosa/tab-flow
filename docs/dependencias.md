# Issue #11 — notas de integração (testes, CI e higiene)

Arquivos preparados para esta issue: `.github/workflows/ci.yml`,
`src/requirements-dev.txt` e `.gitignore` (raiz). Este arquivo é nota de
trabalho; decidir na integração se ele entra no repo ou fica só no PR.

## O que o CI roda — e o que ele não roda

- Push/PR para `main`, Python 3.11 (mesma versão do `Dockerfile`),
  `compileall` + `pytest` a partir de `src/`, instalando só
  `src/requirements-dev.txt`.
- A lista leve veio da cadeia de imports real dos testes:
  `test_routes.py → app.api.routes → fastapi/pydantic/sqlalchemy +
  app.core.config (pydantic-settings) + app.worker.celery_app (celery)`.
  Nada de demucs/basic-pitch/librosa/music21/yt-dlp/google-* no CI leve:
  são centenas de MB a GBs e minutos de instalação por execução.
- Consequência: o CI **não** valida o pipeline de áudio nem as integrações
  Google. Isso continua sendo a validação manual da issue #6 e, no futuro,
  um job de integração separado (manual ou noturno), nunca no caminho de
  cada PR.
- `PYTHONPATH=.` (com working-directory `src/`) é necessário porque
  `src/tests` não é pacote e os testes importam `app.*`.
- As variáveis de ambiente do job são descartáveis: importar
  `app.api.routes` cria o engine SQLAlchemy e o app Celery, mas nenhum dos
  dois conecta na importação.

## .gitignore: o que mudou em relação ao atual

O `.gitignore` atual já cobria `.env`, `client_secret.json`, storage,
`__pycache__` e bancos SQLite. A proposta mantém isso e:

- adiciona `**/google_credentials.json` e `**/token.json` (credencial OAuth
  do usuário, hoje só protegida por cair dentro de `src/storage/`);
- adiciona caches de ferramentas (`.pytest_cache/`, `.coverage`,
  `htmlcov/`, `.mypy_cache/`, `.ruff_cache/`), `.venv/`/`venv/` e
  `*.egg-info/`;
- simplifica o storage para `src/storage/*` + `!src/storage/.gitkeep`,
  removendo as exceções de subdiretórios (`raw/`, `stems/`, ...) — o
  `AGENTS.md` pede preservar apenas `storage/.gitkeep`, e os subdiretórios
  são criados em runtime pelo pipeline e pelo Dockerfile;
- explicita `!src/.env.example` ao lado de `!.env.example`.

**Atenção:** `.gitignore` não desversiona o que já está no repo. Os
`__pycache__/*.pyc` hoje versionados precisam sair do índice uma vez, na
integração desta issue:

```bash
git rm -r --cached --ignore-unmatch 'src/**/__pycache__'
git status   # conferir que só .pyc saem, nenhum .py
```

## Plano de pinagem das dependências (não feito nesta issue)

`src/requirements.txt` continua sem versões. Fixar no escuro é pior que não
fixar: um pin não validado pode quebrar o build ou travar uma combinação
que nunca rodou. Plano, em ordem:

1. **Separar em camadas.** `requirements.txt` (runtime completo) passa a
   referenciar ou ser gerado a partir de: base web (fastapi, uvicorn,
   celery, redis, sqlalchemy, alembic, pydantic-settings, itsdangerous,
   python-multipart), Google (google-*) e áudio pesado (yt-dlp, demucs,
   librosa, basic-pitch, music21). O CI leve já usa
   `requirements-dev.txt` como camada de teste.
2. **Gerar lock dentro do ambiente alvo.** Com `pip-tools`
   (`pip-compile`) ou `uv lock`, rodando em container `python:3.11-slim`
   (o mesmo do Dockerfile) — nunca na máquina de desenvolvimento com outra
   versão de Python, para o lock refletir o que o deploy resolve.
3. **Validar antes de commitar o lock:** `docker compose build` +
   `compileall` + testes leves + smoke do pipeline (issue #6: uma música
   real até `COMPLETED`). Só então o lock entra, com as versões exatas e
   hashes se a ferramenta suportar.
4. **Atualização controlada:** subir uma dependência por vez (ou o grupo de
   áudio junto, pois demucs/basic-pitch/librosa compartilham torch/numba),
   repetindo a validação do passo 3. Dependabot pode abrir os PRs, mas o
   merge continua manual após o smoke.

### Riscos específicos (Python 3.11 / ARM — OCI Ampere)

- **demucs** puxa PyTorch: wheel grande; em ARM64 Linux existe, mas a
  combinação torch × versão do Python é a que mais quebra. É o principal
  motivo para o lock nascer validado em container.
- **basic-pitch** depende de runtime de inferência (TensorFlow/ONNX/CoreML
  conforme a plataforma); em ARM64 o caminho viável tende a ser ONNX —
  confirmar qual backend foi instalado ao validar, não só que instalou.
- **librosa** puxa numba/llvmlite e soundfile (libsndfile): llvmlite é
  sensível a versão de Python/arquitetura; `libsndfile1` já está no
  Dockerfile.
- **music21** é Python puro, risco baixo; **yt-dlp** muda rápido por
  natureza (o YouTube muda) — pin muito velho quebra o download, então
  yt-dlp merece atualização mais frequente que o resto.
- Validar em x86 não prova ARM: antes de declarar suporte à OCI, rodar o
  build e o smoke em ARM64 de verdade (issue #25). Até lá, o lock deve ser
  tratado como validado só para a arquitetura em que foi gerado/testado.

## Não validado nesta preparação

- O workflow não foi executado no GitHub Actions (preparação local, sem
  escrita no repo); YAML conferido por parser e os testes leves rodados
  localmente com as dependências de `requirements-dev.txt`.
- Nenhuma versão foi fixada em `requirements.txt` (ver plano acima).

## Atualização 2026-12-15 (rotina diária, issue #11)

- Os 16 `__pycache__/*.pyc` versionados foram removidos do repo.
- A suíte inteira foi rodada só com `src/requirements-dev.txt` e **não**
  passava: faltavam `itsdangerous`, `python-multipart`,
  `google-api-python-client`, `google-auth-oauthlib`,
  `google-auth-httplib2` e `numpy` (adicionados com faixas), e vários
  testes poluíam `sys.modules` (stubs de fastapi/pydantic/sqlalchemy sem
  restauração, reimport do modelo duplicando a classe no metadata,
  fake de `google_workspace` vazando para testes posteriores) ou tinham
  fakes desatualizados (`artist`/`musical_key`/`cifra_text`).
- Corrigido o isolamento (snapshot/restauração de `sys.modules`,
  reimport forçado sob os stubs, `tests/conftest.py` stubando só
  librosa/music21 quando ausentes — stub de numpy quebra o pydantic) e
  os fakes. Resultado local (Python 3.12; CI usa 3.11):
  `compileall` ok e **286 testes passando**.
- `pytest` saiu do `requirements.txt` de runtime (fica só no dev).
- Continua pendente, só o dono do repo pode fazer (GitHub App sem
  permissão `workflows`): mover `docs/ci-workflow.yml` para
  `.github/workflows/ci.yml`. Só então o CI roda de verdade; a pinagem
  exata segue o plano acima, validada em container junto da #6.

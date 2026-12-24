# 2026-12-21 — Rate limiting e cotas do pipeline (issue #65)

## O que mudou

- **Rate limit por IP** (`src/app/core/rate_limit.py`, middleware ASGI):
  janela deslizante em memória só para métodos mutáveis sob `/api`, em
  dois tiers — caro (criar música, reprocessar, editar seções que
  regenera o Doc, gerar Doc de setlist; padrão 10/min) e mutável geral
  (padrão 60/min). Estouro: 429 JSON com `Retry-After`. IP do socket;
  `X-Forwarded-For` ignorado de propósito (falsificável sem proxy
  confiável; rever com a #64 no deploy). Mapa de chaves com teto e
  purga para o limiter não virar vetor de memória.
- **Cota de jobs** (`src/app/core/job_quota.py`): criação e reprocesso
  recusam com 429 + `Retry-After` quando já há `MAX_ACTIVE_JOBS`
  (padrão 20) músicas ativas/pendentes. Duplicata devolve a existente
  sem consumir cota. Checagem count-then-insert sem lock, declarada:
  criações simultâneas podem passar juntas por uma ou duas.
- **Tetos do yt-dlp**: `--match-filter "duration <= N"` (padrão 1800s)
  e `--max-filesize NM` (padrão 500 MB). Vídeo fora do limite é pulado
  pelo yt-dlp com código 0 e sem arquivo; `download_audio` agora confere
  o arquivo e levanta erro claro **não-retryable** em vez de falha
  obscura no Demucs.
- **Fila agregada**: `queue_overview` conta via `GROUP BY` e busca só
  as ativas filtradas/limitadas no banco (antes carregava a tabela
  inteira).
- Configuração nova em `config.py` (todos os tetos positivos ou a
  subida é recusada), `.env.example` e `AGENTS.md`. A suíte de testes
  sobe os tetos via env no `conftest.py` (mesmo IP do TestClient); os
  testes do limiter instanciam o middleware com tetos próprios.

## Por quê

Revisão OWASP de 2026-12-17 (issue #65, severidade alta): sem limite de
taxa/custo, endpoints mutáveis enfileiravam trabalho caro sem teto e um
vídeo de horas consumia disco/CPU do worker.

## Validação

- `python -m compileall -q app` ok.
- Suíte completa: **351 testes verdes** (336 antes + 15 novos em
  `tests/test_rate_limit_quota.py`: 429/`Retry-After` nos dois tiers,
  cota com SQLite real, fila agregada com SQLite real, config recusando
  teto não-positivo, comando do yt-dlp com limites e vídeo recusado sem
  baixar). Ambiente: Python 3.12, venv leve de testes.
- Não executado/declarado: Docker (indisponível neste ambiente),
  download real do YouTube (limite provado por comando capturado e pela
  ausência de arquivo, não por download de vídeo longo real), comportamento
  atrás de proxy (Caddy/Cloudflare) — depende do deploy #25/#64.

## Pendente

- Revisão/merge do dono; issue #65 fecha com evidência após o merge.
- Se o uso legítimo esbarrar nos padrões (10/min caro, 20 ativos,
  30 min/500 MB por vídeo), ajustar via env — sem mudança de código.
- Escalar a API para réplicas/workers exige mover o limiter para o
  Redis (hoje é por processo).

## Checklist OWASP (regra 3 do AGENTS.md)

- Autenticação/acesso: sem mudança (segue #64); rate limit não é auth.
- Injeção/SSRF/path traversal: sem entrada nova; filtro do yt-dlp é
  montado de inteiros validados da config, URL continua após `--`.
- Subprocessos: sem `shell=True`, argumentos em lista (mantido).
- Segredos: nenhum novo; tetos não são segredo.
- Exposição em erro/log: 429 devolve só mensagem genérica e
  `Retry-After`; IP não é logado pelo limiter.
- Limites/rate limit: é o objeto desta mudança.
- Headers: 429 passa pelos headers de segurança e request-id
  (middleware de limite é o mais interno).
- Dependências: nenhuma nova.

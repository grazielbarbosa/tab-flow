# 2026-12-26 — Logs por allowlist + evento RED (issue #74)

Etapa de observabilidade da #74, após processo/documentação (PR #100,
mergeado em 2026-12-25). Sem PR aberto no início da rodada; `main` no
merge do #100.

## O que mudou

- **Allowlist de campos de log** (`ALLOWED_LOG_FIELDS` em
  `app/core/observability.py`): extra fora da lista — token, payload,
  query string, dado pessoal, caminho cru — é descartado inteiro, não
  apenas redigido. Valor aninhado (dict/list) também cai, mesmo com
  chave permitida. A redação de segredos da mensagem continua como
  defesa em profundidade.
- **Sanitização contra log injection:** caracteres de controle em
  mensagem, correlação e campos viram espaço; valores truncados.
  Traceback (`exc`) leva só frames + categoria do erro — a mensagem da
  exceção (que pode carregar parâmetro de SQL/payload) não sai no log.
- **Evento largo RED da API:** um `event=http_request` por requisição
  com método, rota-template (`/api/tracks/{track_id}`, com o prefixo do
  router recuperado por alinhamento de segmentos — nunca o caminho cru
  com id), status e duração; na falha, `error_category` e frames, num
  único evento (antes eram dois logs, um deles com `path` cru).
  Métricas `http_requests{method,route,status_class}` e
  `http_durations` por método+rota-template; método fora do conjunto
  vira `OTHER`, rota fora do formato de template vira `unmatched`
  (cardinalidade e vazamento fechados na origem).
- **Evento largo por etapa do worker:** `stage_timer` emite
  `event=stage` com etapa, desfecho, duração e, na falha, só a
  categoria do erro.
- **Decisão sobre métricas registrada:** em memória, zerando no restart,
  aceita para uso pessoal em processo único; o compartilhado vem do
  banco no `/health`. Persistir só se houver réplicas/deploy
  multi-processo (#25/#75). Registrado em `docs/observabilidade.md`,
  na Spec e no docstring do módulo.
- Spec (seções 5, 7 e 8) e `docs/observabilidade.md` atualizados no
  mesmo PR, conforme as regras permanentes.

## Checklist OWASP (itens aplicáveis)

- Exposição de dados em logs: allowlist + sanitização + traceback sem
  mensagem; testes contra vazamento de token/payload/query/dado pessoal
  e contra log injection.
- Sem mudança em autenticação, entrada, subprocessos, segredos,
  headers ou dependências. Eventos de segurança (`authz_fail` etc.)
  continuam dependendo da autenticação da #64; monitoramento ativo,
  do deploy #25 — a #74 segue aberta por esses dois itens.

## Validação

- Sintética: `python -m compileall -q app` e suíte completa
  (`python -m pytest` a partir de `src/`, deps de
  `requirements-dev.txt` em venv local, Python 3.12 neste ambiente —
  o CI roda 3.11): **358 testes verdes**, incluindo 7 novos de
  allowlist/injeção/RED/evento de etapa e o teste OWASP de extras
  atualizado para a expectativa mais forte (descartado, não redigido).
- Não executado: Docker Compose, worker Celery/Redis real e pipeline
  de áudio — a mudança é no formatter/middleware/métricas e os testes
  cobrem API via TestClient; validação real do log em produção depende
  do deploy (#25).

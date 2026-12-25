# 2026-12-25 — Processo codificado e documentação reconciliada (#74)

Etapa 2 da ordem sugerida na issue #74 (alinhamento de premissas),
depois da publicação do backlog local (#65 no PR #85 e #73 no PR #77,
ambos mergeados pelo dono em 2026-12-24; #71 já fechada com a evidência
do PR #72). Estado conferido no GitHub antes de começar: issues
abertas #1, #6, #8, #19, #24, #25, #64, #66, #73, #74 e #75; PRs
abertos apenas do Dependabot (#95–#99), sem comentários de revisão —
não bloqueiam esta issue e não foram tocados aqui.

## O que mudou

- **`AGENTS.md` — processo codificado (regras permanentes nº 5–10):**
  conferir PRs/issues/merges de outro agente antes de afirmar estado
  ou refazer trabalho, reconferindo antes de entregar; nenhum agente
  mergeia o próprio PR; issue de tela só fecha com print do dono no
  aparelho real; evidência registrada antes de fechar issue, com
  validação sintética separada de real e o que não pôde rodar
  declarado; dependências bloqueantes explícitas e PRs que editam
  Spec/`docs/changes/` sequenciados (ou ordem de merge declarada);
  backlog local não publicado é publicado antes de issue nova nos
  mesmos arquivos.
- **`AGENTS.md` — corpo corrigido para o estado real:** estrutura
  inclui `jobs/library/sections/setlists/pdf`, `core/observability`,
  `rate_limit`, `job_quota` e `src/tests/`; comandos incluem
  `requirements-dev.txt` e `pytest`; sai a afirmação de que não há
  testes automatizados; fluxo funcional descreve a criação atual
  (`cifra_url` ou `cifra_text` e/ou `youtube_url`, `execution_key`,
  202, rate limit/cota da #65) e o estado `CANCELLED`; schema cita
  Alembic existente; riscos atualizados (idempotência por etapa,
  #64, tablatura simplificada, pinagem na #66).
- **`README.md` corrigido:** entrada é URL da cifra ou texto colado
  e/ou YouTube; sai o estado "issues #3–#9" e o "só YouTube (issue
  #5)"; exemplo de criação com `cifra_url` + `youtube_url`; variáveis
  de rate limit/cota/tetos do yt-dlp (#65) na tabela; desenvolvimento
  cita merge do dono, CI e `docs/changes/`.
- **`src/PROJECT_SPEC.md` reconciliada:** premissa de processo no
  cabeçalho; seção 6 sem a referência à branch do PR do gitleaks;
  seção 7 registra a #65 como mergeada (PR #85); seção 8 lista as
  issues abertas conferidas em 2026-12-25, com dependências
  (#6 destrava a calibração de #8/#19/#24; #64 antes de expor; #75 só
  estudo) e as fechadas #65/#71 com evidência.

Nenhum código foi alterado: é PR de processo e documentação, como a
ordem da #74 prevê. A #74 continua aberta: a etapa seguinte é logs por
allowlist + evento RED com testes; eventos de segurança dependem da
#64, monitoramento ativo depende do deploy (#25) e a decisão sobre
métricas em memória ainda será registrada.

## Validação

- Conferência cruzada dos textos contra o código na `main`
  (`routes.py` para o payload de criação, `track.py` para os estados,
  `config.py` para as variáveis, listagens de `src/app/api`,
  `src/app/core` e `src/tests`) e contra issues/PRs ao vivo.
- Não executado, declarado: `pytest`/`compileall` (nenhum arquivo
  Python mudou; o CI do PR roda os dois), Docker, APIs reais do
  Google e download real — nada disso é exercido por mudança só de
  documentação.

## Checklist OWASP (itens aplicáveis)

- Autenticação/controle de acesso, injeção, SSRF, path traversal,
  subprocessos, headers, limites: sem mudança de código ou de
  comportamento; estado continua o das seções 6–7 da Spec (sem
  autenticação por ora, não expor antes da #64).
- Segredos: nenhum segredo, credencial ou dado pessoal adicionado;
  exemplos usam apenas URLs públicas de formato.
- Dependências: nenhuma alteração; PRs do Dependabot (#95–#99)
  seguem aguardando revisão do dono, sem auto-merge.
- Logs/erros: sem mudança; logs por allowlist + RED são a próxima
  etapa da #74, com testes contra log injection e vazamento.

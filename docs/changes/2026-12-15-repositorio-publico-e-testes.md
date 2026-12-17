# 2026-12-15 — Repositório público para leitura; suíte verde

- Repositório tornado público para leitura a pedido do dono, após
  conferência de segredos versionados (nenhum token/senha real). Sem
  LICENSE: leitura/clone, sem direito de reuso.
- PR #62 mergeado: removidos `__pycache__` versionados, dependências
  leves de teste completas (`requirements-dev.txt`), isolamento de
  testes corrigido; suíte local com 286 testes passando (Python 3.12).
- CI ainda bloqueado: o GitHub App do assistente não tem permissão
  `workflows`; workflow ficou em `docs/ci-workflow.yml` aguardando commit
  do dono.

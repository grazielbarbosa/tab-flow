# 2026-12-16 — Deploy OCI: alinhamento do override ao compose real

PR #63 aberto pela rotina diária: o override/guia de produção presumiam
compose na raiz e dados em `/app/storage`, mas o compose real vive em
`src/` com `STORAGE_ROOT=/storage` — o backup pegaria um volume vazio.
Corrigidos volume (`tabflow_data:/storage` com `!override`), healthcheck
sem `pgrep`, guia para repo público em `src/`, `.gitignore` de configs
locais e teste de regressão de contrato. YAML validado localmente;
Docker/OCI reais não executados. Mergeado pelo dono em 2026-12-17.

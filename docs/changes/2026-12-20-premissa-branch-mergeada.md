# 2026-12-20 — Premissa permanente: branch mergeada deve ser deletada

## O que mudou

- Nova regra permanente nº 4 em `AGENTS.md`: após o merge confirmado,
  deletar a branch mergeada (remota e local, quando aplicável); branch
  com trabalho não mergeado nunca é deletada por esta regra; o registro
  é o commit de merge, o PR e a issue.
- Premissa registrada também no cabeçalho de `src/PROJECT_SPEC.md`
  (regra 1: Spec atualizada no mesmo PR).

## Por quê

Premissa ditada pelo dono em 2026-12-20 para todos os projetos, já
registrada no stage-tones (PR #76), no specify-prove-learn (premissa 16,
PR #21) e no guitar-tone-lab (premissa 31, PR #10). Branches mergeadas
acumuladas viram ruído e escondem o que ainda está em andamento.

## Validação

- Mudança só de documentação; nenhum código alterado, nenhum teste
  aplicável. CI do PR é a conferência automática.

## Pendente

- Limpeza das branches já mergeadas ainda existentes (levantamento na
  issue #71: 40 branches mergeadas) é decisão separada do dono; nada
  foi deletado nesta mudança.

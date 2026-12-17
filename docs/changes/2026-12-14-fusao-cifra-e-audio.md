# 2026-12-14 — Fusão cifra deduplicada + transcrição de áudio

Decisão (épico #1): fundir o protótipo Next.js de cifra deduplicada com o
pipeline Python de transcrição, Python como base. Issues #2–#13 e
#15–#27 criadas em ordem de execução; implementação em paralelo das
independentes, branch + PR por issue, sem merge sem revisão do dono.

Entregue e mergeado neste dia (PRs #14, #28–#61): Spec/README; scraper
educado do Cifra Club (cache 30d, intervalo, teto diário, robots);
parser/dedup por conteúdo; modelo/API das duas URLs; tablatura por
corda/casa; solo pelo stem vocal; Doc estruturado idempotente com
diagramas de acordes; frontend mínimo; transposição/capotraste e tom de
execução; biblioteca com busca; fila (cancelar/reprocessar por etapa);
setlist do culto, edição manual de seções com regeneração do Doc, PDF
imprimível; harmonia estimada; score de qualidade; observabilidade
(logs JSON, /health); Alembic 0001–0004; credenciais Google protegidas;
conformidade Cifra Club/YouTube e retenção; guia de deploy OCI; roteiro
de validação ponta a ponta.

Validação: testes sintéticos/fakes por módulo. Sem validação real ainda
(fetch, Docker, YouTube, Demucs/Basic Pitch, Google) — issue #6.

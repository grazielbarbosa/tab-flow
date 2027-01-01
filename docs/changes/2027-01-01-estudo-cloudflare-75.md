# Estudo de publicação na Cloudflare (issue #75) — 2027-01-01

## O que mudou

- Novo `docs/estudo-publicacao-cloudflare.md`: comparação dos quatro
  caminhos da #75 (A Containers, B Tunnel+Access sobre a OCI,
  C híbrido Worker+D1/R2/Queues+container, D OCI+Caddy) contra o
  workload real, com preços/limites consultados em 2027-01-01,
  matemática de custo em 10/50/200 músicas/mês (USD e BRL a
  R$ 5,71/US$), recomendação, critério de matar/pivotar,
  dependências, issues que nasceriam e checklist OWASP do caminho
  recomendado.
- Spec seção 8 atualizada: estudo entregue aguardando decisão do
  dono; #74 com logs/RED mergeados no PR #103; limite Always Free da
  OCI reduzido para 2 OCPU/12 GB registrado como fato que afeta a
  #25 e o `docs/deploy-oci.md`.

## Por quê / recomendação

Caminho **B (Tunnel + Access sobre a OCI)**: autenticação owner-only
na borda, sem porta de entrada, sem reescrita do Compose e custo
zero nos três cenários. A/C custam ≈ US$ 6,67/mês no cenário base
(50 músicas) e impõem disco efêmero com snapshot beta (A) ou
reescrita de estado/fila (C). D fica como fallback sem domínio.
Alternativa descartada explicitamente: migrar por familiaridade com
a Cloudflare dos outros projetos — aqui o workload pesado e o estado
em volume invertem a conta.

## Validação

- Fontes primárias/docs oficiais consultadas em 2027-01-01 e citadas
  no estudo (Containers pricing/limits/lifecycle/snapshots; planos
  Zero Trust; D1/R2/Queues; Always Free da OCI relido em 2026-12-27).
- Matemática aberta com premissas declaradas (job de 15 min é
  estimativa, não medição).
- **Não executado:** nenhum deploy, provisionamento, conta, gasto ou
  exposição; nenhum teste nos provedores. É estudo, não validação
  real do caminho.

## Pendências / decisão do dono

- Decidir o caminho (recomendado B) ou permanência em D; a #75 só
  fecha com essa decisão registrada e as issues de implementação
  criadas — este PR **não fecha a #75**.
- Se B: domínio na conta Cloudflare (confirmar o existente),
  redimensionar a #25/`docs/deploy-oci.md` para 2 OCPU/12 GB +
  `cloudflared`, e a #64 (token do Access na origem, CSRF/
  TrustedHost) continua bloqueante para expor.
- Piloto de evidência antes de declarar pronto: música real ponta a
  ponta na VM com tempos medidos (#6) e print no aparelho real.

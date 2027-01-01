# Estudo de publicação na Cloudflare (issue #75)

> Estudo e decisão, feito em 2027-01-01 a pedido do dono. **Nenhum
> deploy, gasto, conta nova ou exposição foi feito por este estudo.**
> Preços são de tabela pública consultada em 2027-01-01, não cotação;
> nada foi provisionado nem testado nos provedores. A decisão é do
> dono; este documento recomenda e registra o porquê.

## Workload que qualquer caminho precisa respeitar

- Python 3.11 obrigatório (Basic Pitch 0.4 / `tensorflow<2.15.1`).
- Pipeline pesado: yt-dlp, Demucs, librosa, Basic Pitch, music21,
  ffmpeg; jobs longos (timeout de subprocesso de até 3600 s).
- Hoje: Docker Compose com três serviços (`api` FastAPI, `worker`
  Celery, `redis`), SQLite e volume `storage/` compartilhados,
  credenciais Google em arquivo com permissão restrita, OAuth com
  callback HTTP.
- Sem autenticação própria: expor exige a proteção da #64
  (autenticação/CSRF/TrustedHost) ou equivalente validado na origem.
  Rate limiting/cotas (#65) já mergeados; supply chain é a #66.
- Conformidade (`docs/conformidade.md`): só URL colada pelo usuário,
  sem login/cookies, sem redistribuir cifra/áudio, Doc privado. O
  caminho de publicação não pode afrouxar isso — em especial, nada de
  cache/CDN público sobre respostas da API nem de artefatos.

## Preços e limites consultados (2027-01-01)

### Cloudflare Containers

- Exige **Workers Paid: US$ 5/mês** por conta. Cobrança a cada 10 ms
  de container ativo: CPU pelo uso ativo, memória e disco pelo
  **provisionado** enquanto acordado. Incluído no plano: 25 GiB-h de
  memória, 375 vCPU-min de CPU e 200 GB-h de disco por mês; acima:
  US$ 0,0000025/GiB-s de memória, US$ 0,000020/vCPU-s de CPU,
  US$ 0,00000007/GB-s de disco. Egress: 1 TB incluído (América do
  Norte/Europa), US$ 0,025/GB acima; demais regiões 500 GB incluídos
  e US$ 0,04–0,05/GB.
  Fonte: https://developers.cloudflare.com/containers/platform/pricing/
- Instâncias: `lite` 1/16 vCPU/256 MiB/2 GB até `standard-4`
  4 vCPU/12 GiB/20 GB; `standard-3` é 2 vCPU/8 GiB/16 GB. Tamanho da
  imagem limitado ao disco da instância.
  Fonte: https://developers.cloudflare.com/containers/platform/limits/
- **Todo disco é efêmero por padrão**: ao dormir, a próxima subida usa
  disco novo a partir da imagem. Snapshots de filesystem existem em
  beta público (só política `durable_object`, imutáveis, TTL de
  30 dias renovado a cada restore, sem listagem/exclusão pela API) e
  FUSE para R2 é alternativa declarada sem performance de SSD.
  Fontes: https://developers.cloudflare.com/containers/concepts/architecture
  e https://developers.cloudflare.com/containers/guides/snapshots

### Cloudflare Tunnel + Access (Zero Trust)

- Plano **Free: US$ 0, até 50 usuários**, incluindo Access, Tunnel e
  Gateway; logs retidos por até 24 h. Acima de 50 usuários,
  pay-as-you-go a US$ 7/usuário/mês. Tunnel não tem preço próprio:
  `cloudflared` conecta só de saída, sem porta de entrada aberta nem
  IP público na origem. Limites padrão: 1.000 túneis por conta.
  Fontes: páginas de planos Zero Trust da Cloudflare, conferidas via
  https://leanopstech.com/blog/cloudflare-zero-trust-pricing/ e
  https://www.malilion.com/en/articles/2026-12-14/cloudflare-free-plan-zero-trust
- Exige um domínio na conta Cloudflare para o hostname publicado
  (custo do domínio não cotado neste estudo; se o dono já tem um na
  conta pelos outros projetos, o custo marginal é zero).

### Workers/D1/R2/Queues (caminho híbrido)

- Workers Paid US$ 5/mês inclui 10 M requisições e 30 M CPU-ms;
  D1 inclui 25 bi linhas lidas, 50 M escritas e 5 GB; Queues inclui
  1 M operações; R2 tem free tier próprio de 10 GB-mês, 1 M operações
  classe A e 10 M classe B, sem egress. Nos volumes de uso pessoal
  deste estudo, D1/R2/Queues ficam dentro do incluído: o custo do
  híbrido é o plano + o container do job.
  Conferido via https://cloudsteading.com/pricing/cloudflare-workers
  (valores das docs oficiais, checados em 2026-11-11).

### OCI Always Free (linha de base da #25) — limite mudou

- **O Ampere A1 Always Free foi reduzido à metade em junho/2026**:
  hoje são as primeiras 1.500 OCPU-h e 9.000 GB-h por mês, ou seja
  **2 OCPUs e 12 GB de memória** rodando o mês inteiro (uma VM ou
  duas de 1 OCPU), não mais 4 OCPUs/24 GB. Seguem: 200 GB de block
  storage, 20 GB de object storage e 10 TB de egress/mês. Instância
  Always Free ociosa pode ser recuperada (regra de idle em janela de
  7 dias: CPU p95, rede e — no A1 — memória abaixo de 20%).
  Conferido via https://leanopstech.com/blog/oracle-cloud-always-free-limits/
  e https://freevpslab.com/posts/oracle-always-free/ (docs oficiais
  da Oracle relidas em 2026-12-27).
- **Consequência:** `docs/deploy-oci.md` ainda dimensiona 4 OCPU/24 GB
  e está desatualizado; a #25 precisa redimensionar para 2 OCPU/12 GB
  (Demucs/Basic Pitch em CPU ARM com 2 núcleos: job mais lento, mas
  viável para uso pessoal; medir no piloto).

## Matemática de custo (estimativas declaradas)

Premissas: job médio de **15 min de parede por música** (estimativa,
não medição — o piloto da #6/#25 deve medir); container
`standard-3` (2 vCPU/8 GiB/16 GB) com CPU ativa a ~80% dos 2 vCPU
durante o job; API dormindo/fora do container pesado; câmbio
**US$ 1 = R$ 5,71** (2027-01-01). Custo bruto por música no
Container: memória 2 GiB-h + disco 4 GB-h + CPU 1.440 vCPU-s
≈ **US$ 0,05/música** antes das franquias incluídas.

| Caminho | 10 músicas/mês | 50/mês (base) | 200/mês |
|---|---|---|---|
| A. Containers (tudo na Cloudflare) | US$ 5,00 (R$ 28,55) — dentro das franquias | ≈ US$ 6,67 (R$ 38,09) | ≈ US$ 13,84 (R$ 79,03) |
| B. Tunnel + Access sobre a OCI | US$ 0 (+ domínio, se não tiver) | US$ 0 | US$ 0 |
| C. Híbrido Worker + container do job | ≈ US$ 5,00 (R$ 28,55) | ≈ US$ 6,67 (R$ 38,09) | ≈ US$ 13,84 (R$ 79,03) |
| D. OCI + Caddy/HTTPS (#25 atual) | US$ 0 | US$ 0 | US$ 0 |

Detalhe do cenário base em A/C: memória 100 GiB-h − 25 incluídos =
75 × US$ 0,009 = US$ 0,68; CPU 72.000 − 22.500 vCPU-s incluídos =
49.500 × US$ 0,00002 = US$ 0,99; disco 200 GB-h = franquia exata.
US$ 5,00 + US$ 1,67 = US$ 6,67. Egress desprezível nesses volumes.
Se a API ficar sempre acordada num container `lite`, some a memória
provisionada 24×7 — o desenho certo em A/C é dormir entre jobs.

## Comparação contra o workload

| Critério | A. Containers | B. Tunnel+Access/OCI | C. Híbrido | D. OCI+Caddy |
|---|---|---|---|---|
| Reescrita | Alta: 3 serviços viram 1 container atrás de Worker/DO; Redis/Celery internos ou substituídos | Nenhuma: Compose atual é a origem | A maior: Celery/Redis/SQLite saem, estado vai a D1/R2/Queues | Nenhuma |
| Persistência | Disco efêmero; SQLite/`storage/`/credenciais exigem snapshot beta (TTL 30 d) ou R2/FUSE | Volume da VM, como hoje | D1/R2 (desenhado para isso) | Volume da VM, como hoje |
| Imagem/pipeline | Imagem ≤ disco da instância (16 GB no standard-3): TensorFlow+Demucs+ffmpeg precisam caber e subir a cada despertar | Sem limite novo | Mesmo limite de A no container do job | Sem limite novo |
| Job longo | Sobrevive enquanto o container está acordado; sleep/restart no meio exige retomada por etapa (idempotência já existe) | Como hoje | Como A | Como hoje |
| Autenticação | Access na frente do Worker + validação na origem | **Access owner-only na borda**, sem porta aberta; origem valida o token | Access + Worker | Senha/IP no Caddy (manual) |
| OAuth Google | Callback público ok; credencial persistida é o problema | Callback no hostname do Tunnel; credencial no volume | Credencial vira secret/estado externo | Callback no domínio; credencial no volume |
| Observabilidade | Logs da plataforma + evento RED (#74) | Logs Access (24 h no Free) + `/health` monitorado | Logs da plataforma | Só o que a VM emitir |
| Custo base (50/mês) | ≈ US$ 6,67/mês | US$ 0 | ≈ US$ 6,67/mês | US$ 0 |
| Risco principal | Persistência beta + custo recorrente por nada que B não dê | Depende da VM OCI (idle/capacidade) e de domínio | Regressão no pipeline validado | Borda exposta e auth manual |

## Recomendação

**Caminho B — Tunnel + Access sobre a OCI**, mantendo o Compose atual
como origem e reaproveitando a #25 (que passa a ser "VM OCI +
cloudflared" em vez de "VM OCI + Caddy exposto"). É o único caminho
que entrega autenticação owner-only na borda, sem porta de entrada,
sem reescrita e a custo zero nos três cenários. A e C cobram
US$ 5–14/mês e ainda impõem disco efêmero/snapshot beta ou reescrita
do estado — pagam-se por familiaridade com a plataforma, não por
ganho para um usuário só. D continua válido como fallback se não
houver domínio disponível, com a proteção manual do Caddy.

Access na borda **não dispensa** a #64: a origem deve validar o token
do Access, manter CSRF/TrustedHost, rate limiting por identidade/IP
real atrás do Tunnel (rever `X-Forwarded-For` com proxy confiável) e
`/health`/`/docs` protegidos. O que o B faz é satisfazer a parte
"autenticação antes de expor" com o mesmo padrão dos outros projetos
do dono, sem login próprio para manter.

## Critério de matar/pivotar

- Se não houver domínio utilizável na conta Cloudflare e o dono não
  quiser registrar um: ficar em D (OCI + Caddy com proteção) e fechar
  a #75 sem implementar Cloudflare.
- Se a VM Always Free não for obtida (capacidade A1) ou for recuperada
  por idle repetidamente: reabrir A/C com o custo já calculado, ou
  máquina local atrás do mesmo Tunnel (B sem OCI).
- Se o uso passar de ~200 músicas/mês ou virar multiusuário: refazer
  a matemática — A/C escalam por uso, B/D esbarram nos 2 OCPU/12 GB.

## Dependências e issues que nasceriam do caminho B

- #64 continua bloqueante para expor: validação do token do Access na
  origem, CSRF/TrustedHost e rate limit atrás do Tunnel.
- #66 (pinagem/não-root/Redis com senha) vale igual na VM.
- #25 é reaproveitada e redimensionada: 2 OCPU/12 GB, `cloudflared`
  como serviço, sem Caddy exposto; destino da #25 registrado aqui.
- #6 não bloqueia o estudo; bloqueia declarar a publicação pronta
  (piloto: uma música real ponta a ponta na VM, com tempos medidos e
  print do dono no aparelho real para a tela).
- Issues de implementação sugeridas (criar só após a decisão):
  (1) redimensionar `docs/deploy-oci.md` para 2 OCPU/12 GB + Tunnel;
  (2) validação do JWT do Access + TrustedHost/CSRF na origem (#64);
  (3) monitoramento de `/health` e alerta de anomalia (#74);
  (4) backup do volume/SQLite para fora da VM e teste de restauração.

## Checklist OWASP do caminho recomendado (B)

- Autenticação: Access owner-only na borda + validação do token na
  origem; nenhuma rota pública, incluindo `/health` e `/docs`.
- CSRF/TrustedHost: manter na origem mesmo atrás do Access.
- SSRF/injeção: scraper confinado e subprocessos sem `shell=True`
  já existentes não mudam; Tunnel não afrouxa conformidade.
- Segredos: credenciais Google e `SESSION_SECRET` só na VM, fora do
  git e da imagem; token do Tunnel como segredo do serviço.
- Logs: allowlist + evento RED (#74); logs do Access retidos 24 h no
  Free — não são a fonte de auditoria, o log da aplicação é.
- Rate limit/cotas: #65 mantido, chaveado também na identidade do
  Access quando disponível.
- Dependências: #66 e Dependabot (#73) inalterados.

## Limites deste estudo

Preços de tabela pública em 2027-01-01, sem impostos, sem cotação de
domínio e sem provisionar/testar nada; tempo de job é estimativa
declarada, não medição; limites Always Free e de Containers mudam
sem aviso (o corte do A1 em 2026 é a prova) e devem ser reconferidos
na implementação. Decisão, plano pago e qualquer exposição seguem
exigindo aprovação explícita do dono.

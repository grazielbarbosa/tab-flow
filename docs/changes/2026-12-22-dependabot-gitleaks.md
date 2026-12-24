# 2026-12-22 — Dependabot e preparação do gitleaks (issue #73)

## O que mudou neste PR

- `.github/dependabot.yml`: ecossistemas `pip` em `/src` (cobre
  `requirements.txt` e `requirements-dev.txt`) e `github-actions`,
  cadência semanal, limite de 5 PRs abertos por ecossistema, sem
  auto-merge. PR do Dependabot é revisado e mergeado pelo dono como
  qualquer outro, com atenção às restrições do pipeline de áudio
  (Python 3.11, `tensorflow<2.15.1` via basic-pitch): bump incompatível
  não entra só porque o CI leve passou.
- `src/PROJECT_SPEC.md` atualizada no mesmo PR (regra 1): Dependabot na
  seção 6 e estado das issues na seção 8.

## Publicação do backlog (2026-12-24) — correções factuais declaradas

Este conteúdo foi implementado localmente em 2026-12-22 e publicado em
2026-12-24 sem reimplementar. Na conferência contra a `main` atual
(`0726c02`, a mesma base do patch — aplicação limpa), três fatos do
texto original estavam vencidos e foram corrigidos de forma declarada,
não silenciosa:

- O repositório é **público para leitura desde 2026-12-15**
  (conferido ao vivo: `private: false`), não privado. Logo o secret
  scanning nativo do GitHub **está disponível** e deve ser ligado no
  painel (com push protection, se oferecido), em vez de apenas
  confirmar a indisponibilidade. O gitleaks no CI continua como
  defesa em profundidade e critério de aceite da #73 até o dono
  decidir dispensá-lo.
- A #71 foi **fechada em 2026-12-23** com a evidência do PR #72; a
  seção 8 da Spec registra isso.
- As issues #74 (governança) e #75 (estudo Cloudflare), abertas em
  2026-12-23, e o PR #76 (#65, aguardando merge) entraram na seção 8.
  Ordem de merge declarada: o PR #76 primeiro; este PR depois,
  resolvendo a seção 8 da Spec (ambos a editam) e trocando o estado
  da #65 pelo estado real pós-merge.

## O que NÃO está neste PR (depende do dono)

A integração do agente não tem permissão `workflows`, então o workflow
do gitleaks vai pronto abaixo para o dono commitar **na branch deste
PR** pela interface do GitHub (nunca direto na `main`), como
`.github/workflows/gitleaks.yml`:

```yaml
name: gitleaks

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

permissions:
  contents: read
  pull-requests: read

jobs:
  gitleaks:
    name: gitleaks
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: gitleaks/gitleaks-action@v2
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

Também só pelo dono, no painel (Settings), nesta ordem: ligar
dependency graph, Dependabot alerts, security updates e malware
alerts; ligar o secret scanning nativo e o push protection (repo
público — ver correção de 2026-12-24 acima); ligar "Automatically
delete head branches"; e, por
último (depois do check do gitleaks verde num PR), criar o ruleset
"Protect main" Active na default branch, com restrict deletions, block
force pushes, PR obrigatório com 0 aprovações e os checks
`compileall + pytest (deps leves)` e `gitleaks` obrigatórios.

## Scan do histórico

- Preliminar, em 2026-12-22, sobre o histórico local da `main`
  (218 commits): busca por padrões de chave privada, chave de API do
  Google, token do GitHub, chave AWS e token Slack no diff completo —
  **nenhum achado**.
- Isso **não** substitui o scan único do histórico completo com
  gitleaks pedido na issue (a ferramenta não está disponível no
  ambiente do agente). O scan oficial roda com `fetch-depth: 0` no
  primeiro push/PR após o workflow entrar, e o resultado deve ser
  registrado na issue #73. Se houver achado: parar, rotacionar o
  segredo e abrir issue própria — reescrever histórico está fora de
  escopo.

## Validação

- YAML do `dependabot.yml` conferido por parser.
- Nenhum código de aplicação alterado; testes não aplicáveis a este PR
  (o CI roda compileall + pytest no PR como sempre).
- Não executado/declarado: primeira execução do Dependabot (só após o
  merge, registrar na issue), workflow do gitleaks (aguarda o dono),
  toggles de painel e ruleset (aguardam o dono).

## Checklist OWASP (regra 3 do AGENTS.md)

- Autenticação/acesso: sem mudança na aplicação (#64); ruleset protege
  a `main` contra push direto/force push/deleção.
- Injeção/SSRF/path traversal/subprocessos: sem superfície nova.
- Segredos: é o objeto — detecção contínua via secret scanning
  nativo (repo público) + gitleaks no CI como defesa em profundidade.
- Dependências: detecção/atualização via Dependabot; pinagem/lock,
  container não-root, Redis com senha e Actions por SHA continuam
  sendo a #66 (coordenação: quem executar a segunda confere a
  primeira).
- Headers/limites/exposição: sem mudança.

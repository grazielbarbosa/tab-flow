# Controle de acesso na origem (issue #64) — 2027-01-02

## O que mudou

- Novo `src/app/core/access_control.py` (middleware ASGI puro, dentro
  dos headers de segurança e fora de sessão/rate limit):
  - **TrustedHost sempre ativo**: `Host` fora de `TRUSTED_HOSTS`
    (padrão `localhost,127.0.0.1`) é recusado com 400 — anti DNS
    rebinding também no uso local.
  - **CSRF sempre ativo**: método mutável com `Origin` de outra
    origem, `Origin: null` ou `Sec-Fetch-Site: cross-site` é 403.
    `ALLOWED_ORIGINS` aceita origens extras explícitas. Sem `Origin`
    (cliente não-navegador) segue — exposto, quem barra é o JWT.
  - **JWT do Cloudflare Access na origem** quando
    `CF_ACCESS_TEAM_DOMAIN`+`CF_ACCESS_AUD` estão configurados:
    validação RS256 contra o JWKS do team domain (cache de 1h,
    atualização forçada em `kid` desconhecido, teto de tamanho e
    timeout na busca), `iss`/`aud`/`exp`/`nbf` conferidos, allowlist
    opcional de e-mails (`CF_ACCESS_ALLOWED_EMAILS`). Vale para
    **toda** rota, sem exceção pública (`/health` e `/docs`
    incluídos). Sem token/inválido: 401 genérico; e-mail fora da
    allowlist: 403; JWKS indisponível sem cache: 503 — fecha, nunca
    abre. Algoritmo fixo em RS256 (token não escolhe `alg`).
  - **Evento de segurança no log** em toda recusa:
    `event=security_refusal` com `reason` categórico novo na allowlist
    de campos (`untrusted_host`, `csrf_*`, `access_*`), sem host,
    origin, e-mail ou token — fecha os eventos de segurança que
    restavam da #74.
- `config.py`: novas variáveis (`TRUSTED_HOSTS`, `ALLOWED_ORIGINS`,
  `DOCS_ENABLED`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`,
  `CF_ACCESS_ALLOWED_EMAILS`, `REQUIRE_ACCESS_AUTH`) com validação
  fail-closed — configuração parcial do Access, allowlist sem Access
  ou `REQUIRE_ACCESS_AUTH=true` sem team+AUD recusam a subida.
- `/docs`, `/redoc` e `/openapi.json` **desligados por padrão**
  (`DOCS_ENABLED=true` só local ou atrás do Access).
- `cryptography` vira dependência explícita (`requirements.txt` e
  `requirements-dev.txt`): é quem verifica a assinatura do JWT.
- Spec (seções 5, 7 e 8 — incluindo o estado real da #75 decidida e
  das issues #105/#106), `AGENTS.md` e `.env.example` atualizados no
  mesmo PR. Testes novos em `src/tests/test_access_control.py`
  (17 testes; chave RSA/JWKS gerados no teste, sem rede) e
  `TRUSTED_HOSTS` de teste no `conftest.py` (Host `testserver` só no
  ambiente de teste).

## Por quê

A #64 é bloqueante para expor e o ajuste pós-#75 (caminho B aprovado
pelo dono em 2027-01-01) deixou explícito: Access na borda não
dispensa validação na origem. TrustedHost/CSRF valem já no uso local
em loopback (site malicioso no navegador do dono disparando POST para
`localhost:8000` era o achado alto da auditoria OWASP de 2026-12-17).
Alternativa descartada: sessão própria/login na API — o desenho
aprovado é owner-only atrás do Access; login próprio duplicaria
identidade sem necessidade e viraria superfície nova para manter.

## Validação

- Sintética: `python -m compileall -q app` limpo e suíte completa
  verde — **375 testes** (358 anteriores + 17 novos), incluindo 401
  sem token em rota mutável e `/health`, CSRF barrado com Origin
  estranha, host estranho 400, token expirado/aud/iss errados,
  `alg=none`, `kid` desconhecido, assinatura adulterada, e-mail fora
  da allowlist 403, JWKS fora do ar 503 e configuração parcial
  recusada. Ambiente: Python 3.12 + venv com `requirements-dev.txt`
  (o CI roda 3.11; código sem recurso exclusivo de versão).
- **Não executado / não provado:** validação contra um Access real
  (team domain, AUD e hostname público são do dono e entram no
  deploy #25), Docker/Compose, e o comportamento atrás do Tunnel
  (`X-Forwarded-For` do rate limit segue para rever no deploy, como
  registrado na Spec). Por isso este PR **não fecha a #64**: ela fecha
  com a evidência do Access real configurado (`REQUIRE_ACCESS_AUTH=
  true`, hostname público em `TRUSTED_HOSTS`) e requisição sem token
  recusada no serviço publicado.

## Checklist OWASP (este PR)

- Autenticação/controle de acesso: JWT do Access validado na origem,
  fail-closed, sem rota pública quando configurado.
- CSRF/DNS rebinding: Origin/Sec-Fetch-Site + TrustedHost.
- Injeção/SSRF/path traversal: sem entrada nova; busca do JWKS só no
  host derivado do team domain validado por regex, com teto/timeout.
- Segredos: nenhum versionado; AUD/team domain são configuração, não
  segredo, e ficam vazios no `.env.example`.
- Logs/erros: recusa genérica ao cliente; log só com categoria.
- Headers/cache: recusa sai com headers de segurança e `no-store`.
- Dependências: `cryptography` explícita; pin/lock segue na #66.
- Achado fora de escopo: nenhum novo; rate limit atrás do Tunnel
  (`X-Forwarded-For`/identidade) já estava registrado na #64/Spec
  para o deploy.

## Pendências

- Dono/deploy (#25): criar a aplicação Access, preencher
  `CF_ACCESS_TEAM_DOMAIN`/`CF_ACCESS_AUD`/`TRUSTED_HOSTS` (hostname
  público) e `REQUIRE_ACCESS_AUTH=true`, validar 401 sem token no
  serviço publicado e registrar a evidência para fechar a #64.
- #66 (pin/lock, não-root, Redis com senha, Actions por SHA) e #73
  (passos do dono) seguem como endurecimento antes/depois de expor.

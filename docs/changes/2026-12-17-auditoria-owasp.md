# 2026-12-17 — Auditoria OWASP e correções de baixo risco

Auditoria OWASP Top 10/ASVS a pedido do dono. Achado principal: API sem
autenticação — crítica ao expor na internet, alta mesmo em LAN (Compose
publicava em todas as interfaces). Correções de baixo risco no PR #67
(aguardando revisão, CI verde, 330 testes): redirect do scraper só para
HTTPS/hosts permitidos com tetos de leitura; headers de segurança e
`no-store`; recusa de subida com `SESSION_SECRET` fraco/padrão; limites
de payload; yt-dlp `--no-playlist`/`--`; confinamento de caminhos sob
`STORAGE_ROOT`; Compose local só em `127.0.0.1`; Spec ganhou seção de
segurança. Decisões maiores em issues: #64 autenticação/CSRF/TrustedHost
e health/docs protegidos; #65 rate limiting/cotas; #66 pinagem de
dependências, container não-root, Redis com senha, Actions por SHA.

# 2026-12-24 — Segredo de teste obviamente fake

Varredura de exposição do repositório público (histórico completo, 250
commits): nenhum segredo real versionado. Único achado menor: o
`session_secret` do teste "segredo forte aceito"
(`src/tests/test_security_owasp.py`) tinha aparência aleatória, o que
gera falso positivo em scanner de segredos e dúvida em revisão.

Troca por valor obviamente fake, longo o bastante para passar na
validação de força (>= 32 caracteres, sem marcador de placeholder).
Sem mudança de comportamento; checklist OWASP: nenhum segredo real
envolvido, nada a rotacionar por este PR — se o valor antigo já foi
usado em ambiente real, a rotação é decisão/ação do dono fora daqui.

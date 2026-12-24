# 2026-12-24 — Teto do numpy por Python 3.11

O PR #88 do Dependabot (numpy>=2.5.5) quebrou o CI na instalação:
numpy 2.5+ exige Python >=3.12, e o projeto é fixo em 3.11 pela
restrição basic-pitch/tensorflow<2.15.1. Não é quebra de código nem
de teste — é incompatibilidade de versão do interpretador.

Correção: `numpy>=1.26,<2.5` em `src/requirements-dev.txt` (a linha
2.4.x é a última compatível com 3.11) e `ignore` do numpy >=2.5 no
Dependabot, para não repropor o mesmo bump toda semana. Revisitar
quando o projeto subir de Python. Checklist OWASP: sem impacto de
segurança; teto documentado em vez de bump silencioso.

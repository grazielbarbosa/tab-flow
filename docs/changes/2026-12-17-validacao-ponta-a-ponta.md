# 2026-12-17 — Validação ponta a ponta com música real (issue #6)

Primeira execução do pipeline fora de testes sintéticos, autorizada pelo
dono do repositório. Música: "Colossenses e Suas Linhas de Amor" —
fhop music/Marco Telles (YouTube `MeX0yHMs9Nk`, 495 s) e a página da
cifra no Cifra Club fornecida pelo usuário. Ambiente: sem Docker,
Python 3.12.3, venv local, ~7,8 GB de RAM, ffmpeg do sistema. Áudio e
stems foram descartados ao fim; nenhuma cifra foi redistribuída.

## Resultado por etapa

| Etapa | Resultado | Tempo |
|---|---|---|
| Instalação deps leves + yt-dlp | ok | 1m27s |
| `pip install -r src/requirements.txt` (Python 3.12) | **falhou**: basic-pitch 0.4 exige `tensorflow<2.15.1` (sem wheel p/ 3.12); o resolver regrediu para versões antigas e quebrou | ~1m30s até o erro |
| Demucs/librosa/music21/uvicorn/alembic | ok (torch com dependências CUDA: venv de 6,4 GB) | 22m54s |
| Basic Pitch | ok via backend ONNX (`--no-deps` + onnxruntime), desvio declarado | ~40s |
| (a) Scraper da cifra | **HTTP 403** (Akamai) já no robots.txt; erro fechado, sem disfarce — cifra real não obtida | 2,2s |
| (b) Parser/dedup | ok com fixture sintética (seções deduplicadas, repetição vira marcação) | <0,01s |
| (c) yt-dlp download | ok, WAV de 91 MB (após apontar a CA do ambiente; sem `--no-check-certificates`) | 14,6s |
| (d) Demucs HTDemucs | ok, 4 stems de 84 MB; RSS ~2,2 GB | 24m52s |
| (e) librosa BPM + Basic Pitch + music21 | ok: BPM 130,8; MIDI baixo 54 KB/1.928 notas, other 33 KB/4.815 notas; 2 `.mxl` gerados | 2m27s |
| (f) Solo pelo stem vocal | 3 candidatos (60,5–74,3s; 139,0–163,5s; 461,3–474,0s), confiança baixa; sem cifra, `insertion_index=0` | incluso nas análises (14,9s) |
| (g) Harmonia | tom detectado D maior (confiança 0,53; alternativa G); 257 segmentos de acorde (supersegmentado) | incluso |
| (h) Qualidade | baixo 75,8 (boa); other 42,9 (ruim) — elo fraco manda | incluso |
| (i) Documento estruturado + PDF local | ok com cifra fixture + tablaturas reais: Doc de 70.207 caracteres, PDF de 15 páginas/23 KB | <0,1s |
| Google OAuth/Docs/Drive | **não executado**: sem `client_secret.json`/token neste ambiente | — |
| Testes automatizados | 292 passando antes, 298 depois das correções abaixo | ~8s |

## Bugs encontrados e corrigidos neste PR

1. **Tablatura falhava inteira nos dois stems.** Outliers do Basic
   Pitch (baixo MIDI 23/74; "other" com acorde de 8 notas e pitch até
   103) faziam `generate_tablature` levantar `TablatureError` e o Doc
   recebia só "(tablatura não gerada: ...)". Correção: sanitizar por
   ataque em `format_tabs` (omitir fora do alcance/excedente, com
   rodapé declarando quantas notas foram omitidas: 15 no baixo, 26 no
   other nesta música).
2. **Tablatura numa linha só por corda** (7.859 caracteres no stem
   other) estourava Doc/PDF. Correção: quebra em sistemas de largura
   limitada em `generate_tablature` (`max_line_chars=100`).
3. **Basic Pitch sem MIDI passava em silêncio**: a CLI captura a
   própria exceção e sai com código 0. Correção: `transcribe_stems`
   exige MIDI gerado por stem e levanta erro explícito.
4. **Subprocessos dependiam do PATH** (`python`, `yt-dlp`). Correção:
   `sys.executable -m yt_dlp` e `-m demucs.separate`.

## O que não foi validado (e por quê)

- Cifra real da música: 403 do Cifra Club neste ambiente (IP de
  datacenter). Pela regra de conformidade, 403 é final — o caminho é
  colar o texto manualmente. Parser/dedup/documento foram validados
  com fixture.
- Publicação no Google: sem credenciais OAuth disponíveis aqui.
- Calibração de solo/harmonia/qualidade/BPM: depende do ouvido do
  usuário comparando com a música (issues #6/#8/#19/#24 seguem
  abertas).
- Docker Compose/OCI: fora do escopo deste ambiente; o Dockerfile usa
  Python 3.11, onde o `requirements.txt` deve resolver (não provado
  aqui).

## Segurança (OWASP)

Checagem de código contra o OWASP Top 10 feita nesta validação; os
achados e correções de baixo risco estão na branch/PR paralela de
segurança (`seguranca-owasp-2026-12-17`), para não duplicar. Pontos
fortes confirmados: allowlist https de hosts, subprocess sem shell,
logs com redação de segredos, token Google com permissão 600, escopos
OAuth mínimos, frontend sem `innerHTML`.

# 2026-12-17 — Validação real com "Colossenses e Suas Linhas de Amor" (#6)

Primeira execução real do pipeline (sem Docker, Python 3.12 + venv),
música fornecida pelo dono. Rodou de verdade: yt-dlp (14,6s), Demucs
HTDemucs (24m52s, 4 stems), BPM 130,8, Basic Pitch via ONNX (o caminho
oficial exige TensorFlow sem wheel para Python 3.12 — projeto é 3.11),
music21 gerando 2 `.mxl`, solo pelo stem vocal (3 candidatos:
60,5–74,3s; 139,0–163,5s; 461,3–474,0s, confiança baixa), harmonia
(D maior, confiança 0,53, 257 segmentos — supersegmentado), qualidade
(baixo 75,8 boa; other 42,9 ruim), documento + PDF local (15 páginas).

Não rodou: cifra real (HTTP 403 do Cifra Club neste ambiente; pela
conformidade 403 é final — parser/dedup/Doc validados com fixture),
publicação Google (sem credenciais OAuth aqui), Docker/OCI e build
Python 3.11. Calibração de solo/harmonia/qualidade/BPM depende do ouvido
do dono.

Bugs reais corrigidos no PR #68 (aguardando revisão): tablatura falhava
inteira com outliers do Basic Pitch (sanitização por ataque com rodapé
declarando omissões), tablatura numa linha só estourando Doc/PDF (quebra
em sistemas), Basic Pitch sem MIDI em silêncio (erro explícito),
subprocessos dependentes do PATH (`sys.executable -m ...`). Suíte:
292 → 298 testes. Registro completo na issue #6.

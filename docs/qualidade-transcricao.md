# Qualidade da transcrição — como usar na validação (#6)

A issue #24 entrega `src/app/services/transcription_quality.py`: um módulo
puro que recebe as notas detectadas pelo Basic Pitch e devolve métricas,
score 0–100 (faixas **boa ≥ 75**, **revisar 50–74**, **ruim < 50**) e avisos
em pt-BR. Ele não ouve o áudio nem julga "está certo" — mede sinais
objetivos de transcrição quebrada, para a validação da #6 não depender só
de impressão ao ouvir/comparar a tablatura.

## Na validação da #6 (música de referência)

1. Rode o pipeline na música de referência (YouTube + cifra) e guarde, por
   stem transcrito (guitarra, baixo etc.):
   - as notas detectadas (pitch MIDI, início/fim em segundos e, se o Basic
     Pitch expuser, a confiança/amplitude por nota);
   - a duração do áudio/stem em segundos;
   - opcionalmente, a linha do tempo de acordes da cifra: intervalos
     `[início, fim)` em segundos com o acorde vigente. Na primeira passada
     pode ser manual (marcar as trocas de acorde ouvindo a música); depois,
     o alinhamento automático pode alimentar o mesmo formato (`ChordSpan`).
2. Avalie cada stem separadamente — guitarra e baixo têm alcances e
   densidades diferentes:

   ```python
   from app.services.transcription_quality import (
       BASS_RANGE, ChordSpan, QualityThresholds, evaluate_transcription,
   )

   report = evaluate_transcription(
       notes,                              # DetectedNote ou dicts
       audio_duration_s=duration_s,
       chords=[ChordSpan(0.0, 12.4, "G"), ChordSpan(12.4, 24.0, "Em")],
       thresholds=QualityThresholds(),     # guitarra; baixo: instrument_range=BASS_RANGE
   )
   print(report.summary())   # score, faixa e avisos
   data = report.to_dict()   # JSON-serializável, para guardar junto do run
   ```

3. Registre no relatório da #6, por stem: score/faixa, subscores
   (`plausibilidade`, `cobertura`, `densidade`, `confianca`, `harmonia`),
   os avisos e a sua avaliação ouvindo o trecho. É esse par
   (métrica × ouvido) que calibra os limiares.

## O que medir e o que cada sinal indica

| Métrica | Sinal de problema | Causa provável |
| --- | --- | --- |
| `very_short_ratio` (< 50 ms) | > 10% das notas | artefato do transcritor; subir limiar de detecção ou filtrar notas curtas |
| `very_long_ratio` (> 4 s) | > 5% | vazamento de voz/outro instrumento no stem, reverb sustentando |
| `out_of_range_ratio` | qualquer nota fora de E2–E6 (guitarra) | oitava errada ou stem trocado |
| `leap_ratio` (saltos > 12 semitons na linha principal) | > 10% das transições | notas espúrias/oitavas trocadas |
| `duplicate_ratio` (mesmo pitch sobreposto) | > 5% | harmônico detectado como nota |
| `max_polyphony` | > 6 na guitarra | harmônicos ou outro instrumento no stem |
| `coverage_ratio` / `longest_silence_s` | cobertura < 25% | stem baixo demais, instrumento não toca o tempo todo, trecho errado |
| `notes_per_minute` | < 10 ou > 600 | transcrição esparsa demais ou excesso de notas espúrias |
| `confidence_mean` / `low_confidence_ratio` | média < 0,6 | detecção fraca (stem sujo, volume baixo) |
| `harmonic.outside_chord_duration_ratio` | > 40% do tempo fora dos acordes | transcrição ruim **ou** tom/alinhamento da cifra não bate com o áudio |

Notas de passagem fora do acorde são normais em melodia/solo: a harmonia
tolera até 25% do tempo fora antes de penalizar. Cobertura também não é
"quanto maior, melhor": entre 40–95% é plena; acima de 98% sem respiro
sugere ruído contínuo detectado como nota.

## Limiares iniciais a calibrar

Todos vivem em `QualityThresholds` (não espalhados pelo cálculo):

- notas muito curtas < 50 ms, curtas < 100 ms, muito longas > 4 s;
- salto implausível > 12 semitons, grave > 19;
- densidade plausível entre 10 e 600 notas/min;
- polifonia máxima 6 (guitarra) — ajustar para baixo/teclado;
- confiança baixa < 0,5;
- faixas do score: boa ≥ 75, revisar ≥ 50.

Calibração sugerida na #6: rode em pelo menos uma música conhecida e bem
tocada (esperado: faixa "boa") e, se possível, num trecho sabidamente
problemático (stem com vazamento, solo rápido). Se a música boa cair em
"revisar", olhe qual subscore puxou para baixo e ajuste **aquele** limiar,
registrando o antes/depois neste documento. Não ajuste o score para
"passar" sem ouvir: o objetivo é o score prever a sua avaliação, não o
contrário.

## Integração futura (fora desta issue)

- Gravar `report.to_dict()` por stem junto do resultado do pipeline e
  mostrar score/avisos no frontend ao lado dos links do Doc/MusicXML.
- Usar a faixa "ruim" como gatilho para sugerir reprocessar com outro
  limiar do Basic Pitch ou reavaliar o uso de API paga (decisão registrada
  no épico #1: só se a qualidade local não bastar — é este score, medido
  na #6, que dá o critério).

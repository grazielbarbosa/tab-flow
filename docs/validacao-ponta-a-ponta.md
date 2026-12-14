# Validação ponta a ponta — issue #6

Roteiro para validar o TabFlow com uma música real, do `docker compose up`
ao Google Doc conferido no culto. É a primeira vez que Cifra Club, YouTube,
Demucs, Basic Pitch, music21 e Google rodam de verdade — até aqui tudo foi
testado com fakes/sintéticos. Reserve uma sessão sem pressa (o primeiro
build baixa dependências pesadas e o Demucs leva minutos por música).

> ⚠️ Conferir no repositório real antes de começar: nomes de serviços do
> `docker-compose.yml`, caminho do `.env`/`client_secret.json` (o README
> indica `src/`) e se o frontend está em `http://localhost:8000/`. Este
> roteiro usa os comandos do README e os endpoints entregues nas issues
> #5, #12, #16–#22, #26 e nas integrações seguintes.

## 1. Pré-requisitos

- [ ] Docker com engine Linux em execução e espaço em disco (imagens +
      modelos do Demucs/Basic Pitch + stems: vários GB).
- [ ] Repositório atualizado na `main` (todos os PRs mergeados).
- [ ] `.env` criado a partir do `.env.example`, com `SESSION_SECRET`
      gerado (comando no próprio exemplo) — nunca versionar.
- [ ] Credenciais do Google conforme `docs/credenciais.md`: projeto no
      Google Cloud, APIs Docs/Drive habilitadas, `client_secret.json` no
      caminho esperado, redirect URI
      `http://localhost:8000/api/auth/google/callback` cadastrado.
      Atenção ao alerta do doc: app em modo de teste expira o refresh
      token em 7 dias.
- [ ] **Música de referência** escolhida: uma que você toca no culto, com
      - link do YouTube (versão com solo instrumental claro, se possível);
      - link da cifra no Cifra Club **ou** texto da cifra para colar
        (aba manual);
      - tom conhecido e estrutura conhecida (onde entra refrão, ponte e
        solo) — é o gabarito da conferência.
- [ ] Cronômetro/relógio para anotar tempos na tabela de registro (§4).

## 2. Passo a passo

### Subida e autorização

1. Subir a stack (a partir de `src/`, conforme o README):
   `docker compose up --build`. Anotar tempo do primeiro build e qualquer
   erro de dependência (wheels de Demucs/Basic Pitch são o risco nº 1).
2. Conferir `GET http://localhost:8000/health` — esperado `ok` (banco +
   worker respondendo). Se `degraded`, o worker não subiu; se `down`,
   o banco não respondeu.
3. Abrir `http://localhost:8000/` — formulário com abas URL/Colar cifra,
   biblioteca e setlist devem carregar.
4. Autorizar o Google: `GET /api/auth/google`, seguir a URL retornada,
   concluir o consentimento. Conferir `GET /api/auth/google/status`
   (autenticado, sem expor token) e que o arquivo de credenciais foi
   criado com permissão restrita (600).

### Música só com cifra (caminho curto primeiro)

5. Criar a música só com a cifra (URL do Cifra Club ou texto colado),
   informando um **tom de execução diferente** do original para exercitar
   a transposição. Acompanhar o status na tela até concluir.
6. Abrir o Google Doc gerado e conferir, item a item:
   - [ ] título `Artista - Música`;
   - [ ] cabeçalho com artista, música, tom (de execução) e link;
   - [ ] fonte Roboto Mono em tudo, acordes alinhados sobre a letra;
   - [ ] acordes e título em negrito;
   - [ ] seções deduplicadas: refrão repetido aparece por extenso uma
         vez e depois só como marcação `[Refrão]`;
   - [ ] contracanto entre parênteses preservado;
   - [ ] acordes transpostos corretamente para o tom de execução e
         sugestão de capotraste registrada;
   - [ ] seção `[Acordes]` com diagramas dos acordes usados;
   - [ ] **nenhum timestamp** no documento.
7. Baixar o PDF (`GET /api/tracks/{id}/pdf` ou botão na biblioteca) e
   conferir fonte grande, alinhamento e quebra de página no tablet/celular.

### Música com YouTube (pipeline completo)

8. Criar a mesma música (ou outra) com cifra + YouTube. Acompanhar as
   etapas na tela e em `GET /api/queue` (posição, tempos) e nos logs
   JSON do worker (`docker compose logs -f` no serviço do worker —
   conferir o nome do serviço no compose). Anotar o tempo de cada etapa:
   download, separação (Demucs), transcrição (Basic Pitch), publicação.
9. Ao concluir, conferir no Doc e no `GET /api/tracks/{id}`:
   - [ ] `[Tablatura]` presente e tocável (conferir um trecho conhecido
         no instrumento);
   - [ ] `[Solo]` inserido na posição certa da sequência (comparar com
         o gabarito; anotar desvio em seções/segundos);
   - [ ] `harmony_report`: tom detectado × tom da cifra, acordes
         estimados × acordes da cifra, divergências apontadas;
   - [ ] `quality_report`: score/banda por stem e avisos — conferir se
         batem com a audição da tablatura;
   - [ ] MusicXML `.mxl` no Google Drive e link na tela.
10. Repetir a criação com as mesmas URLs: deve reaproveitar a música
    existente, sem duplicar Doc nem uploads.

### Setlist, edição e fila

11. Na tela, criar uma setlist do culto com 2–3 músicas da biblioteca,
    reordenar, definir tom de execução/capo de um item e gerar o
    documento do culto: conferir índice numerado, transposição e
    cabeçalho com capo/formas.
12. Editar as seções de uma música (`PUT /api/tracks/{id}/sections` ou
    tela, se houver): renomear uma seção e mover uma marcação de solo.
    Conferir que o Doc foi **regenerado substituindo** o conteúdo (sem
    texto duplicado/anexado) e mantendo tablatura e `[Solo]`.
13. Cancelamento: criar uma música com YouTube e cancelar durante a
    separação/transcrição. Esperado: status `CANCELLED`, sem publicar
    Doc novo, sem virar `FAILED`.
14. Reprocesso: reprocessar a música cancelada/concluída por etapa
    (`cifra`, `audio`, `publicacao`) e conferir que cada uma reaproveita
    o cache e não duplica Doc/uploads. Republicação deve manter
    tablatura e `[Solo]`.
15. Retry sem duplicar: forçar uma falha transitória (ex.: derrubar a
    rede por alguns segundos na publicação, ou matar o worker no meio e
    subir de novo) e conferir que a retomada reutiliza o mesmo Doc e os
    mesmos uploads `.mxl`.

## 3. O que anotar para calibração

- **Solo (#8):** posição detectada × real, falsos positivos (pausa de voz
  marcada como solo) e falsos negativos (solo não marcado). Se errar,
  anotar o trecho e o RMS aproximado para ajustar limiares de
  `solo_detection`/`solo_pipeline`.
- **Harmonia (#19):** tom detectado, confiança, alternativa (relativo
  maior/menor?) e acordes divergentes — decide se a conferência é útil
  ou só ruído.
- **Qualidade (#24):** score/banda × sua avaliação de ouvido da
  tablatura, por stem. Registrar métrica × ouvido conforme
  `docs/qualidade-transcricao.md` para calibrar os limiares.
- **Tempos:** duração de cada etapa e da música — base para decidir
  hardware/OCI e timeouts.

## 4. Tabela de registro

Preencher durante a sessão (copiar para uma planilha/nota):

| # | Etapa | Esperado | Observado | Tempo | Erro/observação |
|---|-------|----------|-----------|-------|-----------------|
| 1 | Build + compose up | serviços sobem | | | |
| 2 | `/health` | `ok` | | | |
| 3 | Autorização Google | status autenticado | | | |
| 4 | Só cifra → Doc | dedup/negrito/diagramas | | | |
| 5 | PDF | legível no tablet | | | |
| 6 | Download YouTube | áudio baixado | | | |
| 7 | Demucs | stems gerados | | | |
| 8 | Basic Pitch + tabs | tablatura tocável | | | |
| 9 | Solo | `[Solo]` na posição certa | | | |
| 10 | Harmonia | tom/acordes conferem | | | |
| 11 | Qualidade | score bate com o ouvido | | | |
| 12 | Publicação Google | Doc + `.mxl`, sem duplicar | | | |
| 13 | Setlist | documento do culto ok | | | |
| 14 | Edição + regeneração | Doc substituído | | | |
| 15 | Cancelar/reprocessar | estados corretos | | | |
| 16 | Retry | sem duplicar Doc/uploads | | | |

## 5. Critérios de aceite

- **#6 (pipeline real):** música de referência processada de ponta a
  ponta sem intervenção manual no código; Doc conferido item a item
  (§2.6/§2.9); tempos registrados; falhas encontradas viram issues
  próprias com log anexado.
- **#8 (solo):** `[Solo]` na seção correta da música de referência (ou
  desvio documentado e limiar ajustado); sem falso positivo gritante.
- **#19 (harmonia):** tom detectado igual ao da cifra (ou relativo
  apontado como alternativa) e divergências de acordes coerentes com a
  audição; relatório útil como conferência.
- **#24 (qualidade):** banda do score (boa/revisar/ruim) compatível com
  a avaliação de ouvido nos dois stems; limiares iniciais confirmados
  ou ajustados com registro.

Fechar cada issue só com a linha correspondente da tabela preenchida.

## 6. Problemas prováveis e onde olhar

| Sintoma | Onde olhar primeiro |
|---|---|
| Build quebra em dependência de áudio | log do build; versão de Python/wheels (ARM × x86) |
| `/health` degraded | worker não subiu: logs do serviço worker, Redis |
| Fila parada (PENDING eterno) | `GET /api/queue`, logs JSON do worker por `track_id` |
| Erro de autorização Google | `docs/credenciais.md`; redirect URI; token de teste expirado (7 dias) |
| Scraper 403/429 | erro tipado na tela; cache/rate-limit — não tentar disfarce, usar cifra manual |
| Download do YouTube falha | mensagem pública na tela + log redigido; vídeo restrito falha por desenho (sem cookies) |
| Demucs lento/OOM | tempo/memória do worker; limites no compose de produção (`deploy/`) |
| Doc sem tablatura/`[Solo]` | música antiga (antes da persistência): reprocessar `audio` |
| Status oscila ao cancelar no áudio | conhecido: checagem é entre etapas; não deve publicar nem concluir |

Logs são JSON com correlação `track_id`/`task_id`/`request_id` — filtrar
por `track_id` reconstrói a história da música (ver
`docs/observabilidade.md`). Segredos são redigidos nos logs; mesmo
assim, não colar log bruto em issue pública sem revisar.

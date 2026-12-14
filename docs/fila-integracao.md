# Integração da issue #22 — cancelar / reprocessar / fila

Entrega local (sem escrita no GitHub): `src/app/api/jobs.py` +
`src/tests/test_jobs.py`. Abaixo, tudo que a integração precisa tocar nos
arquivos existentes.

## 1. Modelo (`src/app/models/track.py`)

```python
class TrackStatus(str, enum.Enum):
    ...
    CANCELLED = "CANCELLED"   # novo

class Track(Base):
    ...
    celery_task_id: Mapped[str | None] = mapped_column(
        String, nullable=True, index=True
    )
```

Impacto do novo status:

- **SQLite (atual):** o SQLAlchemy cria a coluna do enum como
  `VARCHAR + CHECK (status IN (...))`. Banco já criado **rejeita**
  `CANCELLED` mesmo com o enum atualizado no código — a migração leve
  (`ensure_schema`) não recria a tabela. É preciso recriar a tabela
  `tracks` (copiar dados) ou adotar o Alembic da issue #13 com
  `batch_alter_table`. Em banco novo, funciona direto.
- **Postgres (se um dia):** `ALTER TYPE trackstatus ADD VALUE 'CANCELLED'`.
- Frontend: tratar `CANCELLED` como terminal (parar o polling, rótulo
  "Cancelado") — hoje o polling para em `COMPLETED`/`FAILED`.
- `TrackResponse`/`step` já expõem o valor novo sem mudança.

Coluna nova: adicionar `"celery_task_id": "VARCHAR"` ao
`_ADDED_COLUMNS` de `src/app/core/database.py` (migração leve cobre).

## 2. Onde gravar o `celery_task_id`

1. **Criação** (`api/routes.py::create_track`): capturar o retorno do
   `send_task` e persistir:
   ```python
   result = celery_app.send_task("app.worker.tasks.process_track_pipeline", args=[track.id])
   track.celery_task_id = result.id
   db.commit()
   ```
2. **Reprocessamento**: já feito em `jobs.reprocess_track`.
3. **Worker** (defensivo, cobre retry e reenfileiramento manual):
   no início de `process_track_pipeline`, gravar
   `track.celery_task_id = self.request.id`. Retry do Celery mantém o
   mesmo id por padrão, então o valor segue válido entre tentativas.
4. Não limpar ao concluir: o id antigo é inofensivo (cancel só age em
   estado ativo) e serve de auditoria.

## 3. Worker (`src/app/worker/tasks.py`)

Assinatura nova: `process_track_pipeline(self, track_id, from_step="cifra")`
(o `send_task` da criação pode omitir; o reprocess passa o kwarg).

Comportamento por etapa, reaproveitando cache:

| `from_step` | Cifra | Áudio | Publicação |
|---|---|---|---|
| `cifra` | refaz (seções foram limpas pela API) | cache de arquivo pula download/separação; transcrição roda | republica (idempotente, #10) |
| `audio` | mantém `cifra_sections` | idem acima | republica |
| `publicacao` | mantém | **pula** — reconstruir `result` dos artefatos em disco (`storage/midi`, `storage/output`, tabs) sem rodar Basic Pitch de novo | republica |

Hoje `publicacao` ainda rodaria `process_audio` inteiro; separar a
montagem do `result` a partir do cache é a mudança necessária na task
(ou em `audio_processor`, ex.: `load_cached_result(track)`).

Cancelamento — o worker precisa cooperar, revoke sozinho não basta:

- No início e **antes de cada etapa e de cada commit de status**,
  reler a track e abortar sem sobrescrever se `status == CANCELLED`
  (corrida: cancelar no instante em que o worker conclui).
- Nos `except`, não marcar `FAILED` se já estiver `CANCELLED`.
- `revoke(terminate=True)` mata o processo do worker; subprocessos
  (yt-dlp/Demucs/Basic Pitch) podem virar órfãos se não estiverem no
  mesmo grupo de processos — avaliar `start_new_session`/kill do grupo
  em `run_command` se isso aparecer na prática.
- Com `task_acks_late=True`, task terminada pode ser reentregue; a
  checagem de `CANCELLED` no início é o que impede reexecução.

## 4. Registrar o router (`src/app/main.py`)

```python
from app.api.jobs import router as jobs_router
app.include_router(jobs_router, prefix="/api", tags=["jobs"])
```

Endpoints resultantes: `POST /api/tracks/{id}/cancel` (202; 404/409),
`POST /api/tracks/{id}/reprocess?from_step=cifra|audio|publicacao`
(202; 404/409/422/503) e `GET /api/queue`.

## 5. Frontend (issue #12)

- Botão "Cancelar" enquanto ativo → `POST .../cancel`.
- Botões "Reprocessar" (cifra/áudio/publicação) em estado terminal.
- Rótulo/estado `CANCELLED` no polling; opcional: painel da fila
  consumindo `GET /api/queue` (posição entre os `PENDING`, tempos).

## 6. Decisões e limites

- Cancelar/reprocessar são síncronos na API (só revoke/enqueue); o
  estado final aparece no polling, como o resto do pipeline.
- Reprocessar exige estado terminal — ativo retorna 409 (cancelar
  antes), evitando duas tasks da mesma música ao mesmo tempo.
- `from_step=cifra` limpa `cifra_sections`, mas **não** apaga
  `upload_state`/Doc existente: a republicação idempotente (#10)
  confere o texto e atualiza sem duplicar. Se a cifra nova mudar o
  conteúdo, o Doc antigo é reaproveitado — comportamento a confirmar
  junto da integração do `doc_builder` (#9).
- Nenhuma etapa apaga artefatos em disco pela API (sem destruição
  silenciosa); forçar nova separação/download continua manual.
- `GET /api/queue` agrega em Python sobre todas as tracks — adequado
  à escala pessoal; se crescer, trocar por `GROUP BY` + filtro de
  ativos no SQL.
- Tempos: `created_at`/`updated_at` do SQLite são UTC sem tz; o
  cálculo trata naive como UTC. `elapsed_seconds` = desde a criação,
  `step_elapsed_seconds` = desde a última mudança de estado.

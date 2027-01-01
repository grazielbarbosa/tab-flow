# Observabilidade do tab-flow (issues #26 e #74)

Sem serviço externo: log JSON em stdout, métricas em memória e um
`/health` detalhado. Para uso pessoal (uma máquina, um worker), isso
responde as três perguntas que importam: **o que aconteceu com esta
música?**, **a fila está andando?** e **o que quebrou por último?**

## Logs

Uma linha JSON por registro, em stdout (API e worker):

```json
{"ts": "2026-12-14T21:40:00+00:00", "level": "INFO", "logger": "tabflow.worker", "msg": "etapa concluída", "track_id": 42, "task_id": "abc-123", "stage": "separacao"}
```

- `track_id`/`task_id`/`request_id` vêm do contexto (`correlation(...)`),
  não precisam ser repetidos em cada chamada.
- Segredos são redigidos antes de sair (mesma redação da issue #13, mais
  credencial de URL sem usuário, ex. `redis://:senha@host`): token em URL,
  `Bearer ...`, `chave=valor` sensível viram `[redigido]`, inclusive dentro
  de traceback.
- Nível por variável de ambiente `LOG_LEVEL` (default `INFO`).

### Lendo os logs

Com Docker Compose:

```bash
docker compose logs -f worker            # acompanhar ao vivo
docker compose logs worker | grep '"track_id": 42'   # tudo de uma música
docker compose logs worker | grep '"level": "ERROR"' # só erros
```

Com `jq` instalado, fica legível:

```bash
docker compose logs --no-log-prefix worker | jq -r '[.ts, .level, .track_id, .msg] | @tsv'
docker compose logs --no-log-prefix worker | jq 'select(.level=="ERROR")'
```

## Health detalhado

`GET /health` retorna `health_snapshot(db, celery_app)`:

```json
{
  "status": "ok | degraded | down",
  "checked_at": "...",
  "database": {"ok": true},
  "broker": {"ok": true, "workers": ["celery@oci"]},
  "queue": {"PENDING": 2, "SEPARATING": 1, "COMPLETED": 37, "FAILED": 1},
  "last_failure": {"track_id": 42, "error_message": "Falha ao separar...", "at": "..."},
  "metrics": {"uptime_seconds": 3600, "counters": {...}, "stage_durations": {...}}
}
```

- `ok`: banco responde e há worker respondendo ao ping.
- `degraded`: banco ok, mas nenhum worker responde (fila parada) — ou a
  leitura da fila falhou.
- `down`: banco fora; nem a fila dá para ler.
- `last_failure.error_message` é a mensagem pública segura da #13, nunca o
  detalhe interno (esse fica só no log).
- Para monitoramento externo simples, basta o código HTTP: 200 se
  `status != "down"`, 503 se `down` (ver INTEGRACAO.md).

## Métricas

Em memória, por processo (API e worker têm as suas; reiniciar zera):

- `tracks_by_status{status=...}` — músicas que chegaram a cada status.
- `track_failures{stage=...}` — falhas por etapa.
- `stage_durations` — contagem, média e máximo por etapa (`cifra`,
  `audio`, `publicacao`): é assim que se descobre se o Demucs ficou
  lento ou se o download está travando.
- `http_requests{method,route,status_class}` + `http_durations` por
  `método rota-template` — o RED da API (taxa, erros, duração), sem
  cardinalidade de id/query: método fora do conjunto vira `OTHER` e
  rota fora do formato de template vira `unmatched`.

**Decisão (issue #74):** métrica em memória zerando no restart é aceita
para o uso pessoal em processo único — o que precisa sobreviver e ser
compartilhado (fila por status, última falha) vem do banco no `/health`.
Persistir métricas só volta à mesa se houver réplicas ou deploy
multi-processo (#25/#75), quando o contador por processo deixaria de
representar o todo.

## Alertas sugeridos (sem serviço externo)

Dois sinais cobrem quase tudo; dá para checar com um cron na própria
máquina (ou no monitoramento da OCI, issue #25) batendo no `/health`:

1. **Fila parada**: `status == "degraded"` por mais de ~10 min, ou
   `queue.PENDING > 0` sem nenhum status ativo (DOWNLOADING/SEPARATING/
   TRANSCRIBING/UPLOADING) em duas checagens seguidas → worker caiu ou
   broker fora. Ação: `docker compose ps` e logs do worker.
2. **Falha repetida**: `last_failure.at` recente e `queue.FAILED`
   crescendo entre checagens, ou o mesmo `track_id` falhando de novo após
   reprocessar → provável causa sistêmica (credencial do Google expirada,
   yt-dlp quebrado por mudança do YouTube, disco cheio). Ação: buscar o
   `track_id` no log do worker; a categoria do erro (#13) diz se é
   configuração ou a música específica.

Exemplo de checagem em cron (a cada 10 min, só registra se algo estiver
errado):

```bash
*/10 * * * * curl -sf http://localhost:8000/health | grep -q '"status": "ok"' || echo "$(date) tab-flow health degradado" >> ~/tab-flow-alertas.log
```

Quando houver um canal de aviso (e-mail/Telegram), o mesmo script passa a
enviar em vez de só registrar — a condição não muda.

## Rotação de logs

Log vai para stdout; quem rotaciona é o Docker. No `docker-compose.yml`,
limitar por serviço para não encher o disco da OCI:

```yaml
logging:
  driver: json-file
  options:
    max-size: "10m"
    max-file: "3"
```

Fora do Docker (rodando direto), redirecionar para arquivo e usar
`logrotate` com `daily`, `rotate 14`, `compress`, `copytruncate`.

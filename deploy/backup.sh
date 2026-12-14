#!/usr/bin/env bash
# Backup do tab-flow: cópia consistente do SQLite (sqlite3 .backup) +
# tar dos demais arquivos de dados, com retenção de 14 dias.
#
# Uso (na VM, via cron ou manual):
#   TABFLOW_DB=/caminho/tabflow.db TABFLOW_DATA_DIR=/caminho/storage \
#   BACKUP_DIR=/caminho/backups ./deploy/backup.sh
#
# Os dados vivem no volume nomeado tabflow_data; descubra o caminho no
# host com: docker volume inspect <projeto>_tabflow_data
# (ou rode este script dentro de um contêiner com o volume montado e o
# diretório de backup também montado).
#
# Segurança: só apaga arquivos tab-flow-*.tar.gz dentro de BACKUP_DIR,
# nunca fora dele; recusa destinos perigosos (raiz, dentro dos dados).

set -euo pipefail

TABFLOW_DB="${TABFLOW_DB:-/opt/tab-flow/storage/tabflow.db}"
TABFLOW_DATA_DIR="${TABFLOW_DATA_DIR:-/opt/tab-flow/storage}"
BACKUP_DIR="${BACKUP_DIR:-/opt/tab-flow/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

die() { echo "backup: $*" >&2; exit 1; }

command -v sqlite3 >/dev/null 2>&1 || die "sqlite3 não encontrado (apt install sqlite3)"
command -v tar >/dev/null 2>&1 || die "tar não encontrado"
[ -f "$TABFLOW_DB" ] || die "banco não encontrado: $TABFLOW_DB"
[ -d "$TABFLOW_DATA_DIR" ] || die "diretório de dados não encontrado: $TABFLOW_DATA_DIR"

# Caminhos absolutos e normalizados antes de qualquer exclusão.
data_abs="$(realpath -m "$TABFLOW_DATA_DIR")"
backup_abs="$(realpath -m "$BACKUP_DIR")"
db_abs="$(realpath -m "$TABFLOW_DB")"

[ "$backup_abs" != "/" ] || die "BACKUP_DIR não pode ser a raiz"
[ "$backup_abs" != "$data_abs" ] || die "BACKUP_DIR não pode ser o diretório de dados"
case "$backup_abs/" in
  "$data_abs"/*) die "BACKUP_DIR não pode ficar dentro do diretório de dados" ;;
esac
case "$RETENTION_DAYS" in
  ''|*[!0-9]*) die "RETENTION_DAYS deve ser um número inteiro" ;;
esac

mkdir -p "$backup_abs"
chmod 700 "$backup_abs" 2>/dev/null || true

timestamp="$(date +%Y%m%d-%H%M%S)"
archive="$backup_abs/tab-flow-$timestamp.tar.gz"
tmpdir="$(mktemp -d "$backup_abs/.tmp-backup-XXXXXX")"
trap 'rm -rf "$tmpdir"' EXIT

# 1) Cópia consistente do banco (segura mesmo com a API escrevendo).
sqlite3 "$db_abs" ".backup '$tmpdir/tabflow.db'"

# 2) Tar com a cópia do banco + arquivos de dados, sem os arquivos vivos
#    do SQLite (-wal/-shm e o próprio .db, já representado pela cópia).
#    O token do Google fica em storage/: o backup contém segredo, por
#    isso o diretório é 700 e o arquivo final também.
tar -czf "$archive.partial" \
  -C "$tmpdir" tabflow.db \
  --exclude="$(basename "$data_abs")/$(basename "$db_abs")" \
  --exclude="$(basename "$data_abs")/$(basename "$db_abs")-wal" \
  --exclude="$(basename "$data_abs")/$(basename "$db_abs")-shm" \
  -C "$(dirname "$data_abs")" "$(basename "$data_abs")"

mv "$archive.partial" "$archive"
chmod 600 "$archive"
echo "backup criado: $archive ($(du -h "$archive" | cut -f1))"

# 3) Retenção: apenas os nossos arquivos, apenas dentro de BACKUP_DIR.
find "$backup_abs" -maxdepth 1 -type f -name 'tab-flow-*.tar.gz' \
  -mtime "+$((RETENTION_DAYS - 1))" -print -delete

echo "backup concluído; retenção de $RETENTION_DAYS dias em $backup_abs"

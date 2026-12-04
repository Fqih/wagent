#!/bin/sh
# Restore a wagent backup (made on the System page or by the daily job).
#   scripts/restore.sh wagent-YYYYMMDD-HHMMSS.tar.gz        a backup listed on the System page
#   scripts/restore.sh /path/to/wagent-...tar.gz             a backup file copied to this server
# Replaces the database and adds the stored files. Run it from the install directory with the
# same .env (APP_SECRET) the backup was made with, or sensitive files and the LLM key are lost.
# WhatsApp is not in the backup: link the bot again on the WhatsApp page if this is a new server.
set -eu
[ $# -eq 1 ] || { echo "usage: $0 <backup name or file>" >&2; exit 1; }
if [ -f "$1" ]; then
  mount="-v $(realpath "$1"):/tmp/restore.tar.gz:ro"
  archive=/tmp/restore.tar.gz
else
  case $1 in wagent-*.tar.gz) ;; *) echo "no such file: $1" >&2; exit 1 ;; esac
  mount=
  archive=/data/backups/$1
fi
cd "$(dirname "$0")/.."
DOCKER=docker
docker info >/dev/null 2>&1 || DOCKER="sudo docker"

$DOCKER compose stop gateway agent
$DOCKER compose up -d --wait postgres
# shellcheck disable=SC2086
$DOCKER compose run --rm --no-deps $mount agent python -m app.backup restore "$archive"
$DOCKER compose up -d
echo "Restore finished."

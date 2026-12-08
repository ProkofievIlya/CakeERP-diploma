#!/bin/sh
# Restores a PostgreSQL dump made by deploy/backup.sh into the running stack.
# Usage (on the server, in the project folder): sh deploy/restore.sh backups/cakeerp_20261205_030000.dump
# The API and workers are stopped for the restore and started again afterwards.
set -eu
DUMP="${1:?використання: restore.sh шлях/до/файлу.dump}"
[ -f "$DUMP" ] || { echo "файл не знайдено: $DUMP" >&2; exit 1; }
COMPOSE="docker compose -f docker-compose.prod.yml"
. ./.env
printf "Відновити %s у базу %s? Усі поточні дані буде замінено. [y/N] " "$DUMP" "$POSTGRES_DB"
read -r ok
[ "$ok" = "y" ] || exit 1
$COMPOSE stop backend worker beat
$COMPOSE exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner < "$DUMP"
$COMPOSE start backend worker beat
echo "Відновлено. Аналітику побудувати заново: $COMPOSE exec backend python manage.py rebuild_analytics"

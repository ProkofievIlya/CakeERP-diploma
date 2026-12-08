#!/bin/sh
# PostgreSQL backups for the `backup` service of docker-compose.prod.yml: a compressed dump every
# BACKUP_INTERVAL seconds (default: daily; checked every 10 minutes) into /backups, the last BACKUP_KEEP dumps are kept.
# Restore: deploy/restore.sh backups/cakeerp_YYYYmmdd_HHMMSS.dump
set -eu
KEEP="${BACKUP_KEEP:-14}"
INTERVAL="${BACKUP_INTERVAL:-86400}"
export PGPASSWORD="$POSTGRES_PASSWORD"
# The age of the newest dump decides, not a timer from the container start: a restart (deploy, update)
# must not push the next backup a day further each time.
while true; do
  if [ -z "$(find /backups -maxdepth 1 -name '*.dump' -mmin -"$((INTERVAL / 60))" 2>/dev/null | head -n 1)" ]; then
    f="/backups/${POSTGRES_DB}_$(date +%Y%m%d_%H%M%S).dump"
    if pg_dump -h "${POSTGRES_HOST:-postgres}" -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f "$f.part"; then
      mv "$f.part" "$f"
      echo "бекап готовий: $f ($(du -h "$f" | cut -f1))"
    else
      rm -f "$f.part"
      echo "бекап НЕ вдався" >&2
    fi
    ls -1t /backups/*.dump 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f
  fi
  sleep 600
done

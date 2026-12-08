#!/bin/sh
# Web container start: migrations of both databases, static files, analytics rebuild, then gunicorn (ASGI).
# Worker and beat containers override the command and skip this script.
set -e
python manage.py migrate --noinput
python manage.py collectstatic --noinput -v 0
# Demo data only (SEED_DEMO=1): the command is idempotent
if [ "${SEED_DEMO:-0}" = "1" ]; then python manage.py seed_demo; fi
# DB 2 (SQLite) is a copy of PostgreSQL data: on an empty disk (new server, new volume) it is rebuilt from scratch.
# Its tables are created now; the rebuild itself runs in the background: with real data from 1C it takes minutes
# (a cost snapshot of every recipe for every day prices changed), and the health check must not wait for it.
# A failure there must not stop the API: the rest of the app works without analytics
python manage.py migrate --database analytics --noinput
# Before it: semis that 1C sent as raw items become semis in drafts, 1C recipe names get aliases (idempotent)
(
  python manage.py relink_semis || echo "relink_semis не вдався: див. журнал"
  python manage.py rebuild_analytics --if-empty || echo "rebuild_analytics не вдався: аналітика буде недоступна, доки його не виконати"
) &
# ASGI (uvicorn workers): ordinary HTTP plus WebSockets /ws/live/ (Django Channels) on the same port.
# The client address is not taken from X-Forwarded-For here (with "*" uvicorn would trust its left, client-written
# end): REMOTE_ADDR stays the proxy, and Django picks the client by NUM_PROXIES (apps/core/throttling.py)
exec gunicorn config.asgi:application \
  --worker-class uvicorn_worker.UvicornWorker \
  --bind "0.0.0.0:${PORT:-8000}" \
  --workers "${GUNICORN_WORKERS:-3}" \
  --timeout "${GUNICORN_TIMEOUT:-60}" \
  --access-logfile - \
  --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"

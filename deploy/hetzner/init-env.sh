#!/usr/bin/env sh
# Перший запуск на власному сервері: створює .env CakeERP з випадковими секретами й .env Caddy, піднімає Caddy.
# Наявні .env не перезаписує. Запуск: sh /srv/apps/cakeerp/deploy/hetzner/init-env.sh <адреса сайту>
# Адреса без домену: cakeerp.<IP через дефіси>.sslip.io (сертифікат Let's Encrypt Caddy отримає сам).
set -eu
host="${1:?вкажіть адресу сайту, напр. cakeerp.example.com}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
rnd() { openssl rand -hex "$1"; }

if [ ! -f "$root/.env" ]; then
  umask 077
  cat > "$root/.env" <<ENV
DJANGO_SECRET_KEY=$(rnd 32)
DJANGO_DEBUG=0
DJANGO_ALLOWED_HOSTS=$host,localhost
CSRF_TRUSTED_ORIGINS=https://$host
CORS_ORIGINS=https://$host
SITE_URL=https://$host
TZ=Europe/Kyiv
POSTGRES_DB=cakeerp
POSTGRES_USER=cakeerp
POSTGRES_PASSWORD=$(rnd 24)
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
REDIS_URL=redis://redis:6379/0
REDIS_CACHE_URL=redis://redis:6379/1
TRUSTED_PROXIES=private
THROTTLE_LOGIN=10/min
LOG_FORMAT=json
METRICS_TOKEN=$(rnd 16)
ONEC_PUSH_TOKEN=$(rnd 24)
GUNICORN_WORKERS=2
BACKUP_KEEP=14
SENTRY_ENV=hetzner
GOOGLE_CLIENT_ID=
SENTRY_DSN=
DEEPL_API_KEY=
EMAIL_HOST=
ENV
  echo "Створено $root/.env"
fi

edge=/srv/apps/edge
mkdir -p "$edge"
cp -r "$root/deploy/hetzner/edge/." "$edge/"
rm -f "$edge/.env.example"
[ -f "$edge/.env" ] || printf 'CAKEERP_HOST=%s\n' "$host" > "$edge/.env"
docker network inspect edge >/dev/null 2>&1 || docker network create edge
(cd "$edge" && docker compose up -d)
echo "Caddy запущено для https://$host"

#!/usr/bin/env bash
# Перезбирання й перезапуск CakeERP на власному сервері після того, як новий код скопійовано в /srv/apps/cakeerp
# (з ПК: deploy/hetzner/upload.ps1 або git archive … | ssh cakeerp tar -x).
# Запуск на сервері: sh /srv/apps/cakeerp/deploy/hetzner/update.sh
set -eu
cd "$(dirname "$0")/../.."
compose="docker compose -f docker-compose.prod.yml -f deploy/hetzner/docker-compose.hetzner.yml"
# на 2 ГБ пам'яті образи збираються по одному: фронтенд і бекенд разом не влазять
COMPOSE_PARALLEL_LIMIT=1 $compose build
$compose up -d --wait
docker image prune -f >/dev/null
echo "Готово: $($compose ps --format '{{.Service}} {{.Status}}' | tr '\n' ';')"
# сайт CakeERP у спільному Caddy: якщо sites/cakeerp.caddy змінився — скопіювати й перечитати без перезапуску
edge=/srv/apps/edge
if [ -d "$edge/sites" ] && ! cmp -s deploy/hetzner/edge/sites/cakeerp.caddy "$edge/sites/cakeerp.caddy"; then
  cp deploy/hetzner/edge/sites/cakeerp.caddy "$edge/sites/cakeerp.caddy"
  (cd "$edge" && docker compose exec -T caddy caddy reload -c /etc/caddy/Caddyfile) && echo "Caddy: конфіг сайту оновлено"
fi

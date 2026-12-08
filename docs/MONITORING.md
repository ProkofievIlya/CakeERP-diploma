# Моніторинг: журнали, метрики, стан, алерти

Усе на безкоштовних інструментах; CakeERP працює на власному сервері Hetzner (`deploy/hetzner/`). Код — `apps/core/monitoring.py`, `apps/core/middleware.py`,
`backend/gunicorn.conf.py`; конфігурація алертів — `deploy/monitoring/`.

## 1. Структуровані журнали

- `LOG_FORMAT=json` (типово в production, коли `DJANGO_DEBUG=0`): один JSON-об'єкт на рядок. `plain` — звичайний
  текст (типово в розробці).
- Кожен рядок, записаний під час запиту, несе `request_id` — той самий, що в заголовку відповіді `X-Request-ID` і в
  тегу події Sentry. Користувач повідомив про помилку → беремо `X-Request-ID` з інструментів розробника браузера →
  шукаємо його в журналі (`docker compose … logs backend | grep <id>`) і в Sentry.
- Рядок журналу запитів (`apps.request`) має окремі поля `method`, `path`, `status`, `ms`, `user`; повільні
  (`SLOW_REQUEST_MS`, типово 1000 мс) і 5xx — рівня `WARNING`.
- Сервер — gunicorn з воркерами uvicorn (ASGI, WebSockets): їхній журнал доступу — звичайні рядки
  (`"GET /api/... HTTP/1.1" 200`, `"WebSocket /ws/live/" [accepted]`). Для пошуку за `request_id` беріть
  JSON-рядки `apps.request`: вони є для кожного запиту до `/api/`.

```json
{"ts": "2026-12-06T21:09:43.641+00:00", "level": "INFO", "logger": "apps.request", "msg": "GET /api/recipes/ 200 42ms user=7 id=b66fa95c061d", "request_id": "b66fa95c061d", "method": "GET", "path": "/api/recipes/", "status": 200, "ms": 42, "user": 7}
{"ts": "2026-12-06T21:09:43.641+00:00", "level": "WARNING", "logger": "django.request", "msg": "Not Found: /api/nope/", "request_id": "7e4911b5d0c5"}
```

## 2. Метрики Prometheus — `/api/metrics/`

Доступ: `Authorization: Bearer <METRICS_TOKEN>`. Без змінної `METRICS_TOKEN` ендпоїнт віддає 404 (у режимі
розробки — відкритий). Запити до самих метрик і до `/api/health/` не рахуються й не пишуться в журнал.

| Метрика | Тип | Що показує |
|---|---|---|
| `cakeerp_http_requests_total{method, route, status}` | лічильник | запити за маршрутом (`recipe-cost`, `scenario-compare`, …) і класом статусу (`2xx`, `4xx`, `5xx`) |
| `cakeerp_http_request_duration_seconds{method, route}` | гістограма | тривалість запитів (кошики 25 мс … 10 с) |
| `cakeerp_dependency_up{dependency}` | показник | PostgreSQL, аналітична SQLite і Redis доступні (1) чи ні (0) |
| `cakeerp_1c_last_import_age_seconds` | показник | секунд від останнього завантаження з 1С (`-1` — ще не було) |
| `cakeerp_1c_last_import_ok` | показник | останнє завантаження з 1С без помилок (1) чи ні (0) |
| `cakeerp_build_info{commit}` | показник | який коміт працює (`GIT_COMMIT`) |

Мітка `route` — назва маршруту Django, а не шлях: `/api/recipes/17/cost/` і `/api/recipes/18/cost/` — один ряд
`recipe-cost`, тож кількість рядів обмежена (важливо для безкоштовних лімітів Grafana Cloud).

gunicorn запускає кілька воркерів-процесів; кожен пише лічильники у файли `PROMETHEUS_MULTIPROC_DIR`, а
`/api/metrics/` зводить їх. Каталог готує й очищає `backend/gunicorn.conf.py` (gunicorn читає його сам).

```sh
curl -H "Authorization: Bearer $METRICS_TOKEN" https://cakeerp.example.com/api/metrics/
```

## 3. Стан (healthcheck) — `/api/health/`

Відкритий ендпоїнт: `{"postgres": "ok", "redis": "ok", …}`; 503, якщо недоступна основна база. Його використовують
Docker (`healthcheck` у `docker-compose.prod.yml`: перезапуск контейнера),
CI (димовий тест) і зовнішній моніторинг доступності.

## 4. Алерти

Правила — `deploy/monitoring/alerts.yml` (формат Prometheus), модульні тести правил — `alerts.test.yml`; обидва
перевіряє `promtool` у задачі CI `monitoring`.

| Алерт | Умова | Важливість |
|---|---|---|
| `CakeERPDown` | метрики не збираються 5 хв | critical |
| `CakeERPDatabaseDown` | PostgreSQL недоступна 2 хв | critical |
| `CakeERPHighErrorRate` | понад 5 % відповідей 5xx протягом 10 хв | critical |
| `CakeERPSlowResponses` | p95 часу відповіді > 1,5 с протягом 15 хв (поріг з [LOAD-TESTING.md](LOAD-TESTING.md)) | warning |
| `CakeERPRedisDown` | Redis недоступний 10 хв | warning |
| `OneCExchangeStale` | понад 26 год без завантаження з 1С | warning |
| `OneCExchangeFailed` | останнє завантаження з 1С з помилками понад 1 год | warning |

## 5. Як увімкнено на сервері Hetzner (безкоштовно)

Хто про що повідомляє:

| Сервіс | Що ловить | Куди пише |
|---|---|---|
| UptimeRobot | сайт або API не відповідає, PostgreSQL недоступна (`/api/health/`) | лист на пошту |
| Sentry | помилки 500 у бекенді з `request_id` і комітом (`SENTRY_ENV=hetzner`) | лист про кожну нову помилку |
| Docker | контейнер не пройшов `healthcheck` | перезапуск контейнера (`restart: unless-stopped`) |
| Prometheus + Alertmanager (за бажанням, розділ 6) | правила з `alerts.yml`: 5xx, повільні відповіді, Redis, обмін з 1С | лист |

UptimeRobot — головний: він дивиться ззовні, тож повідомить і тоді, коли лежить сам сервер.

### 5.1. Токен метрик

`deploy/hetzner/init-env.sh` записує випадковий `METRICS_TOKEN` у `/srv/apps/cakeerp/.env` під час першого запуску.
Перевірка на сервері (без токена — 404):

```sh
curl -H "Authorization: Bearer <METRICS_TOKEN>" https://cakeerp.example.com/api/metrics/ | head
```

### 5.2. Падіння сайту — UptimeRobot (безкоштовний план: 50 моніторів, раз на 5 хв)

1. Зареєструватися на uptimerobot.com, підтвердити пошту — вона й буде адресою сповіщень.
2. **New monitor** → тип **HTTP(s)**: `https://cakeerp.example.com/api/health/` (503, якщо недоступна база), інтервал 5 хв,
   Alert contacts — свою пошту.
3. Ще один монітор **HTTP(s)**: `https://cakeerp.example.com/` — сам сайт.

Telegram у безкоштовному плані UptimeRobot немає (лише в платних); з безкоштовних каналів — пошта, Discord, Google Chat.

### 5.3. Помилки — Sentry (безкоштовний план Developer)

1. Зареєструватися на sentry.io → **Create project** → платформа **Django** → скопіювати **DSN**.
2. На сервері в `/srv/apps/cakeerp/.env`: `SENTRY_DSN=<DSN>`, `SENTRY_ENV=hetzner`, потім `deploy/hetzner/update.sh`.
3. Правило «лист про кожну нову помилку» Sentry створює для проєкту сам (**Alerts**).

### 5.4. Метрики в Grafana Cloud (за бажанням)

Якщо потрібні графіки без власного Prometheus: grafana.com → **Connections** → **Metrics Endpoint**, URL
`https://cakeerp.example.com/api/metrics/`, інтервал 1 хв, автентифікація **Bearer** — токен з 5.1; правила — з
`deploy/monitoring/alerts.yml`.

## 6. Prometheus і Alertmanager на самому сервері

`deploy/monitoring/docker-compose.monitoring.yml` додає до production-стеку Prometheus (ті самі правила
`alerts.yml`, збирання раз на 30 с) і Alertmanager, який надсилає листи про алерти та їх вирішення:

```sh
echo "$METRICS_TOKEN" > deploy/monitoring/metrics_token   # файл у .gitignore
docker compose -f docker-compose.prod.yml -f deploy/monitoring/docker-compose.monitoring.yml up -d
```

- Пошта: `ALERT_EMAIL_TO` у `.env` — кому; сервер SMTP — ті самі `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`,
  `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`, що для листів програми. `alertmanager-start.sh` підставляє їх у шаблон
  `alertmanager.yml`, пароль кладе в окремий файл. Конфігурацію перевіряє `amtool` у задачі CI `monitoring`.
- Інтерфейси Prometheus (`:9090`) і Alertmanager (`:9093`) слухають лише `127.0.0.1` — відкривати через SSH-тунель.
- UptimeRobot лишається: якщо ляже сам сервер, ляже й Prometheus на ньому, і повідомити зможе лише зовнішня
  перевірка. На 2 ГБ пам'яті (CPX12) Prometheus з Alertmanager займуть ще ≈ 150 МБ.

## Flower (задачі Celery)
У `docker-compose.yml` Flower стартує разом зі стеком: http://localhost:5555 — воркери, черги, кожна задача з
аргументами, результатом, часом і помилкою. У production — на вимогу, лише на самому сервері:
`docker compose -f docker-compose.prod.yml --profile flower up -d flower` з `FLOWER_BASIC_AUTH=логін:пароль` у `.env`,
відкривати через SSH-тунель (`ssh -L 5555:localhost:5555 сервер`).

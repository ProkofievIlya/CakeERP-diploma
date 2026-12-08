# Розгортання на сервері

Один сервер із Docker (2 vCPU, 4 ГБ RAM, 40 ГБ SSD вистачає для одного цеху). Увесь застосунок —
`docker-compose.prod.yml`: PostgreSQL (облік), SQLite (аналітика, том `analytics`), Redis, API (gunicorn), Celery worker і beat,
Nginx (фронтенд + проксі `/api`), резервне копіювання.

Робочий сервер CakeERP (Hetzner, спільний Caddy, оновлення з ПК) — `deploy/hetzner/`.

## Перший запуск
```sh
git clone <репозиторій> cakeerp && cd cakeerp
cp .env.example .env
# обовʼязково змінити:
#   DJANGO_SECRET_KEY  — python3 -c "import secrets; print(secrets.token_urlsafe(50))"
#   DJANGO_DEBUG=0
#   DJANGO_ALLOWED_HOSTS=erp.example.com
#   CSRF_TRUSTED_ORIGINS=https://erp.example.com
#   POSTGRES_PASSWORD — довгий випадковий
docker compose -f docker-compose.prod.yml up -d --build --wait
docker compose -f docker-compose.prod.yml exec backend python manage.py createsuperuser
```
Під час старту API сам застосовує міграції, збирає статику й, якщо аналітична база порожня, будує її з PostgreSQL
(`rebuild_analytics --if-empty`). Побудова йде у фоні, сервер стартує одразу: з реальними даними з 1С вона триває
хвилини. Доки її не завершено, звіти аналітики можуть бути порожні. Побудувати заново будь-коли — `python manage.py rebuild_analytics`.
Імпорт із CakeLab — `import_cakelab`.

## Змінні оточення (`.env`)
| Змінна | За замовчуванням | Призначення |
|---|---|---|
| `DJANGO_SECRET_KEY` | — | секретний ключ Django, **обов'язково власний** |
| `DJANGO_DEBUG` | `1` | `0` у production (вмикає захищені cookie й заголовки) |
| `DJANGO_ALLOWED_HOSTS` | `*` | домени сайту через кому |
| `CSRF_TRUSTED_ORIGINS` | у розробці `http://localhost:5173` | `https://домен` сайту: без нього адмінка й форми відновлення пароля відповідають 403 |
| `CORS_ORIGINS` | `http://localhost:5173` | звідки фронтенд може звертатися до API (для розробки) |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | — | облікова БД; без `POSTGRES_DB` — SQLite (лише розробка) |
| `ANALYTICS_DB_PATH` | `backend/analytics.sqlite3`; у Docker `/app/data/analytics.sqlite3` | файл аналітичної БД (SQLite); API і воркер мають бачити той самий файл |
| `REDIS_URL` | — | брокер Celery і шар каналів WebSockets (живі події між процесами); без нього живі події працюють лише в межах одного процесу |
| `CELERY_EAGER`, `ANALYTICS_BACKGROUND_CATCH_UP` | `0`; `1`, якщо `CELERY_EAGER=1` і `DJANGO_DEBUG=0` | без воркера Celery задачі виконуються одразу; звіти аналітики тоді дотягують її у фоновому потоці, не чекаючи |
| `REDIS_CACHE_URL` | як `REDIS_URL` | кеш у Redis (краще окрема база, `…/1`); без Redis узагалі — кеш у пам'яті процесу (лише розробка) |
| `TZ` | `Europe/Kyiv` | часовий пояс (дати документів, «сьогодні» в задачах) |
| `THROTTLE_ANON`, `THROTTLE_USER` | `30/min`, `600/min` | обмеження частоти запитів до API |
| `THROTTLE_LOGIN` | `10/min` | спроби входу з однієї адреси (API, цех, адмінка) |
| `TRUSTED_PROXIES` | `private` | мережі проксі перед API (CIDR через кому, групи `private`, `cloudflare`): адресою клієнта стає перша справа в `X-Forwarded-For`, що не належить їм. Nginx і Caddy з Compose — `private`; за Cloudflare — `private,cloudflare`. Перевірка: `GET /api/client-address/` під ADMIN |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | кому uvicorn вірить у `X-Forwarded-*`; не ставити `*`: тоді адресою клієнта стає лівий, підроблюваний край заголовка |
| `SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS` | вимкнено | увімкнути після налаштування HTTPS |
| `SENTRY_DSN`, `SENTRY_ENV`, `SENTRY_TRACES` | вимкнено, `prod`, `0.1` | звіти про помилки й трасування |
| `LOG_LEVEL` | `INFO` | рівень журналів |
| `LOG_FORMAT`, `METRICS_TOKEN` | `json` у production, порожньо | формат журналу (`json` / `plain`); токен для `/api/metrics/` (без нього метрики вимкнено), див. [MONITORING.md](MONITORING.md) |
| `ALERT_EMAIL_TO` | порожньо | власний сервер з `deploy/monitoring`: кому Alertmanager шле листи про алерти (через `EMAIL_*`) |
| `LOG_FILE`, `SLOW_REQUEST_MS` | порожньо, `1000` | файл журналу з ротацією (5 × 5 МБ); поріг, після якого запит пишеться як повільний |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` | порожньо, `587`, —, —, `1` | SMTP для листів зі сповіщеннями; без `EMAIL_HOST` листи друкуються в журнал |
| `DEFAULT_FROM_EMAIL`, `SITE_URL` | `CakeERP <noreply@localhost>`, порожньо | відправник листів; адреса сайту для посилань у листах |
| `PORT` | `8000` | порт gunicorn у контейнері; змінювати лише на хостингу, що цього вимагає (Docker Compose розраховує на 8000) |
| `SEED_DEMO` | `0` | `1` — створити демодані під час старту (лише для демостенда) |
| `GUNICORN_WORKERS` | `3` | кількість процесів API (≈ 2 × ядра + 1) |
| `HTTP_PORT` | `80` | порт контейнера `web` на хості |
| `BACKUP_KEEP` | `14` | скільки щоденних бекапів зберігати |
| `ONEC_URL`, `ONEC_USER`, `ONEC_PASSWORD` | порожньо | HTTP-сервіс 1С для нічного імпорту ([1C.md](1C.md)) |
| `COMPANY_NAME` | порожньо | назва підприємства в шапці калькуляційних і технологічних карт |
| `ONEC_PUSH_TOKEN` | порожньо (на Hetzner генерує `init-env.sh`) | токен пакетів, які надсилає 1С; порожньо — прийом вимкнено |
| `COST_ALERT_PCT` | `5` | поріг росту собівартості 1 кг виробу (%), з якого надсилається сповіщення |
| `ONEC_PRICE_TYPES` | порожньо | закупівельні типи цін 1С через кому; порожньо — усі |
| `ONEC_SALE_PRICE_TYPES` | порожньо | типи цін продажу готової продукції за пріоритетом, через кому (перший наявний у виробу дає маржу); порожньо — тип, що є в найбільшої кількості виробів |
| `ONEC_VAT_PCT` | `20` | ставка ПДВ, яку знімають з цін продажу типів «з ПДВ» (маржа рахується без ПДВ, як собівартість) |
| `GOOGLE_CLIENT_ID` | порожньо | вхід через Google (див. нижче); порожньо — кнопки Google немає |
| `PASSWORD_RESET_PER_HOUR` | `5` | скільки листів відновлення пароля на одну пошту за годину |
| `VITE_WS_URL` (збирання фронтенду) | порожньо | адреса WebSocket, якщо API на іншому домені; порожньо — `/ws/live/` цього ж сайту |

## Живі події (WebSockets)
API працює як ASGI: gunicorn із воркерами uvicorn (`entrypoint.sh`) обслуговує і звичайні запити, і WebSocket
`/ws/live/` (Django Channels). Через нього приходять нові сповіщення й хід обміну з 1С. Події між процесами
(воркери gunicorn, Celery) передає Redis (`REDIS_URL`, префікс ключів `cakeerp-ws`). Nginx пропускає `/ws/`
із заголовками `Upgrade`/`Connection` і тайм-аутом 1 год (`frontend/nginx.conf`). Якщо WebSocket недоступний,
інтерфейс працює як раніше: лічильники оновлюються опитуванням раз на хвилину.

## Вхід через Google
Вхід лише для наявних користувачів: Google підтверджує пошту, а CakeERP шукає активного користувача з тією самою
поштою в профілі. Нових облікових записів так не створюється, роль дає адміністратор.

Як отримати Client ID (безкоштовно, ~5 хвилин):
1. [console.cloud.google.com](https://console.cloud.google.com/) → створити проєкт (наприклад, «CakeERP»).
2. **APIs & Services → OAuth consent screen** (Google Auth Platform → Branding): назва застосунку, пошта підтримки;
   тип аудиторії **External**; на етапі тестування додати в **Test users** пошти, з якими входитимете.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID**, тип **Web application**.
4. **Authorized JavaScript origins**: адреса сайту — `https://cakeerp.example.com` (і `http://localhost:5173`
   для розробки). Redirect URI не потрібні: кнопка працює у спливному вікні.
5. Скопіювати **Client ID** (`…apps.googleusercontent.com`) у змінну `GOOGLE_CLIENT_ID` сервісу API.
   Client secret не потрібен: сервер лише перевіряє підпис ID-токена відкритими ключами Google.
6. Кожному користувачеві, який входитиме через Google, вписати його пошту в профіль (або в «Користувачі»).
   Фото з Google-акаунта при першому вході стає аватаром, якщо власного ще не було (завантажується у фоні з
   `*.googleusercontent.com`, до 5 МБ; помилка не заважає входу).

## Відновлення пароля
Сторінки `/api/account/password-reset/…` — серверні Django-форми. Лист іде через Celery, посилання в ньому
веде на `SITE_URL`. Без `EMAIL_HOST` лист лише друкується в журнал API (зручно для перевірки, але користувач
його не отримає): для справжніх листів задати SMTP (`EMAIL_*`), наприклад, пароль застосунку Gmail.

## HTTPS
Контейнер `web` слухає 80 порт (`HTTP_PORT`). TLS завершується перед ним: Caddy або Nginx із certbot на
хості, або балансувальник провайдера. Заголовок `X-Forwarded-Proto` передається в Django, після цього
увімкнути `SECURE_SSL_REDIRECT=1` і `SECURE_HSTS_SECONDS=31536000`.

## Оновлення
```sh
git pull
docker compose -f docker-compose.prod.yml up -d --build --wait
```
Міграції застосовуються під час старту; перед оновленням із міграціями даних — свіжий бекап (нижче).

## Резервні копії
Сервіс `backup` робить `pg_dump` раз на добу в `./backups` і зберігає останні `BACKUP_KEEP` (14) копій.
Папку `backups` треба додатково копіювати за межі сервера; на Hetzner ще й образи диска (Hetzner Backups).
Відновлення: `sh deploy/restore.sh backups/<файл>.dump` (зупиняє API й воркери, питає підтвердження). Докладно —
[BACKUP.md](BACKUP.md).
Аналітична SQLite окремо не бекапиться: вона будується з PostgreSQL заново (`rebuild_analytics`).

## Перевірка і моніторинг
- `GET /api/health/` — стан PostgreSQL, аналітичної SQLite і Redis (використовується healthcheck'ами Docker).
- Помилки — у Sentry (`SENTRY_DSN`), логи — `docker compose -f docker-compose.prod.yml logs -f backend worker`.
- CI на кожен push збирає production-образи, піднімає весь стек і перевіряє його через Nginx:
  головна сторінка, health усіх трьох сервісів, вхід, звіти, статика адмінки, перший бекап.
- Метрики Prometheus, JSON-журнали й алерти — [MONITORING.md](MONITORING.md): падіння ловить UptimeRobot, помилки —
  Sentry, за бажанням — Prometheus і Alertmanager з листами на самому сервері (`docker-compose.monitoring.yml`).

## Обмін з 1С
`ONEC_URL`, `ONEC_USER`, `ONEC_PASSWORD` у `.env` вмикають нічне завантаження з HTTP-сервісу 1С. Докладно — `docs/1C.md`.

## Історія: демостенд Render
До 08.12.2026 демостенд працював на безкоштовному Render (Blueprint `render.yaml`). Його закрито після переїзду на
власний сервер: 0,1 CPU (перевірка етикетки ≈ 5 хв замість ≈ 30 с), 512 МБ пам'яті, база жила 30 днів. Звідти в
коді лишилися рішення, корисні й тепер: аватари в PostgreSQL, а не на диску; побудова аналітичної SQLite під час
старту; звіти, що самі дотягують аналітику без Celery Beat (`CELERY_EAGER=1`); `TRUSTED_PROXIES` з групою
`cloudflare`; `VITE_WS_URL` для API на іншому домені.

## Сервіс етикеток
Контейнер `labels` (`services/labels/Dockerfile`, Tesseract з мовами ukr/rus/deu/pol/eng) за Nginx на
`/labels-api/` (до 310 МБ, без буферизації запиту). Таблиці створює `alembic upgrade head` під час старту, у
схемі `labels` тієї ж бази. На Hetzner ліміт файлу 60 МБ, більші PDF растеризує браузер — див.
[LABELS.md](LABELS.md#де-працює).

## Секрети CI
| Секрет GitHub | Навіщо |
|---|---|
| `CODECOV_TOKEN` | звіт про покриття тестами в Codecov; без нього крок пропускається |
| `DOCKERHUB_USERNAME`, `DOCKERHUB_TOKEN` | публікація образів `cakeerp-backend` і `cakeerp-web` після зеленого `main`; без них кроки пропускаються |

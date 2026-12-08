# CakeERP — робоче місце технолога
Програма технолога кондитерського виробництва, що працює поверх 1С: сировина з харчовою цінністю і алергенами, рецептури
з версіями й погодженням, планова собівартість, калькуляційні карти й техкарти, етикетки, проробки «що-якщо»,
робочі рецептури для лінії, технологічні інструкції; ціни й номенклатура — з 1С. Дипломний проєкт, розрахований
на реальну роботу технолога. План і відповідність пунктам ТЗ — [PLAN.md](docs/PLAN.md).

> **Публічна копія дипломного проєкту.** Код і документація — як у робочій версії, але без ключів і токенів,
> адреси сервера, назв і даних підприємства (замінено на демо). Запуск і демодані — нижче; адреса сервера в
> документах — умовна `cakeerp.example.com`.

**Стек:** Django 5.2 + DRF (JWT, вхід через Google), Django Channels (WebSockets, ASGI: gunicorn + uvicorn),
FastAPI-мікросервіс перевірки етикеток (Pydantic, SQLAlchemy 2, Alembic, Tesseract),
React 19 + Vite + TypeScript, PostgreSQL (облік) + SQLite (аналітика), Celery + Redis, Docker Compose, Nginx.

Мова інтерфейсу, повідомлень API і документації — українська; англійська — друга мова інтерфейсу (перемикач
«UA/EN»). Код, ідентифікатори й коміти — англійською.

## Документація
| Документ | Для кого | Що всередині |
|---|---|---|
| [USER-GUIDE.md](docs/USER-GUIDE.md) | працівники | робота в системі за ролями, матриця прав |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | розробники | компоненти, шари бекенду, фронтенд, аналітика, фонові задачі, типи |
| [DATABASE.md](docs/DATABASE.md) | розробники | ER-діаграми PostgreSQL і SQLite |
| [API.md](docs/API.md) | розробники, інтеграції | автентифікація (JWT, Google), WebSocket-події, правила, помилки, усі ендпоїнти з правами |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | розробники | запуск для розробки, тести, переклади, типи API |
| [TESTING.md](docs/TESTING.md) | розробники | наскрізні тести Playwright: сценарії, запуск, CI |
| [LOAD-TESTING.md](docs/LOAD-TESTING.md) | розробники | навантажувальне тестування Locust: сценарії, запуск, звіт |
| [MONITORING.md](docs/MONITORING.md) | адміністратор, розробники | JSON-журнали, метрики Prometheus, healthcheck, алерти на безкоштовних сервісах |
| [DEPLOY.md](docs/DEPLOY.md) | адміністратор | розгортання на сервері, змінні оточення, бекапи, оновлення |
| [BACKUP.md](docs/BACKUP.md) | адміністратор | щоденні дампи, образи диска Hetzner, копія на ПК, відновлення |
| [LABELS.md](docs/LABELS.md) | технолог, розробники | сервіс перевірки етикеток (FastAPI): звірка макета з еталоном, великі макети, налаштування |
| [1C.md](docs/1C.md) | технолог, адміністратор | формат і порядок обміну з 1С |
| [calc-rules.md](docs/calc-rules.md) | технологи, розробники | формули собівартості, виходу, харчової цінності |
| [CODE-MAP.md](docs/CODE-MAP.md) | автор, рецензенти | шпаргалка по коду за темами курсу: файл → фрагмент → що робить → питання й відповідь |
| [ADMIN.md](docs/ADMIN.md) | автор, адміністратор | адмінка Django: що в ній є, де в коді, як показати, запитання |
| [PLAN.md](docs/PLAN.md) | усі | пункти ТЗ технолога, модулі й етапи |
| [FROM-CAKELAB.md](docs/FROM-CAKELAB.md) | розробники | що перенесено з CakeLab |
| [api/openapi.yaml](docs/api/openapi.yaml) | генератори | OpenAPI-схема (з неї — типи фронтенду) |
| [api/labels-openapi.json](docs/api/labels-openapi.json) | генератори | OpenAPI-схема сервісу етикеток |

## Швидкий старт (Docker)
```sh
cp .env.example .env
docker compose up --build
docker compose exec backend python manage.py seed_demo         # користувачі всіх ролей + демодані
```
- Фронтенд: http://localhost:5173 — вхід `admin` / `admin12345` (інші ролі: логін = код ролі малими літерами,
  пароль = логін + `12345`, наприклад `technologist` / `technologist12345`).
- Swagger: http://localhost:8000/api/docs/ · адмінка: http://localhost:8000/admin/

Запуск без Docker, тести й інструменти розробки — у [DEVELOPMENT.md](docs/DEVELOPMENT.md).
Production — `docker-compose.prod.yml`, покроково в [DEPLOY.md](docs/DEPLOY.md).

## Перевірки якості
| Що | Команда |
|---|---|
| Тести бекенду + покриття (поріг 80%) | `cd backend && python -m pytest -q --cov` |
| Лінтер і форматування | `ruff check . && ruff format --check .` |
| Типи (суворий режим) | `mypy .` |
| Міграції не забуті | `python manage.py makemigrations --check --dry-run` |
| Фронтенд: ESLint + Prettier, тести, збірка | `cd frontend && npm run lint && npm test && npm run build` |
| Типи API актуальні | `cd frontend && npm run check:api` (оновити — `make api-types`) |
| Усе перед комітом | `pre-commit install` (один раз), далі хуки запускаються самі |

CI (GitHub Actions) запускає все це на PostgreSQL з аналітичною SQLite, збирає production-образи
й перевіряє весь стек через Nginx.

## Структура
```
backend/
  config/              налаштування, URL, Celery (розклад задач)
  apps/core/           користувачі, 6 ролей (rbac.py), права API, аудит, сповіщення, нумерація, типи
  apps/catalog/        сировина, пакування, категорії, ціни, синоніми, алергени
  apps/recipes/        рецептури й версії; calc.py — ядро розрахунків; імпорт із CakeLab, демодані
  apps/analytics/      outbox, SQLite (БД 2), динаміка цін і собівартості, /api/health/
  apps/integration_1c/ обмін з 1С
  locale/en/           англійські переклади повідомлень API
  tests/               pytest
frontend/src/
  api/                 клієнт, React Query, типи (schema.d.ts генерується з OpenAPI)
  auth/                вхід, права
  components/          оболонка, Ctrl+K, UI-компоненти
  lib/                 формати, zod-схеми, тема, i18n
  locales/en.json      англійський переклад інтерфейсу
  pages/               розділи; pages/recipe/ — вкладки картки рецептури
  modules.ts           меню (8 пунктів), вкладки розділів, права, старі адреси
deploy/                Nginx, бекапи, відновлення
docs/                  документація
```

# Розробка

## Що потрібно
- Python 3.13, Node.js 22, Git.
- Docker Desktop — для повного стеку (PostgreSQL, Redis, Celery). Без нього бекенд працює на SQLite
  (`dev.sqlite3`), аналітична база — окремий файл `analytics.sqlite3` в обох варіантах.
- `make` — необов'язково (на Windows можна виконати команди з `Makefile` вручну).

## Варіант 1: усе в Docker
```sh
cp .env.example .env
docker compose up --build
docker compose exec backend python manage.py seed_demo
```
Сервіси: фронтенд http://localhost:5173, API http://localhost:8000, Swagger http://localhost:8000/api/docs/,
адмінка http://localhost:8000/admin/, сторінки цеху http://localhost:8000/api/workshop/, Flower (задачі Celery)
http://localhost:5555, django-silk http://localhost:8000/silk/ (увійти в адмінку як staff).
Celery: воркер — контейнер `worker`, розклад — окремий `beat` (один на весь стек), моніторинг — `flower`. Аналітична SQLite лежить у томі `analytics` (спільному для
бекенду й воркера) і будується з PostgreSQL під час старту бекенду, якщо порожня.

Корисні команди:
```sh
docker compose exec backend python manage.py rebuild_analytics    # побудувати аналітичну базу заново з PostgreSQL
docker compose exec backend python manage.py createsuperuser
docker compose logs -f backend worker
```

### Інструменти розробника
Образ бекенду в `docker-compose.yml` збирається з `requirements-dev.txt` (`DEV=1`) і запускається з `DEV_TOOLS=1`:
- **django-debug-toolbar** — панель праворуч на HTML-сторінках (адмінка, сторінки цеху, DRF browsable API
  http://localhost:8000/api/recipes/): SQL-запити з дублікатами, час, шаблони, кеш. Для запитів фронтенду з
  JWT панель не показується.
- **django-silk** — `/silk/`: кожен запит із його SQL і часом, пошук повільних і N+1.
Обидва вмикаються лише разом `DJANGO_DEBUG=1` і `DEV_TOOLS=1` і лише якщо пакети встановлено: production-образ їх
не містить, на сервері їх немає.

## Варіант 2: без Docker
```sh
cd backend
python -m venv .venv
.venv\Scripts\activate            # Linux/Mac: source .venv/bin/activate
pip install -r requirements-dev.txt      # або Poetry: poetry install (див. нижче)
python manage.py migrate
python manage.py seed_demo
uvicorn config.asgi:application --reload   # ASGI: API і WebSockets /ws/live/ на :8000
```
`python manage.py runserver` теж працює, але він WSGI: без живих подій (сповіщення тоді приходять з опитуванням
раз на хвилину). Тести WebSocket — `tests/test_live.py` (`WebsocketCommunicator`, pytest-asyncio).
Без змінної `POSTGRES_DB` використовується локальний SQLite `backend/dev.sqlite3` (не в git).
Задачі Celery без Redis можна виконувати синхронно: `CELERY_EAGER=1`.

```sh
cd frontend
npm install
npm run dev                        # http://localhost:5173, /api і /ws проксуються на :8000
```

### Poetry
Залежності описано в `backend/pyproject.toml` (`[project].dependencies` і група `dev`), точні версії всіх пакетів —
у `backend/poetry.lock`:
```sh
cd backend
poetry install                     # віртуальне оточення з усіма залежностями, зокрема dev
poetry run python -m pytest -q
poetry add <пакет>==<версія>       # нова залежність: допишіть ту саму версію в requirements.txt
poetry lock && poetry check --lock
```
Docker і CI ставлять залежності pip з `requirements*.txt`; `tests/test_course_topics.py` перевіряє, що обидва
списки збігаються, а CI — що `poetry.lock` актуальний.

## Дані
| Команда | Що робить |
|---|---|
| `python manage.py seed_demo` | користувачі всіх 6 ролей і демодані: сировина з цінами й харчовою цінністю, еталонний торт із напівфабрикатами |
| `python manage.py import_cakelab --db шлях/cakelab.db --anonymize` | перенести довідники й рецептури з CakeLab (файл відкривається лише на читання; `--dry-run` — перевірка, `--no-lab` — без лабораторних) |
| `python manage.py rebuild_analytics` | побудувати аналітичну SQLite заново з PostgreSQL: ціни й історія собівартості (`--days 90`); `--if-empty` — лише якщо порожня |
| `python manage.py migrate --database analytics` | створити таблиці аналітичної БД (робить і `rebuild_analytics`) |

Реальні дані підприємства в git не потрапляють: для демонстрацій — `--anonymize`.

## Правила коду
Обґрунтування — в [ARCHITECTURE.md](ARCHITECTURE.md). Головне:
- Шари: `views`/`serializers` — лише HTTP; `services.py` — запис і правила (`transaction.atomic`, `select_for_update`,
  `DomainError`); `selectors.py` — читання без N+1; `recipes/calc.py` — чисті функції розрахунків.
- Гроші, маси й відсотки — лише `Decimal`. Відсутня ціна ≠ 0.
- Права — на сервері: у view `read_perm`, `write_perm`, `action_perms` (матриця — `apps/core/rbac.py`).
- Кожна функція має анотації типів (mypy у суворому режимі), кожен модуль і публічний сервіс — docstring українською.
- Зміна схеми БД — нова міграція; `makemigrations --check` у CI.

## Тести й перевірки
```sh
cd backend
python -m pytest -q --cov          # тести + покриття (поріг 80%)
python -m pytest tests/test_calc.py -q   # один файл
ruff check . && ruff format --check .
mypy .
python manage.py makemigrations --check --dry-run

cd ../frontend
npm run lint && npm test && npm run build
npm run check:api
npm run test:e2e                   # наскрізні тести в браузері, див. TESTING.md
```
Тести на SQLite запускаються локально без Docker; у CI ті самі тести йдуть на PostgreSQL. Тести, що торкаються
аналітики, оголошують обидві бази: `@pytest.mark.django_db(databases=["default", "analytics"])`.

## Типи API
OpenAPI-схема бекенду закомічена в `docs/api/openapi.yaml`, з неї генеруються типи фронтенду:
```sh
make api-types
# або вручну:
cd backend && python manage.py spectacular --file ../docs/api/openapi.yaml --fail-on-warn
cd ../frontend && npm run gen:api
cd ../backend && python manage.py postman_collection   # Postman-колекція з тієї самої схеми
```
Генератор `openapi-typescript` запускається через `npx` із зафіксованою версією (`frontend/scripts/gen-api.mjs`):
як залежність він конфліктує з TypeScript 6 за peer-версією. Моделі у фронтенді беруться так:
`type Batch = Schema<'Batch'>` (`src/api/types.ts`).

## Переклади
- Фронтенд: усі тексти — `t('український текст')`; англійська — `frontend/src/locales/en.json`
  (ключ — український текст). Тест `src/lib/i18n.test.ts` падає, якщо рядок не перекладено або загублено `{{змінну}}`.
- Бекенд: `_("...")` у функціях, `_l("...")` на рівні модуля чи класу. Після змін:
  ```sh
  python manage.py translations extract   # нові рядки в locale/en/LC_MESSAGES/django.po
  # перекласти msgstr у .po
  python manage.py translations compile   # .po → .mo
  python manage.py translations check     # усе перекладено, .mo актуальний (так само перевіряє тест)
  ```
  GNU gettext не потрібен. Дані, що зберігаються в БД (префікси номерів, коментарі, причини неповної собівартості),
  завжди українською, незалежно від мови користувача.

## Документація
- Матриця прав у [USER-GUIDE.md](USER-GUIDE.md) генерується з `rbac.py`:
  `UPDATE_DOCS=1 python -m pytest tests/test_docs.py`. Той самий тест перевіряє відносні посилання в документах.
- ER-діаграми — [DATABASE.md](DATABASE.md) (Mermaid, GitHub показує їх як схеми). Нова модель — оновити діаграму.

## Гілки й PR
Кожен етап — окрема гілка й PR (Conventional Commits англійською, опис PR українською). PR стекаються:
база наступного — гілка попереднього; правка в ранньому етапі вливається merge'ем угору по ланцюжку.

## CI і хвилини Actions

Репозиторій приватний: GitHub дає 2000 безкоштовних хвилин Actions на місяць, і 07.12.2026 їх вичерпали за день
(понад 20 PR, у кожному — e2e, Docker, OCR етикеток і навантажувальний тест). Тому CI ощадливий:

| Коли | Що запускається |
|---|---|
| PR | лише швидкі задачі змінених частин: `backend` (ruff, mypy, міграції, pytest), `frontend` (lint, типи API, Vitest, build), `labels` — якщо змінено `services/labels`, `monitoring` — якщо змінено `deploy/monitoring` |
| щоночі (`ci.yml` 02:07 UTC, `load.yml` 02:37 UTC) | усе, разом з `e2e`, `docker` і Locust, — тільки якщо main змінився від останнього зеленого нічного прогону |
| вручну (Actions → CI / Load test → Run workflow) | усе й одразу, на будь-якій гілці |
| `deploy-hetzner.yml` | push у `main`: код на сервер Hetzner і `update.sh` |

Новий коміт у той самий PR зупиняє попередній прогін (`concurrency`), кеші pip, npm і браузера Playwright
зберігаються між прогонами. Якщо хвилини все ж закінчилися, перед злиттям PR ті самі перевірки запускають
локально (ті самі команди, що в CI).

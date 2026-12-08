# API CakeERP

REST API на Django REST Framework. Повний машинний опис — OpenAPI 3
([`docs/api/openapi.yaml`](api/openapi.yaml)); інтерактивна документація на запущеному сервері:

- Swagger UI — `/api/docs/`
- схема — `/api/schema/`

У продакшні (`DJANGO_DEBUG=0`) обидві адреси — лише для того, хто увійшов (сеанс адмінки `/admin/`). Опис сервісу етикеток (`/labels-api/docs`) на сервері вимкнено
(`LABELS_DOCS=0`); той самий опис лежить у `docs/api/labels-openapi.json`.

Токен несе відбиток пароля: після зміни пароля (у профілі, адміністратором чи через лист) усі раніше видані токени
недійсні. `POST /api/me/password/` повертає нову пару токенів для поточного сеансу.

Токен оновлення одноразовий: `POST /api/auth/refresh/` повертає новий `access` **і новий `refresh`**, а старий
потрапляє в чорний список (`ROTATE_REFRESH_TOKENS`, `BLACKLIST_AFTER_ROTATION`, застосунок `token_blacklist`).
Двофакторний вхід (TOTP, RFC 6238): `POST /api/me/totp/setup/` → секрет, `otpauth://`-адреса й QR (data:-SVG);
`POST /api/me/totp/enable/ {code}` вмикає; `POST /api/me/totp/disable/ {password}` вимикає; адміністратор —
`POST /api/users/{id}/totp-reset/`. Тоді `POST /api/auth/token/` потребує ще `otp`: без нього чи з хибним кодом —
400 `{"otp": [...]}` (пароль уже перевірено); вхід через Google для такого користувача — 403.

`POST /api/auth/logout/` з `{"refresh": …}` відкликає токен на сервері (завжди 204). Прострочені записи чорного
списку щоночі прибирає задача Celery Beat `flush_expired_tokens`. Вкладки браузера оновлюють токен по черзі
(Web Locks API), тож ротація не розлогінює сусідні вкладки.

Опис кожного ендпоїнта в Swagger береться з docstring українською.

## Postman
Колекція [`docs/api/CakeERP.postman_collection.json`](api/CakeERP.postman_collection.json) будується з тієї самої
схеми (`make api-types` або `python manage.py postman_collection`) і перевіряється тестом. Імпорт: Postman → Import →
файл. Папки — за тегами API; змінні колекції: `baseUrl` (типово `http://localhost:8000`), `username`, `password`,
`lang` (`uk`/`en`). Спершу виконайте **auth → POST /api/auth/token/**: скрипт збереже access у змінну `access`, і
всі інші запити підуть з `Authorization: Bearer {{access}}`. Тіла POST/PUT — приклади зі схеми (обов'язкові поля).

## Сторінки на Django-шаблонах
Крім JSON, бекенд віддає кілька серверних HTML-сторінок (сесія Django, без JWT): відновлення пароля
`/api/account/...` і сторінки цеху `/api/workshop/` (перелік, робоча рецептура з QR-кодом). Невідомий шлях під
`/api/` повертає `404 {"detail": "Не знайдено."}`, інші шляхи — HTML-сторінку 404; помилка сервера — так само
JSON або сторінка 500 (`apps/core/errors.py`).

## Типи для фронтенду
Схема — контракт між бекендом і фронтендом. З неї генеруються TypeScript-типи
`frontend/src/api/schema.d.ts`, а `frontend/src/api/types.ts` бере з них моделі:

```ts
import type { Schema } from './api/types';
type Batch = Schema<'Batch'>;               // відповідь
type BatchInput = Schema<'BatchRequest'>;   // тіло POST/PUT
```

Після зміни серіалізатора чи view:
```sh
make api-types        # з кореня: схема → docs/api/openapi.yaml → frontend/src/api/schema.d.ts
```
Якщо цього не зробити, впадуть `tests/test_schema.py` (схема не збігається із закомміченою) і крок CI
`npm run check:api` (типи застаріли). Генерація з `--fail-on-warn`: неоднозначна схема не пройде.

У схемі відповіді описано точно: поле, яке сервер повертає завжди, позначено обов'язковим, а грошові поля,
які сервер приховує від ролей без права бачити ціни, мають `nullable` (див. `apps/core/schema.py`).

## Автентифікація
JWT (djangorestframework-simplejwt):

| Запит | Тіло | Відповідь |
|---|---|---|
| `POST /api/auth/token/` | `{"username", "password"}` | `{"access", "refresh"}` |
| `POST /api/auth/refresh/` | `{"refresh"}` | `{"access"}` |
| `POST /api/auth/google/` | `{"credential"}` — ID-токен Google Identity Services | `{"access", "refresh"}`; 403, якщо активного користувача з цією поштою немає |
| `GET /api/auth/options/` | — | `{"google_client_id", "password_reset_url"}` для сторінки входу |

Далі кожен запит — із заголовком `Authorization: Bearer <access>`. Access-токен живе 30 хвилин, refresh — 7 днів.
Фронтенд тримає access у пам'яті, refresh — у `localStorage` і один раз повторює запит після оновлення токена.
Адмінка Django й Swagger працюють також із сесією.

`GET /api/me/` — поточний користувач: роль, назва ролі й список прав (`permissions`), за яким фронтенд показує
дозволені розділи. Права все одно перевіряються на сервері для кожного запиту.

Вхід через Google (`apps/core/google.py`): сервер перевіряє підпис ID-токена відкритими ключами Google (RS256),
`aud` = `GOOGLE_CLIENT_ID`, видавця, строк дії й `email_verified`, потім шукає активного користувача з тією самою
поштою (без урахування регістру) і видає звичайну пару JWT. Користувачів так не створюється. Claim `picture`
(фото Google) один раз стає аватаром у фоні (задача `google_avatar`), якщо користувач ще ніколи не мав власного.

Відновлення пароля — не JSON API, а серверні сторінки Django з формами (`apps/core/account.py`):
`/api/account/password-reset/` → лист → `/api/account/reset/<uid>/<токен>/` → `/api/account/reset/done/`.

Обмеження частоти: анонімні запити — `THROTTLE_ANON` (30/хв), користувачі — `THROTTLE_USER` (600/хв), спроби входу
з однієї адреси — `THROTTLE_LOGIN` (10/хв; спільний для `/api/auth/token/`, входу цеху й адмінки). Адреса клієнта
за проксі — перша справа адреса в `X-Forwarded-For`, що не належить нашим проксі (`TRUSTED_PROXIES`,
`apps/core/throttling.py`): ліву частину заголовка клієнт пише сам, тому підміна заголовка ліміт не обходить. `GET /api/client-address/` (лише ADMIN) показує, яку адресу
бачить сервер, — так перевіряють `TRUSTED_PROXIES` після деплою.

## Живі події (WebSocket)
`wss://<сайт>/ws/live/` (Django Channels, `apps/core/consumers.py`). Браузер не може передати заголовок
`Authorization`, тому access-токен іде другим підпротоколом: `new WebSocket(url, ["cakeerp", access])`; сервер
відповідає підпротоколом `cakeerp`, без дійсного токена — 403. Заголовок `Origin` має бути з `DJANGO_ALLOWED_HOSTS`.
Коли токен закінчується, сервер закриває з'єднання кодом `4401`, і клієнт під'єднується з новим токеном.

Повідомлення — JSON, поле `type`:

| `type` | Кому | Поля |
|---|---|---|
| `hello` | одразу після з'єднання | `groups` — групи з'єднання (`role.<РОЛЬ>` або `role.all` для суперкористувача; `exchange` з правом `integration`) |
| `notification` | роль сповіщення й суперкористувачі | `id`, `level`, `title`, `link` — після фіксації транзакції |
| `exchange` | право `integration` | `run`, `source`, `dry_run`, `stage` (`items`, `prices`, `receipts`, `norms`, `products`, `recipes`), `done`, `total`; останнє — `stage: "done"`, `log_id`, `status` |
| `pong` | у відповідь на `{"type": "ping"}` | — |

Події лише підказують інтерфейсу: усе, про що вони повідомляють, читається й звичайним API.

## Загальні правила
- **Мова.** Повідомлення про помилки й підписи — мовою із заголовка `Accept-Language` (`uk` за замовчуванням, `en`).
  Дані, які ввели користувачі, не перекладаються.
- **Ідентифікатор запиту.** Кожна відповідь має заголовок `X-Request-ID`; якщо клієнт надіслав власний
  (до 64 символів: літери, цифри, `.`, `_`, `-`), повертається він. Той самий id — у журналі сервера.
- **Числа.** Гроші, кількості й відсотки передаються рядками (`"1234.5600"`), щоб не втрачати точність;
  дробова частина — через крапку. Параметри запиту приймають і кому (`?k=1,5`).
- **Дати** — ISO 8601: `2026-12-05`, `2026-12-05T14:00:00+02:00`.
- **Списки** посторінкові: `?page=2&page_size=100` (не більше 500), відповідь
  `{"count", "next", "previous", "results"}`. Більшість списків має `?search=` і `?ordering=` (`-date` — за спаданням).
- **Файли PDF і Excel.** Списки й звіти, які показує інтерфейс, приймають `?format=pdf` або `?format=xlsx`
  (стандартна підміна формату DRF) і віддають файл: той самий серіалізатор, фільтри й права ролі, що й у JSON, але
  весь відбір без поділу на сторінки (не більше 5000 рядків; «Зіставлення з 1С» — 500). Ім'я файлу — у
  `Content-Disposition` (`syrovyna-20261208.xlsx`). Помилки (400/403/503) лишаються JSON. Де це є: `/recipes/`,
  `/recipes/costing/`, `/recipe-versions/drafts/`, `/ingredients/`, `/ingredients/supplier-comparison/`, `/prices/`,
  `/scenarios/`, `/writeoffs/`, `/users/`, `/audit/`, `/integration/1c/log/`, `/integration/1c/unmatched/`, усі
  `/analytics/*` (крім `health`). Механізм — `apps/core/export.py` (`Spec` → рендерери `PdfRenderer`/`XlsxRenderer`),
  опис колонок — `exports.py` кожного застосунку.
  Також `/recipe-versions/`, `/recipes/{id}/output/`, `/scenarios/{id}/compare/`. Документи з власною адресою
  (`costing-card`, `signoff-card`, `tech-card`, `line-recipe-pdf`, `instruction-pdf`, `/writeoffs/{id}/act/`) —
  PDF за замовчуванням, `?file=xlsx` — Excel з тими самими таблицями (`apps/recipes/doc_export.py`).
- **Видалення** м'яке: `DELETE` ховає запис (`deleted_at`), дані лишаються, зміна пишеться в журнал аудиту.
- **Невідома ціна ≠ 0.** Якщо собівартість не можна порахувати, поле дорівнює `null`, а поруч є ознака повноти
  (`complete`, `cost_complete`) і причини (`issues`, `cost_issues`).
- **Приховані ціни.** Ролі без права `view.prices` (майстер виробництва, перегляд) отримують грошові поля як `null`.

## Помилки
| Код | Коли | Тіло |
|---|---|---|
| 400 | неправильні дані або порушено бізнес-правило | `{"поле": ["повідомлення"]}` або `{"detail": "...", "поле": [...], "issues": [...]}` |
| 401 | немає токена або він прострочений | `{"detail": "..."}` |
| 403 | роль не має потрібного права | `{"detail": "..."}` |
| 404 | запису немає (або він видалений) | `{"detail": "..."}` |
| 429 | забагато запитів | `{"detail": "..."}` |
| 503 | аналітична база недоступна (лише `/api/analytics/*`) | `{"detail": "..."}` |

Бізнес-правила перевіряють сервіси й кидають `DomainError`; обробник `apps.core.exceptions.api_exception_handler`
перетворює його на 400 із полем, на яке вказує помилка (наприклад, `{"lines": ["Цикл у складі: …"]}`).

## Ендпоїнти
У дужках — право з матриці ролей (`apps/core/rbac.py`): перше — на читання, друге — на зміну.
`view` мають усі ролі. Хто має яке право — у [USER-GUIDE.md](USER-GUIDE.md#матриця-прав).

### Ядро
| Метод і шлях | Що робить |
|---|---|
| `GET /api/me/` · `PATCH /api/me/` | поточний користувач, права й профіль; PATCH — ПІБ, email, телефон, посада, мова, тема, листи (роль і логін змінює лише адміністратор) |
| `POST /api/me/password/` | зміна власного пароля: `old_password`, `new_password` (валідатори Django) |
| `POST /api/me/avatar/` · `DELETE …` | власний аватар (multipart `file`: JPEG/PNG/WebP/GIF до 5 МБ) |
| `GET /api/avatars/<підпис>/` | картинка аватара за підписаним посиланням `avatar_url` (без автентифікації) |
| `GET/POST /api/users/` · `GET/PATCH …/{id}/` (`admin`) | користувачі: пошук (`?search=`), фільтри `role`, `is_active`; створення з паролем, дані, роль, деактивація (`is_active=false`); видалення немає |
| `POST /api/users/{id}/password/` · `POST/DELETE …/{id}/avatar/` (`admin`) | новий пароль і аватар користувача |
| `GET /api/notifications/` · `POST …/{id}/read/` · `POST …/read-all/` | сповіщення для ролі (`?unread=1`) |
| `GET /api/counters/` | лічильники для меню й робочого столу одним запитом: `unread`, `no_price`, `no_nutrition`, `pending_versions` (асинхронне в'ю) |
| `GET /api/audit/` (`audit.view`) | журнал дій: хто, коли, що було й що стало |
| `GET /api/dictionaries/` | довідники для UI: алергени, одиниці, види позицій, ролі |
| `GET /api/health/` | стан PostgreSQL, аналітичної SQLite і Redis (`postgres`, `analytics`, `redis`) (без автентифікації, для healthcheck) |

### Номенклатура й рецептури
| Метод і шлях | Права | Що робить |
|---|---|---|
| `/api/categories/` | `view` / `ingredient.edit` | категорії |
| `/api/ingredients/` | `view` / `ingredient.edit` | сировина й пакування, `current_price` |
| `GET /api/ingredients/nutrition-template/` | `view` | xlsx-шаблон харчової цінності, СР, складу й алергенів сировини; `?missing=1` — лише незаповнена; `?used=1` — лише сировина з рецептур (спершу найуживаніша); `?suggest=1` — типові значення в порожніх клітинках (жовті) |
| `GET /api/ingredients/nutrition-stats/` | `view` | скільки сировини з рецептур без харчової цінності, СР, насичених жирів і солі; для скількох є типові значення |
| `POST /api/ingredients/solids-from-workbook/` | `ingredient.edit` | файл технолога (multipart `file`) → СР, жир і цукор у порожні поля сировини; `?dry_run=1` — лише показати |
| `POST /api/ingredients/nutrition-import/` | `ingredient.edit` | заповнений шаблон (multipart `file`): змінює лише заповнені клітинки; `?dry_run=1` — перевірка; відповідь `rows`, `updated`, `unchanged`, `issues` |
| `GET /api/ingredients/{id}/suppliers/` | `view.prices` | ціни закупівлі сировини за рік по постачальниках: остання, мін./макс., зміна, історія |
| `GET /api/ingredients/{id}/supplier-impact/` | `view.prices` | вплив постачальника на собівартість виробів із цією сировиною: ₴ на 1 кг і за місяць за випуском з 1С (calc §23) |
| `GET /api/ingredients/supplier-comparison/` | `view.prices` | порівняння постачальників сировини: найдешевший серед актуальних, хто підняв ціну, економія за місяць (`search`, `only=cheaper\|multi\|rose`, `page`, `page_size`; calc §22) |
| `/api/prices/` | `view.prices` / `price.edit` | історія закупівельних цін |
| `/api/recipes/` | `view` / `recipe.edit` | вироби й НФ; лабораторні — лише з `view.lab` |
| `GET /api/recipes/{id}/cost/` | `view` | собівартість, ціноутворення, харчова цінність, алергени (`?version=`) |
| `GET /api/recipes/{id}/scale/` | `view` | масштабування: `?k=`, `?target_g=` або `?pcs=` |
| `GET /api/recipes/costing/` | `view.prices` | реєстр калькуляцій: собівартість, ціна, маржа сторінки виробів (`search`, `kind`, `page`) |
| `GET /api/recipes/{id}/costing-card/` | `view.prices` | калькуляційна карта PDF (`?version=`) |
| `GET /api/recipes/{id}/signoff-card/` | `view.prices` | калькуляція «на підпис» PDF: на 1 шт з цінами, розшифровка НФ (`?version=`) |
| `GET /api/recipes/{id}/tech-card/` | `view` | технологічна карта PDF без цін (`?version=`), за зразком технолога |
| `GET·PUT /api/recipes/{id}/tech-card-data/` | `view` / `recipe.edit` | дані техкарти: таблиця «сировина × НФ», органолептика, фіз-хім норми з допусками, мікробіологія, токсичні елементи, мікотоксини; порожні — розраховані або типові |
| `GET /api/recipes/{id}/label/` | `view` | етикетка: склад за спаданням, алергени, харчова цінність, маса, штрихкод, готовий текст |
| `POST /api/recipes/label-check/` | `view` | перевірка файлу зі штрихкодами (xlsx/csv, поле `file`); нічого не зберігає |
| `GET /api/recipes/{id}/requirements/` | `view` | потреба в сировині на `?batches=N` замісів |
| `GET /api/recipes/{id}/used-in/` | `view` | де використовується НФ |
| `/api/recipe-versions/` | `view` / `recipe.edit` | версії зі складом (`lines`) |
| `GET /api/recipe-versions/drafts/` · `…/drafts-summary/` | `view` | розбір чернеток: `ready=true\|false`, `reason=<код>`, `search`, `refresh=1`; підсумок — скільки готових і чому решта ні |
| `POST /api/recipe-versions/approve-drafts/` | `recipe.approve` | масове затвердження готових чернеток: `{versions: [...]}` або `{}` — усі готові; відповідь `approved`, `skipped` |
| `POST …/{id}/submit/` · `…/new-version/` | `recipe.edit` | подати на погодження · нова чернетка з версії |
| `POST …/{id}/approve/` · `…/reject/` | `recipe.approve` | затвердити · відхилити |
| `/api/trial-bakes/` | `view.lab` / `recipe.edit` | пробні випікання Лабораторії |
| `GET /api/recipes/{id}/line-recipe/` | `view` | робоча рецептура на заміс без цін (`?target_kg=` або `?pcs=`) |
| `GET /api/recipes/{id}/line-recipe-pdf/` | `view` | робоча рецептура PDF для лінії |
| `GET·PUT /api/recipes/{id}/instruction/` | `view` / `recipe.edit` | технологічна інструкція: розділи, порожні — з рецептури |
| `GET /api/recipes/{id}/instruction-pdf/` | `view` | технологічна інструкція PDF |

### Проробки (`trials`)
| Метод і шлях | Права | Що робить |
|---|---|---|
| `/api/scenarios/` | `view.lab` / `trial.edit` | сценарії «що-якщо»; `POST {recipe}` копіює чинну версію (з `diameter_from`/`diameter_to`, `height_from`/`height_to` — перерахунок торта під інший розмір), `PATCH` — норми, вихід, ціни (`lines`) |
| `GET /api/scenarios/{id}/compare/` | `view.lab` | чинна рецептура й сценарій поруч: підсумки, `cost_change_pct`, рядки «було / стало», `suppliers` — обрані постачальники (ціна до й після) |
| `GET /api/scenarios/{id}/supplier-options/` | `view.lab` | сировина проробки (усе дерево) з цінами постачальників за рік |
| `POST /api/scenarios/{id}/supplier/` | `trial.edit` | `{ingredient, supplier}` — брати сировину в іншого постачальника за його останньою ціною; `supplier` порожній — як у собівартості (calc §25). `POST /api/scenarios/` теж приймає `supplier_ingredient` + `supplier` |
| `/api/writeoffs/` | `view.lab` / `trial.edit` | акти списання на проробку; `POST {recipe або scenario, batch_g, purpose}` рахує чернетку |
| `POST /api/writeoffs/{id}/post/` · `…/cancel/` | `trial.edit` | провести (номер СП-…) · скасувати |
| `GET /api/writeoffs/{id}/act/` · `…/export-1c/` | `view.lab` | акт PDF (ціни — з `view.prices`) · файл для 1С (лише проведений) |

### Аналітика (SQLite)
| Метод і шлях | Права | Що робить |
|---|---|---|
| `GET /api/analytics/changes/` | `view.prices` | найбільші зміни цін сировини й планової собівартості за період (`?date_from=&date_to=`) |
| `GET /api/analytics/price-history/` | `view.prices` | ціна сировини за днями (`?ingredient=`) |
| `GET /api/analytics/cost-history/` | `view.prices` | собівартість 1 кг рецептури за днями (`?recipe=`) |
| `GET /api/analytics/cost-explain/` | `view.prices` | чому змінилася собівартість 1 кг (`?recipe=&date_from=&date_to=`): внесок цін сировини, «інше», нові версії; з PostgreSQL |
| `GET /api/analytics/suppliers/` | `view.prices` | стабільність цін постачальників за період (за замовчуванням рік): КВ, оцінка, підвищення, середня зміна (calc §24) |
| `GET /api/analytics/supplier-history/` | `view.prices` | історія закупівель постачальника (`?supplier=`): ціни кожної сировини за датами й їх стабільність |

### Обмін з 1С (`integration`)
| Метод і шлях | Що робить |
|---|---|
| `POST /api/integration/1c/import/` | завантажити JSON-файл `cakeerp-1c/1`; `dry_run=1` — перевірка без змін |
| `POST /api/integration/1c/pull/` | отримати дані з HTTP-сервісу 1С зараз |
| `POST /api/integration/1c/push/` | пакет, який надсилає обробка 1С; без JWT, заголовок `Authorization: Bearer <ONEC_PUSH_TOKEN>`; повтор `package_id` → 200 без імпорту |
| `POST /api/integration/1c/workbook/` | файл технолога (xlsx, xls; робочий або калькуляції «на підпис») → чернетки рецептур і сировина для зіставлення; `dry_run=1` |
| `POST /api/integration/1c/workbook/compare/` | що у файлі технолога інакше, ніж у чинних версіях рецептур (зокрема з 1С); нічого не зберігає |
| `GET /api/integration/1c/unmatched/` | сировина без GUID 1С з підказками (`search`, `page`); `type=recipe` — рецептури з файлу технолога |
| `POST /api/integration/1c/link/` | `{ingredient, target}` — прив'язати запис з файлу до запису з 1С |
| `POST /api/integration/1c/link-recipe/` | `{recipe, target}` — прив'язати рецептуру з файлу до рецептури з 1С (право `recipe.edit`) |
| `POST /api/integration/1c/link-bulk/` | `{entity: ingredient\|recipe, pairs: [{record, target}]}` — кілька пар одразу; відповідь `linked`, `remarks` |
| `GET /api/integration/1c/status/` · `GET …/log/` | стан обміну (HTTP-сервіс, прийом пакетів, останній пакет, скільки без зіставлення) · журнал |

Формати файлів обміну — [1C.md](1C.md).

## Приклад
```sh
TOKEN=$(curl -s -X POST localhost:8000/api/auth/token/ -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin12345"}' | jq -r .access)

curl -s 'localhost:8000/api/recipes/1/cost/' -H "Authorization: Bearer $TOKEN" -H 'Accept-Language: uk'
```

# Бази даних: ER-діаграми

У CakeERP дві бази даних з різними задачами:

| | PostgreSQL (БД 1) | SQLite (БД 2) |
|---|---|---|
| Тип навантаження | OLTP: облік, транзакції, блокування | звіти: історія за періодами |
| Що зберігає | довідники, рецептури й версії, журнали | історію цін і знімки собівартості |
| Хто пише | API (Django ORM) у транзакції | Celery з outbox (і звіт, якщо Celery Beat не працює) |
| Джерело істини | так | ні, будується заново з PostgreSQL (`rebuild_analytics`) |
| Схема | міграції Django (`backend/apps/*/migrations`) | міграції Django, `migrate --database analytics` |

Як дані переходять з однієї БД в іншу — у [ARCHITECTURE.md](ARCHITECTURE.md#аналітика-дві-бд).

## Спільні правила PostgreSQL
- Довідники й документи успадковують `core.BaseModel`: `created_at`, `updated_at`, `deleted_at`. Видалення м'яке:
  рядок отримує `deleted_at` і зникає зі списків, але лишається в базі (кошик, журнал аудиту).
- Документи технолога (етап 5: акти списання на проробку) успадковуватимуть `core.documents.Document`: `number`,
  `date`, `status` (`DRAFT` → `POSTED` | `CANCELLED`); номер видається під час проведення з `DocumentCounter`
  під блокуванням рядка, тож номери йдуть без пропусків.
- Гроші, маси й відсотки — `numeric` (Django `DecimalField`), ніколи не `float`.
- Таблиць обліку (склади, партії, продажі, гроші, зарплата) немає: це веде 1С.

## PostgreSQL: загальна схема
Зв'язки між модулями; поля кожної таблиці — у діаграмах нижче.

```mermaid
erDiagram
    USER ||--o{ AUDIT_LOG : "дії"
    USER ||--o{ EXCHANGE_LOG : "обмін з 1С"
    CATEGORY ||--o{ INGREDIENT : ""
    CATEGORY ||--o{ RECIPE : ""
    INGREDIENT ||--o{ PRICE : "історія цін"
    INGREDIENT ||--o{ INGREDIENT_ALIAS : "синоніми"
    RECIPE ||--o{ RECIPE_ALIAS : "синоніми"
    RECIPE ||--o{ RECIPE_VERSION : "версії"
    RECIPE_VERSION ||--o{ RECIPE_LINE : "склад"
    RECIPE_LINE }o--o| INGREDIENT : "сировина, пакування"
    RECIPE_LINE }o--o| RECIPE : "напівфабрикат"
    RECIPE ||--o{ TRIAL_BAKE : "пробні випікання"
```

## Ядро: користувачі, аудит, сповіщення
```mermaid
erDiagram
    USER ||--o{ AUDIT_LOG : "хто змінив"
    USER }o--o{ NOTIFICATION : "прочитав (read_by)"
    USER ||--o{ EXCHANGE_LOG : "запустив обмін"
    USER ||--o| USER_AVATAR : "аватар"

    USER {
        string username
        string role "одна з 6 ролей (core/rbac.py)"
        string last_name
        string first_name
        string patronymic "по батькові"
        string email "унікальний без урахування регістру (перевіряє сервіс)"
        string phone
        string position "посада"
        string language "uk|en — мова інтерфейсу з профілю"
        string theme "system|light|dark"
        bool email_notifications "листи з важливими сповіщеннями"
        datetime avatar_updated_at "версія аватара (у підписаному посиланні)"
        string totp_secret "секрет двофакторного входу (Base32), порожній — вимкнено"
        bool totp_enabled "двофакторний вхід підтверджено першим кодом"
        bigint totp_last_step "крок часу останнього прийнятого коду: той самий код удруге не пройде"
        bool is_active "деактивація замість видалення"
    }
    USER_AVATAR {
        bigint user_id PK
        bytea data "WebP 256×256, ~10–30 КБ"
        string content_type
        datetime updated_at
    }
    AUDIT_LOG {
        datetime at
        string entity
        bigint entity_id
        string action "create|update|delete|approve|cancel|…"
        json before
        json after
    }
    NOTIFICATION {
        datetime created_at
        string role "кому"
        enum level "INFO|WARNING|DANGER"
        string title
        text body
        string link
        string key "унікальний, від дублів"
        datetime emailed_at "коли надіслано лист (порожньо — ще ні)"
    }
    DOCUMENT_COUNTER {
        string prefix
        int year
        int last "останній виданий номер"
    }
    EXCHANGE_LOG {
        datetime started_at
        datetime finished_at
        enum direction "IMPORT|EXPORT"
        enum source "FILE|HTTP|SCHEDULE"
        enum status "OK|PARTIAL|DRY_RUN|ERROR"
        json stats
        json errors
    }
```

**Аватари в PostgreSQL.** Диск контейнера ефемерний (так було й на колишньому Render): файл у `MEDIA` зник би після
деплою чи перезапуску без окремого тому. Тому картинка лежить у таблиці `core_useravatar` (окремо від `core_user`, щоб списки користувачів не
читали байти). Сервер перекодовує кожне завантаження (Pillow) у квадратний WebP 256×256: зникають EXIF із геомітками,
анімація й зайві мегабайти, рядок займає ~10–30 КБ. Віддає її `GET /api/avatars/<підпис>/` без JWT (тег `<img>` не
надсилає заголовків): підпис `django.core.signing` містить id користувача і версію `avatar_updated_at`, тож посилання
не вгадати, а нова картинка отримує нове посилання й кешується браузером назавжди (`immutable`).

## Номенклатура й рецептури
```mermaid
erDiagram
    CATEGORY ||--o{ INGREDIENT : ""
    CATEGORY ||--o{ RECIPE : ""
    INGREDIENT ||--o{ PRICE : "історія цін"
    INGREDIENT ||--o{ INGREDIENT_ALIAS : "синоніми"
    RECIPE ||--o{ RECIPE_ALIAS : "синоніми"
    RECIPE ||--o{ RECIPE_VERSION : "версії"
    RECIPE_VERSION ||--o{ RECIPE_LINE : "склад"
    INGREDIENT ||--o{ RECIPE_LINE : "сировина / пакування"
    RECIPE ||--o{ RECIPE_LINE : "напівфабрикат (semi)"
    RECIPE ||--o{ TRIAL_BAKE : "пробні випікання"
    RECIPE ||--o| COST_BASELINE : "база сповіщень про собівартість"
    RECIPE ||--o| TECH_CARD : "дані техкарти"
    RECIPE ||--o{ MONTHLY_OUTPUT : "випуск за місяць з 1С"

    INGREDIENT {
        string name
        enum kind "RAW|PACK"
        enum unit "kg|g|l|ml|pcs|m"
        decimal unit_mass_g
        decimal waste_pct
        json allergens "коди алергенів"
        int shelf_life_days
        string external_id "GUID 1С"
        string code_1c "код у 1С"
        string group_1c "група в 1С"
        string ean "штрихкод"
        decimal dry_matter_pct "сухі речовини, %"
        decimal sugar_pct "цукор, %"
        decimal sat_fat "насичені жири, г/100 г"
        decimal salt "сіль, г/100 г"
        text composition "склад-компоненти"
        string label_name "назва для етикетки"
    }
    PRICE {
        date date
        decimal price "без ПДВ, за одиницю закупівлі сировини"
        enum source "MANUAL|RECEIPT|IMPORT|1C"
        string doc
        string unit "одиниця ціни в 1С"
        decimal source_price "ціна в джерелі"
        decimal pack_qty "одиниць в упаковці (перерахунок)"
        enum unit_check "порожньо|UNIT|OUTLIER"
        decimal typical_price "медіана цін сировини"
        bool unit_confirmed
    }
    INGREDIENT_ALIAS {
        string alias_key "нормалізована назва"
        string name "назва у джерелі"
        enum source "XLSX|1C|MANUAL|CAKELAB"
        bool confirmed
    }
    RECIPE_ALIAS {
        string alias_key "нормалізована назва, унікальна"
        string name "стара назва з 1С або заголовок блоку xlsx"
        enum source "XLSX|1C|MANUAL"
        bool confirmed
    }
    RECIPE {
        enum kind "PRODUCT|SEMI"
        enum scope "PRODUCTION|LAB"
        enum status
        decimal piece_mass_g
        decimal overhead_pct
        decimal markup_pct
        decimal actual_price
        string actual_price_type
        json may_contain
        int shelf_life_hours
        string ean "штрихкод виробу з 1С"
        string brand "марка з 1С (лінійка)"
        string group_1c "група ТМЦ з 1С (мережа СТМ)"
        string normative_doc "ДСТУ / ТУ з властивостей 1С"
        json onec_props "додаткові властивості ТМЦ з 1С"
    }
    MONTHLY_OUTPUT {
        date month "перший день місяця"
        decimal qty "випуск у базовій одиниці"
        enum unit "kg|pcs"
    }
    RECIPE_VERSION {
        int no
        enum status "DRAFT|PENDING|APPROVED|SUPERSEDED"
        decimal yield_g
        text process
    }
    RECIPE_LINE {
        int pos
        enum type "RAW|SEMI|PACK"
        decimal qty
        enum unit "g|pcs"
        decimal waste_pct
    }
    TECH_CARD {
        string number "№ рецептури"
        json organoleptic "форма, поверхня, колір, смак, запах"
        json physchem "норми й допуски для НФ і виробу"
        json micro "мікробіологічні показники"
        json toxic "токсичні елементи (порожньо — типові)"
        text mycotoxins "мікотоксини й пестициди"
    }
    COST_BASELINE {
        decimal cost_per_kg "собівартість 1 кг, від якої рахується ріст"
        datetime updated_at
    }
    TRIAL_BAKE {
        date date
        decimal batch_g
        decimal actual_yield_g
        int taste
        int look
        int texture
        int aroma
        string decision
    }
```
Затверджена версія незмінна; будь-яка зміна — нова версія. Виробнича рецептура не може містити лабораторний НФ,
цикли в складі заборонено (перевірка на сервері).

Назва з 1С — головна і для сировини, і для рецептур. Попередня назва (до перейменування менеджерами в 1С) і назви з
файлу технолога зберігаються синонімами (`catalog_ingredientalias`, `recipes_recipealias`): за ними знаходять
позицію імпорт xlsx, пошук і зіставлення. Напівфабрикат, який 1С надсилає і як ТМЦ, і з власним нормативом, у складі —
рядок `SEMI` з посиланням на рецептуру; його копія-ТМЦ м'яко видаляється (`manage.py relink_semis`).

`recipes_monthlyoutput` — випуск виробу за місяць з регістру 1С «Производство» (унікальні `recipe` + `month`;
обмін перезаписує місяць цілком). З нього — середній випуск за 3 останні повні місяці (`selectors.output_stats`):
порядок у «Розборі чернеток», вплив зміни собівартості в ₴ на місяць і відбір виробів для перевірки етикеток за
даними 1С. Картку виробу (ЕАН, маса, марка, група, додаткові властивості, термін придатності з них, статус
«Знятий з виробництва») оновлює обмін з довідника ТМЦ 1С (`apps/integration_1c/props.py`).

`recipes_saleprice` — ціни продажу виробу з 1С: історія за типами цін (унікальні `recipe` + `price_type` + `date`;
`unit` — шт чи кг, `vat_included` — тип ціни з ПДВ). Основна ціна без ПДВ записується в `recipes_recipe.actual_price`
разом з `actual_price_type`, `actual_price_date`, `actual_price_unit` (порожній тип — ціну ввели вручну) і дає маржу
калькуляції, реєстру й екрана «Маржа» (docs/calc-rules.md §28–§29). У проробці (`trials_scenario`) —
`planned_price` (₴/кг без ПДВ) і `target_margin_pct`: маржа нового виробу до появи ціни в 1С (§30).

Дані виробництва з 1С (нічний обмін; лише читання на сайті): `recipes_productionfact` — факт і норма витрат
складника на виріб за місяць (унікальні `recipe` + `month` + `item_guid`; `ingredient` або `semi` — посилання,
якщо складник знайдено), `recipes_productdefect` — брак і списання за місяць і причиною (`source` PRODUCTION або
WRITEOFF), `recipes_oneccost` — собівартість 1С за одиницю за місяць з розбивкою (сировина, праця, енергія,
змінні, постійні). У сировини (`catalog_ingredient`) — `stock_qty`/`stock_at`, залишок на всіх складах;
`catalog_ingredientanalog` — замінники (унікальні `ingredient` + `analog` + `product_guid`; порожній
`product_guid` — для всіх виробів).

## Проробки, списання й технологічні інструкції

```mermaid
erDiagram
    RECIPE ||--o{ SCENARIO : "проробки"
    SCENARIO ||--o{ SCENARIO_LINE : "склад сценарію"
    SCENARIO ||--o{ SCENARIO_SUPPLIER : "інший постачальник"
    INGREDIENT ||--o{ SCENARIO_SUPPLIER : ""
    RECIPE ||--o{ WRITE_OFF : "акти списання"
    SCENARIO |o--o{ WRITE_OFF : "за сценарієм"
    WRITE_OFF ||--o{ WRITE_OFF_LINE : "сировина"
    INGREDIENT ||--o{ WRITE_OFF_LINE : ""
    RECIPE ||--o| TECH_INSTRUCTION : "ТІ"

    SCENARIO {
        string name
        enum status "OPEN|ACCEPTED|REJECTED"
        decimal yield_g
        text comment
    }
    SCENARIO_LINE {
        int pos
        enum type "RAW|SEMI|PACK"
        decimal qty
        enum unit "g|pcs"
        decimal waste_pct
        decimal price "ціна сценарію; порожньо — з 1С"
    }
    SCENARIO_SUPPLIER {
        string supplier "постачальник з цін закупівлі"
        decimal price "його остання ціна на момент вибору"
        date price_date
    }
    WRITE_OFF {
        string number "СП-рік-NNNNN"
        date date
        enum status "DRAFT|POSTED|CANCELLED"
        decimal batch_g "маса заміса"
        string purpose
    }
    WRITE_OFF_LINE {
        decimal qty "в одиницях закупівлі"
        string unit
        decimal price
        decimal amount
    }
    TECH_INSTRUCTION {
        string number "номер ТІ"
        json sections "лише змінені технологом розділи"
    }
```
Сценарій — окрема копія складу: зміни в ньому не торкаються версій рецептури. `SCENARIO_SUPPLIER`
(`trials_scenariosupplier`, одна сировина — один постачальник на сценарій) — проробка з іншим постачальником:
його ціна діє в усьому дереві виробу, зокрема в НФ (calc §25). Акт списання — документ (як
інші документи ядра): чернетка рахується програмою, проведення ідемпотентне, у 1С вивантажується файлом.

## Сервіс етикеток (схема `labels`)
Таблиці FastAPI-сервісу (`services/labels`, SQLAlchemy 2, міграції Alembic, версія — `labels.alembic_version`).
Користувач — лише `id` і ім'я з CakeERP (зовнішнього ключа між схемами немає: сервіс окремий).
```mermaid
erDiagram
    JOB ||--o{ JOB_FILE : "файли"
    JOB ||--o{ JOB : "пакет → пари"
    JOB {
        int id
        string kind "audit, batch, layout, reference, translate"
        string status "queued, running, done, failed"
        float progress
        json options
        json result "протокол: розбіжності, статистика"
        string verdict
        int recipe_id "еталон — етикетка рецептури, null = файл"
        int parent_id "пакет"
        int created_by_id
        datetime deleted_at "приховано, не видаляється"
    }
    JOB_FILE {
        int id
        int job_id
        string role "layout, reference, text_layer, … або результат"
        string name
        int size
        string sha256
        bytea data "null = великий файл на диску"
        string path "шлях на диску сервісу"
    }
    DECISION {
        int id
        string reference_sha "діє для всіх звірок з цим еталоном"
        string fingerprint
        string action "dismiss, absent"
        datetime revoked_at "скасовано, не видаляється"
    }
```
```mermaid
erDiagram
    TRANSLATION_CACHE {
        int id
        string engine "deepl"
        string source_lang "de, pl, …"
        string target_lang "uk"
        string text_hash "SHA-256 фрази, унікальний разом з engine і source_lang"
        text text
        text translated
        datetime created_at
    }
```
`TRANSLATION_CACHE` береже місячний ліміт DeepL: перекладена фраза вдруге не надсилається.

Файли до 20 МБ лежать у `job_file.data`, більші (макети друкарні до 300 МБ) — на диску сервісу, у базі лише `path`.

## Outbox аналітики (у PostgreSQL)
```mermaid
erDiagram
    OUTBOX {
        bigint id
        string stream "prices"
        json payload
        datetime created_at
        datetime sent_at "null = ще не надіслано"
    }
```
Подія пишеться в `OUTBOX` у тій самій транзакції, що й зміна ціни, тож вона існує тоді й лише тоді,
коли зміну зафіксовано.

## SQLite: аналітична БД
Друга база Django (`DATABASES["analytics"]`, файл `ANALYTICS_DB_PATH`). Маршрутизатор
`apps/analytics/routers.py` спрямовує в неї моделі `PriceEvent` і `RecipeCostSnapshot`, а всі інші — у PostgreSQL;
міграції кожної моделі застосовуються лише у «своїй» базі (`migrate --database analytics`).
Зовнішніх ключів між базами немає (Django їх не підтримує): назви довідників збережено в самих рядках,
щоб звіти не робили JOIN. Пунктиром показано, з якої таблиці PostgreSQL походять дані.

```mermaid
erDiagram
    ANALYTICS_PRICEEVENT {
        bigint price_id UK
        date date
        bigint ingredient_id
        varchar ingredient
        varchar supplier
        decimal price
        bool deleted
        bigint version
    }
    ANALYTICS_RECIPECOSTSNAPSHOT {
        datetime at
        bigint recipe_id
        varchar recipe
        varchar kind
        decimal cost_per_kg "null = неповна"
        bool complete
    }
    PRICE ||..o{ ANALYTICS_PRICEEVENT : "outbox (prices)"
    RECIPE ||..o{ ANALYTICS_RECIPECOSTSNAPSHOT : "щодня"
```

| Таблиця | Ключ | Як рахувати |
|---|---|---|
| `analytics_priceevent` | унікальний `price_id` | один рядок на ціну; новіша подія (`version` = id outbox) замінює старішу, старіша не перезаписує новішу; `deleted` — ціну видалено |
| `analytics_recipecostsnapshot` | індекс `(recipe_id, at)` | знімок планової собівартості 1 кг; NULL — неповна |

Чому SQLite: аналітична база — відновлювана копія, а не джерело істини. Вона не потребує окремого сервера,
працює в тому самому контейнері й будується заново командою `rebuild_analytics` (під час старту контейнера,
якщо файл порожній). Режим WAL дозволяє API читати, поки воркер Celery пише.

Звіти (`apps/analytics/reports.py`): ціна за днями, собівартість 1 кг за днями, найбільші зміни цін і собівартості
за період (перше й останнє значення, зміна у відсотках — `calc.change_pct`). Рядки вибирає ORM, агрегує Python
у Decimal, бо SQLite рахує AVG у float.

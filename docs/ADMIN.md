# Адмінка Django: шпаргалка до захисту

Адреса: `/admin/` (локально http://localhost:8000/admin/, демо: `admin` / `admin12345` після `seed_demo`).
Код: `backend/apps/*/admin.py`. Тести: `backend/tests/test_course_topics.py` (усі тести з `admin` у назві).

## Коротко: що це й навіщо
Адмінка Django — вбудований інтерфейс для адміністратора й розробника: знайти запис, виправити поле, подивитися
журнал. Користувачі (технологи, економісти, цех) працюють у React-інтерфейсі, а не тут. Тому в адмінці лише
основні дані програми, і діють ті самі правила, що в API:
- нічого не видаляється фізично: замість «Видалити» є дія «М'яко видалити» й «Відновити»;
- кожне створення й зміна пишеться в журнал дій (AuditLog) зі станом «до» і «після»;
- затверджену («чинну») версію рецептури змінити не можна: усі поля й рядки складу лише для читання;
- статус версії й проведення акта змінюються лише через сайт (там перевірки прав і правил);
- користувача не видаляють, а деактивують через сервіс `update_user`.

## Що є в адмінці (5 розділів, 9 моделей)

| Розділ | Модель | Що там | Як налаштовано |
|---|---|---|---|
| Користувачі й журнал дій | Користувачі | логін, ПІБ, роль, профіль | фільтри за роллю й активністю, дії «Деактивувати/Активувати», видалення немає |
| | Журнал дій | хто, коли, що змінив (до/після) | лише перегляд: додати, змінити, видалити не можна; `date_hierarchy` за часом |
| Сировина і пакування | Сировина та упаковка | картка сировини з 1С | остання ціна й група 1С у списку (`Subquery`), фільтри «Без ціни» і «Харчова цінність», inline синоніми й ціни, групи полів |
| | Ціни | історія цін постачальників | пошук за сировиною, постачальником і документом, навігація за датами |
| Рецептури | Рецептури | картка виробу/напівфабрикату | фільтр «чинна версія», кількість версій, посилання на сторінку цеху, вивантаження в CSV, inline версій |
| | Версії рецептур | склад рецептури | inline рядків складу, поле «Калькуляція» (собівартість за 1 кг і причини неповної), чинна — лише читання |
| Проробки | Проробки | сценарії «що-якщо» | inline складу проробки й постачальників |
| | Акти списання на проробку | документ для 1С | рядки лише для перегляду; проведений акт повністю лише для читання |
| Обмін з 1С | Журнал обміну з 1С | кожен сеанс обміну | лише перегляд; фільтри за напрямом, джерелом і статусом, пошук за файлом і пакетом |

## Що свідомо прибрано з адмінки (функції працюють, зник лише пункт)
- **Групи** (`auth.Group`). Права в CakeERP тримаються на ролі (`User.role`, матриця в `apps/core/rbac.py`,
  перевірка — `RolePermission` у кожному view). Групи й окремі дозволи користувача не використовуються, тому
  з картки користувача теж прибрано поля «Групи» і «Дозволи користувача».
- **Token Blacklist** (`OutstandingToken`, `BlacklistedToken`). Службові таблиці simplejwt: кожен refresh-токен
  після оновлення чи виходу потрапляє в чорний список. Їх веде бібліотека сама.
- **Черга подій аналітики** (`Outbox`). Технічний буфер між PostgreSQL і SQLite: його заповнює запис, а розбирає Celery.
- **Категорії** (`Category`). Їх заповнював лише старий імпорт CakeLab, тож на сервері таблиця порожня; групу
  сировини й рецептури приносить з 1С поле «група в 1С» (`group_1c`), воно й показано в списках. Сайт і API
  категорії поки підтримують (фільтр, проробки), модель не видалено.
- **Пробні випікання** (`TrialBake`). Стара модель із CakeLab, у меню сайту її немає (проробки замінили її).

Прибрано через `admin.site.unregister(...)` або просто без `@admin.register`, моделі й таблиці лишилися.

## Де це в коді

### Заголовок і прибирання службового — `apps/core/admin.py`
```python
admin.site.site_header = _l("CakeERP — адміністрування")
admin.site.site_title = _l("CakeERP")
admin.site.index_title = _l("Довідники, рецептури й користувачі")

for _model in (Group, OutstandingToken, BlacklistedToken):
    if _model is not None and admin.site.is_registered(_model):
        admin.site.unregister(_model)
```
`token_blacklist` стоїть в `INSTALLED_APPS` раніше за `apps.core`, тому на момент імпорту нашого `admin.py`
його моделі вже зареєстровані, і `unregister` спрацьовує.

Назви розділів — `verbose_name` у `apps.py` (`CoreConfig.verbose_name = _l("Користувачі й журнал дій")`), назви
моделей і колонок — `verbose_name` у `Meta` і в полях моделі. Усе через `gettext_lazy`, тому з «EN» адмінка
англійською (переклади в `backend/locale/en/LC_MESSAGES/django.po`).

### Спільні домішки — `apps/core/admin.py`
```python
class AuditedAdmin(admin.ModelAdmin):
    def save_model(self, request, obj, form, change):
        before = snapshot(type(obj)._base_manager.get(pk=obj.pk)) if change and obj.pk else None
        super().save_model(request, obj, form, change)
        log(request.user, obj, "update" if change else "create", before=before, after=snapshot(obj))


class SoftDeleteAdmin(AuditedAdmin):
    actions = ["soft_delete_selected", "restore_selected"]

    def get_list_filter(self, request):
        return [*super().get_list_filter(request), DeletedFilter]   # «Чинні / Видалені / Усі»

    def get_queryset(self, request):
        return self.model.all_objects.all()                          # разом із видаленими, фільтр вирішує

    def has_delete_permission(self, request, obj=None):
        return False                                                 # кнопки «Видалити» немає
```
Обидві — звичайне наслідування класів: кожна адмінка з м'яким видаленням успадковує `SoftDeleteAdmin`.

### Журнал лише для читання — `AuditLogAdmin`
```python
def has_add_permission(self, request): return False
def has_change_permission(self, request, obj=None): return False
def has_delete_permission(self, request, obj=None): return False
```
Так само зроблено `ExchangeLogAdmin` в `apps/integration_1c/admin.py`.

### Сировина — `apps/catalog/admin.py`
```python
@admin.register(Ingredient)
class IngredientAdmin(SoftDeleteAdmin):
    list_display = ("name", "kind", "unit", "group_1c", "price_display", "has_nutrition", "code_1c", "needs_review")
    list_filter = ("kind", "unit", "needs_review", "allergens_verified", NutritionFilter, PriceFilter)
    search_fields = ("name", "code_1c", "ean", "aliases__name")
    inlines = [AliasInline, PriceInline]

    def get_queryset(self, request):
        last = Price.objects.filter(ingredient=OuterRef("pk"), deleted_at__isnull=True).order_by("-date", "-id")
        return super().get_queryset(request).annotate(last_price=Subquery(last.values("price")[:1]))
```
- `Subquery` дає останню ціну одним SQL-запитом на всю сторінку, без N+1.
- `PriceFilter` і `NutritionFilter` — власні фільтри (`SimpleListFilter`: `lookups()` дає варіанти, `queryset()` фільтрує).
- Пошук `aliases__name` шукає і за старими назвами з xlsx технолога (синоніми).
- `fieldsets` групують поля картки: «1С», «Харчова цінність на 100 г», «Етикетка», «Службове» (згорнуто).
- Дії «Позначити перевіреними» / «потребує перевірки» — `@admin.action`, кожна зміна пишеться в журнал.

### Рецептури — `apps/recipes/admin.py`
```python
LOCKED = {"APPROVED", "SUPERSEDED"}

class LineInline(admin.TabularInline):
    model = RecipeLine
    autocomplete_fields = ("ingredient", "semi")

    def has_change_permission(self, request, obj=None):
        return not self._locked(obj) and super().has_change_permission(request, obj)


@admin.register(RecipeVersion)
class RecipeVersionAdmin(AuditedAdmin):
    inlines = [LineInline]

    def get_readonly_fields(self, request, obj=None):
        base = ("status", "created_by", ..., "costing")
        if obj is not None and obj.status in LOCKED:
            return [*(f.name for f in obj._meta.fields), "costing"]   # чинна — усе лише читання
        return base

    @admin.display(description=_l("Калькуляція"))
    def costing(self, obj):
        res, _resolver = calc_for(obj.recipe, obj)      # ті самі чисті функції calc.py, що й API
        ...
```
- Склад редагується рядками на сторінці версії (inline), з автодоповненням сировини й напівфабрикатів.
- «Калькуляція» рахується тими самими функціями, що й на сайті (`apps/recipes/calc.py`), і показує причини
  неповної собівартості (немає ціни, немає маси тощо), бо відсутня ціна — не нуль.
- `RecipeAdmin`: анотації `Count("versions")` і `Max(... filter=Q(status="APPROVED"))` для колонок «версій» і
  «чинна версія», фільтр `ApprovedFilter`, дія «Вивантажити в CSV» (з BOM, щоб Excel відкрив кирилицю).

### Проробки — `apps/trials/admin.py`
Inline складу проробки (`ScenarioLineInline`) і постачальників (`ScenarioSupplierInline`). Акт списання: рядки
лише для перегляду (їх рахує сервіс), проведений акт — усі поля лише для читання:
```python
def get_readonly_fields(self, request, obj=None):
    if obj is not None and obj.status != "DRAFT":
        return [f.name for f in obj._meta.fields]
```

### Захист входу — `config/urls.py`
```python
admin.site.login = throttle_login_form(admin.site.login)
```
Той самий ліміт спроб входу (`THROTTLE_LOGIN`), що й для API: перебір пароля до адмінки отримує 429.
Пускає лише `is_staff=True` (у демо — роль ADMIN).

## Як показати на захисті
**На демоданих (рекомендовано)** — на своєму ПК, без Docker, справжніх даних там немає:
```sh
cd backend
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements-dev.txt
set CELERY_EAGER=1
python manage.py migrate
python manage.py migrate --database analytics
python manage.py seed_demo
python manage.py runserver
```
Відкрити http://localhost:8000/admin/, увійти `admin` / `admin12345`. Без `POSTGRES_DB` база — локальний SQLite.

**На робочому сайті** — там реальні рецептури й ціни з 1С; показувати лише якщо це не таємниця.

Порядок показу (2–3 хвилини):
1. Головна: 5 розділів і 9 моделей українською, заголовок «CakeERP — адміністрування».
2. «Сировина та упаковка»: колонка «остання ціна», фільтр «Без ціни», пошук за синонімом, картка з групами полів
   і inline цін.
3. «Рецептури» → фільтр «чинна версія: Немає» → дія «Вивантажити в CSV».
4. «Версії рецептур» → чинна версія: усе лише для читання, поле «Калькуляція»; чернетка — рядки можна змінити.
5. М'яко видалити сировину → фільтр «стан: Видалені» → «Відновити».
6. «Журнал дій»: щойно зроблені зміни зі станом до/після, змінити запис не можна.

## Ймовірні питання й відповіді
**Навіщо адмінка, якщо є React-інтерфейс?**
Для адміністратора й розробника: швидко знайти й виправити запис, подивитися журнали. Користувачі працюють на сайті.

**Як зареєструвати модель в адмінці?**
Декоратор `@admin.register(Model)` над класом `ModelAdmin` (або `admin.site.register(Model, ModelAdmin)`). Django
знаходить `admin.py` кожного застосунку сам (`autodiscover` у `django.contrib.admin`).

**Як прибрати модель з адмінки?**
Не реєструвати її або `admin.site.unregister(Model)` для чужих моделей (так прибрано групи й токени JWT).
Таблиця й функції лишаються.

**Що таке `list_display`, `list_filter`, `search_fields`?**
Колонки списку; фільтри праворуч; поля, за якими шукає рядок пошуку (`__` — пошук через зв'язок, напр. `aliases__name`).

**Як показати в списку обчислене значення без N+1?**
Анотувати `get_queryset` (`Subquery`, `Count`, `Max`) і вивести метод з `@admin.display(ordering=...)`.
Для зв'язків — `list_select_related`.

**Що таке inline?**
Редагування пов'язаних записів на сторінці батька: `TabularInline` (таблицею) чи `StackedInline`. У нас рядки складу
на сторінці версії, ціни й синоніми на картці сировини.

**Як зробити поле чи весь запис лише для читання?**
`readonly_fields` або `get_readonly_fields()` залежно від об'єкта (чинна версія — усі поля); заборона дій —
`has_add/change/delete_permission()` повертають `False`.

**Як зробити власний фільтр?**
Клас `SimpleListFilter`: `title`, `parameter_name`, `lookups()` (варіанти), `queryset()` (фільтрація).

**Як зробити власну дію над вибраними?**
Метод з `@admin.action(description=...)`, назва в `actions`. Приклади: м'яке видалення, «перевірено», CSV, деактивація.

**Чому немає кнопки «Видалити»?**
Правило проєкту: нічого не видаляємо фізично (історія, посилання з рецептур, аудит). `has_delete_permission`
повертає `False`, а є дія «М'яко видалити» (заповнює `deleted_at`) з «Відновити».

**Чи пишуться зміни з адмінки в журнал?**
Так: `AuditedAdmin.save_model` записує стан до й після, дії пишуть свої записи (`delete`, `restore`, `deactivate`).

**Чому чинну версію не можна змінити в адмінці?**
Затверджена версія незмінна (на неї спирається виробництво); будь-яка зміна — нова версія. Правило діє і в API
(`apps/recipes/services.py`), і в адмінці (`get_readonly_fields`, `has_*_permission` в inline).

**Хто може зайти в адмінку?**
Користувач з `is_staff=True` (у нас — адміністратор). Що він бачить, вирішують `has_*_permission`; суперкористувач —
усе. Ролі сайту (технолог, економіст...) — окремо, у `rbac.py`.

**Чому немає груп Django?**
Ролей шість і вони фіксовані; матриця прав у коді (`rbac.py`) перевіряється на сервері в кожному view і
тестується. Групи в базі можна змінити руками, і права розійшлися б із документацією.

**Як адмінка стала українською?**
`LANGUAGE_CODE = "uk"`, стандартні тексти Django вже перекладені; наші — `verbose_name` через `gettext_lazy`,
англійська — у `django.po`. Мову бере `UserLanguageMiddleware` (`apps/core/middleware.py`) з профілю
користувача, а не з мови браузера: інакше англійський Chrome відкривав адмінку англійською. Сторінка входу —
за мовою браузера.

**Як захищено вхід в адмінку?**
Ліміт спроб (`throttle_login_form` в `config/urls.py`), HTTPS на сервері, CSRF у формах Django. Слабке місце:
двофакторний вхід є лише в програмі, для адмінки наступний крок — django-otp.

**Як це перевірено тестами?**
`tests/test_course_topics.py`: усі списки відкриваються, у головній лише 5 розділів і 9 моделей, службові адреси
дають 404, фільтри й пошук сировини, м'яке видалення й відновлення пишуться в журнал, чинна версія лише для
читання, «Калькуляція» на сторінці версії, журнали не дають додати запис, CSV, деактивація замість видалення.

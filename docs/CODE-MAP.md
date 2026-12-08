# Шпаргалка по коду CakeERP — до питань викладача

Побудовано за темами курсу Python Pro, у порядку, як їх проходили. Для кожної теми:
**де в коді** (файл) → **фрагмент** (справжній, скорочений `…`) → **що робить** → **питання викладача й відповідь**
на 1–2 речення. Наприкінці — каверзні питання й «де що шукати» однією таблицею.

> Як відповідати на «покажіть, де…»: бекенд — `backend/apps/<застосунок>/`, у кожному однакові шари:
> `models.py` → `selectors.py` (читання) → `services.py` (запис і правила) → `serializers.py` / `views.py` (лише HTTP).
> Розрахунки — лише `recipes/calc.py`.

| Застосунок | Що в ньому |
|---|---|
| [core](../backend/apps/core/) | користувачі й ролі, вхід (JWT, Google, 2FA), журнал дій, сповіщення, кеш, WebSocket, PDF/Excel |
| [catalog](../backend/apps/catalog/) | сировина і пакування, ціни, синоніми назв, КБЖВ |
| [recipes](../backend/apps/recipes/) | рецептури, версії, затвердження, калькуляція, техкарта й PDF, «Розбір чернеток», сторінки цеху |
| [trials](../backend/apps/trials/) | проробки «що-якщо», інший постачальник, акт списання |
| [integration_1c](../backend/apps/integration_1c/) | обмін з 1С, імпорт xlsx технолога, зіставлення назв |
| [analytics](../backend/apps/analytics/) | друга база (SQLite): історія цін і собівартості, звіти |

---

## 1. Python: типи, dataclass, Protocol, ООП

**[backend/apps/recipes/calc.py](../backend/apps/recipes/calc.py)**

```python
class Resolver(Protocol):                       # «інтерфейс»: будь-що з цими методами
    def ingredient(self, id: int) -> IngredientData | None: ...
    def recipe(self, id: int) -> RecipeInput | None: ...

@dataclass
class LineCalc: …                               # результат по рядку рецептури, усе в Decimal
```

**[backend/apps/trials/services.py](../backend/apps/trials/services.py)** — наслідування й перевизначення методу

```python
class ScenarioResolver(DbResolver):
    def ingredient(self, id):
        data = super().ingredient(id)
        if data is not None and id in self.prices:            # ціна проробки поверх ціни з 1С
            return dataclasses.replace(data, price=self.prices[id])
        return data
```

**Що робить.** Розрахунок не знає про базу: йому дають `Resolver`. Справжній — `DbResolver` (з БД), для проробки —
`ScenarioResolver` (підмінені ціни), у тестах — простий словник. mypy у суворому режимі: кожна функція з типами.

- **Навіщо Protocol, а не базовий клас?** — Структурна типізація: тестовий резолвер не мусить успадковуватися,
  досить мати ті самі методи; mypy це перевіряє.
- **Чому Decimal, а не float?** — Гроші й маси: `0.1 + 0.2 != 0.3` у float. Усі ціни, грами й відсотки — `Decimal`.

---

## 2. Залежності, середовище, стиль коду

**[backend/pyproject.toml](../backend/pyproject.toml)** — Poetry + ruff + mypy

```toml
[project]
requires-python = ">=3.13,<3.14"
dependencies = ["Django>=5.2,<5.3", "djangorestframework==3.18.3", "celery==5.7.0", "channels==4.3.2", …]
```

**Що робить.** Залежності з точними версіями (Poetry, `poetry.lock`); для Docker ті самі версії в `requirements.txt` —
тест `tests/test_platform.py` стежить, щоб списки не розійшлися. `ruff` — стиль і лінтер, `mypy --strict` — типи.

- **Навіщо і Poetry, і requirements.txt?** — Poetry для розробки, requirements — для простого `pip install` у Docker;
  тест гарантує, що версії однакові.

---

## 3. Django: моделі, ORM, міграції

**[backend/apps/core/models.py](../backend/apps/core/models.py)**

```python
class BaseModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    objects = AliveManager()          # власний менеджер: лише не видалені
    all_objects = models.Manager()

    class Meta:
        abstract = True

    def soft_delete(self) -> None:
        self.deleted_at = timezone.now()
        self.save(update_fields=["deleted_at", "updated_at"])
```

**Що робить.** Абстрактна модель для всіх таблиць: м'яке видалення, `objects` ховає видалене. Тут же власний `User`
(`AbstractUser` + поле `role`), `AuditLog` (хто, що, «до» і «після»), `Notification`.

**[backend/apps/recipes/selectors.py](../backend/apps/recipes/selectors.py)** — читання без N+1

```python
qs = Recipe.objects.select_related("category").prefetch_related("versions", "aliases")

class DbResolver:
    def preload(self, recipe_ids):   # пачками, по рівнях вкладеності НФ: 1284 запити → 11
```

- **Що таке N+1 і де ви його знайшли?** — Коли на кожен рядок списку йде ще запит. Навантажувальний тест показав
  1284 запити на реєстр калькуляцій; `preload` + `select_related/prefetch_related` дали 11.
- **Чому не видаляєте записи?** — Рецептури посилаються на сировину, а історія потрібна для аудиту; `soft_delete`
  ховає запис, але зв'язки й журнал лишаються.
- **Як змінюєте схему?** — `makemigrations`; у CI `makemigrations --check` падає, якщо міграцію забули.

---

## 4. Адмінка Django

Повна шпаргалка по адмінці зі скрінами кроків — [ADMIN.md](ADMIN.md).
У адмінці **5 розділів і 9 моделей** з українськими назвами (`verbose_name`): «Користувачі й журнал дій»,
«Сировина і пакування», «Рецептури», «Проробки», «Обмін з 1С».

**[backend/apps/core/admin.py](../backend/apps/core/admin.py)** — заголовок і прибирання службового

```python
admin.site.site_header = _l("CakeERP — адміністрування")
admin.site.index_title = _l("Довідники, рецептури й користувачі")

for _model in (Group, OutstandingToken, BlacklistedToken):
    if _model is not None and admin.site.is_registered(_model):
        admin.site.unregister(_model)
```

**[backend/apps/catalog/admin.py](../backend/apps/catalog/admin.py)** — сировина

```python
class IngredientAdmin(SoftDeleteAdmin):
    """Картка сировини: остання ціна підтягується одним підзапитом (без N+1)…"""
    list_display = ("name", "kind", "unit", "group_1c", "price_display", "has_nutrition", "code_1c", "needs_review")
    list_filter = ("kind", "unit", "needs_review", "allergens_verified", NutritionFilter, PriceFilter)
    search_fields = ("name", "code_1c", "ean", "aliases__name")
```

**[backend/apps/recipes/admin.py](../backend/apps/recipes/admin.py)** — версія рецептури з калькуляцією

```python
@admin.display(description=_l("Калькуляція"))
def costing(self, obj):
    res, _resolver = calc_for(obj.recipe, obj)      # ті самі чисті функції calc.py, що й API
    ...                                             # собівартість за 1 кг і причини неповної
```

**Що робить.** Колонки з анотаціями (`Subquery` на останню ціну, `Count("versions")`), власні фільтри
(`SimpleListFilter`), inline (синоніми й ціни сировини, рядки складу версії, склад і постачальники проробки), дії
«М'яко видалити / Відновити», «Деактивувати» користувача, вивантаження в CSV. Чинна версія рецептури й проведений
акт — лише для читання, кожна зміна — в `AuditLog`.

**Що свідомо прибрано** (моделі й таблиці лишилися, зник лише пункт меню): групи Django (права тримаються на
ролі в `rbac.py`), `token_blacklist` (службові таблиці simplejwt), `Outbox` (технічна черга між PostgreSQL і SQLite),
`TrialBake` (стара модель із CakeLab, її замінили проробки), порожні «Категорії» (їх заповнював лише старий імпорт
CakeLab; у списках сировини й рецептур замість категорії тепер «група в 1С», `group_1c`).

- **Навіщо адмінка, якщо є React?** — Для адміністратора й розробника: швидко знайти й виправити запис, подивитися
  журнали; права й журнал дій працюють і тут.
- **Як прибрати модель з адмінки?** — `admin.site.unregister(Model)` або просто не реєструвати її; `token_blacklist`
  стоїть в `INSTALLED_APPS` раніше за `apps.core`, тож на момент нашого `admin.py` він уже зареєстрований.
- **Чому калькуляція в адмінці збігається з сайтом?** — Поле «Калькуляція» викликає той самий `calc_for` і чисті
  функції `calc.py`, що й API; окремої формули для адмінки немає.

---

## 5. В'ю, шаблони, форми, CBV, сторінки помилок

**[backend/apps/recipes/workshop.py](../backend/apps/recipes/workshop.py)** — класові в'ю для цеху

```python
class RecipeListView(LoginRequiredMixin, ListView):
    template_name = "workshop/recipe_list.html"
    paginate_by = 50

    def get_queryset(self):
        qs = workshop_recipes().select_related("category").order_by("name")
        q = self.request.GET.get("q", "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q))
        return qs
```

**[backend/apps/core/forms.py](../backend/apps/core/forms.py)** — `ResetRequestForm(PasswordResetForm)`,
`NewPasswordForm(SetPasswordForm)`: відновлення пароля, лист іде через Celery.

**[backend/apps/core/errors.py](../backend/apps/core/errors.py)** — свої 404/500

```python
def page_not_found(request, exception=None):
    if wants_json(request):                                   # /api/… → JSON
        return JsonResponse({"detail": _("Не знайдено.")}, status=404)
    body = loader.get_template("errors/404.html").render({"path": request.path}, request)
    return HttpResponse(body, status=404)                     # браузер → HTML
```

- **Навіщо шаблони, якщо фронтенд на React?** — Сторінки цеху відкриваються з QR-коду на планшеті лінії, а лист
  відновлення пароля — з пошти: вони мають працювати без SPA.
- **Чим CBV кращі за функції?** — Готова пагінація, `get_queryset`, `LoginRequiredMixin`; пишу лише відмінності.

---

## 6. Користувачі, ролі, права

**[backend/apps/core/rbac.py](../backend/apps/core/rbac.py)** — одна матриця прав

```python
ROLES = ["ADMIN", "HEAD_TECHNOLOGIST", "TECHNOLOGIST", "ECONOMIST", "PRODUCTION", "VIEWER"]
MATRIX = {
    "view.prices": _MONEY,                                    # виробництво цін не бачить
    "recipe.approve": ["ADMIN", "HEAD_TECHNOLOGIST"],
    "label.audit": _TECH,
    …
}
def has_perm(role: str, perm: str) -> bool:
    return bool(role) and role in MATRIX.get(perm, [])
```

**[backend/apps/core/permissions.py](../backend/apps/core/permissions.py)**

```python
class RolePermission(BasePermission):
    def has_permission(self, request, view) -> bool:
        perm = view.action_perms.get(view.action) \
            or (view.read_perm if request.method in SAFE_METHODS else view.write_perm)
        return request.user.has_role_perm(perm)
```

**Що робить.** У кожному ViewSet: `read_perm`, `write_perm`, `action_perms`. Ціни ховає ще й серіалізатор
(`HidePricesMixin` — `null` для ролей без `view.prices`). Таблицю прав у [USER-GUIDE.md](USER-GUIDE.md) генерує тест.

- **Чому не Django groups/permissions?** — Ролі фіксовані й прав ~30; матриця в одному файлі читається, тестується
  й генерує документацію. Права моделей Django тут були б зайвим шаром.
- **Що, як приховати кнопку у фронтенді, а запит надіслати вручну?** — Отримаєте 403: перевіряє сервер
  (`RolePermission`), фронтенд лише ховає кнопку.

---

## 7. Middleware і журналювання

**[backend/apps/core/middleware.py](../backend/apps/core/middleware.py)**

```python
class RequestLogMiddleware:
    def __call__(self, request):
        request_id = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex[:12]
        started = time.monotonic()
        response = self.get_response(request)
        response["X-Request-ID"] = request_id
        ms = int((time.monotonic() - started) * 1000)
        level = logging.WARNING if ms >= self.slow_ms or response.status_code >= 500 else logging.INFO
        log.log(level, "%s %s %s %dms user=%s id=%s", request.method, path, response.status_code, ms, user, request_id)
```

**Що робить.** Кожен запит — один рядок журналу (JSON з `LOG_FORMAT=json`) з ідентифікатором; повільні й 5xx —
WARNING; той самий `request_id` іде в Sentry. Плюс метрики Prometheus для `/api/metrics/`.

- **Як знайти помилку користувача?** — Він бачить `X-Request-ID`, за ним шукаю рядок у журналі й подію в Sentry.

**[backend/apps/core/middleware.py](../backend/apps/core/middleware.py)** — `UserLanguageMiddleware`

```python
def __call__(self, request):
    user = getattr(request, "user", None)
    if wants_json(request) or user is None or not user.is_authenticated:
        return self.get_response(request)          # API — за Accept-Language з перемикача UA/EN
    lang = user.language if user.language in codes else settings.LANGUAGE_CODE
    with translation.override(lang):               # адмінка й сторінки цеху — мовою з профілю
        response = self.get_response(request)
    response["Content-Language"] = lang
    return response
```

- **Навіщо друге middleware для мови?** — Браузер шле свій `Accept-Language` (часто англійський), і адмінка
  відкривалась англійською. Для того, хто увійшов, мова береться з профілю; стоїть після `AuthenticationMiddleware`,
  бо потрібен `request.user`.

---

## 8. Тестування (pytest)

**[backend/tests/factories.py](../backend/tests/factories.py)** — factory-boy

```python
class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
    username = factory.Sequence(lambda n: f"user{n}")
    role = "ADMIN"
    password = factory.django.Password("pass12345")
```

**[backend/tests/test_live.py](../backend/tests/test_live.py)** — навіть WebSocket тестується:
`WebsocketCommunicator(app, "/ws/live/", subprotocols=["cakeerp", token])`.

**Що робить.** 439 тестів pytest, покриття бекенду ≈ 95 % (мінімум 80 % у CI); сервіс етикеток — ≈ 230. Фронтенд — Vitest + Testing Library (143),
наскрізні — Playwright (`frontend/e2e`), навантаження — Locust (`loadtest/`).

- **Що саме тестуєте?** — Формули (`calc.py` — кожна зміна формули = тест), права (кожна роль), сервіси
  (затвердження, обмін з 1С з `dry_run`), API, WebSocket; документація теж (матриця прав, биті посилання).
- **Як тестуєте Celery?** — Задача — звичайна функція, у тесті викликаю її напряму; для запуску без воркера є
  `CELERY_EAGER=1` (`CELERY_TASK_ALWAYS_EAGER`), тоді `.delay()` виконується одразу.

---

## 9. Django REST Framework

**[backend/apps/recipes/serializers.py](../backend/apps/recipes/serializers.py)**

```python
class RecipeLineSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    class Meta:
        model = RecipeLine
        fields = ["id", "pos", "type", "ingredient", "semi", "name", "qty", "unit", "waste_pct"]
    def validate(self, data): …                     # НФ-рядок має посилатися на НФ, не на сировину
```

**[backend/apps/recipes/views.py](../backend/apps/recipes/views.py)**

```python
class RecipeViewSet(ExportMixin, AuditedModelMixin, ModelViewSet):
    write_perm = "recipe.edit"
    action_perms = {"costing_card": "view.prices", "costing": "view.prices"}
    export_specs = {"list": exports.RECIPES, "costing": exports.COSTING}
    filterset_fields = ["kind", "scope", "status", "category"]
    search_fields = ["name", "code", "aliases__name"]

    @action(detail=True)
    def cost(self, request, pk=None): …              # собівартість рецептури
```

**[backend/apps/recipes/services.py](../backend/apps/recipes/services.py)** — логіка не у view

```python
@transaction.atomic
def approve_version(version, user):
    Recipe.objects.select_for_update().get(pk=version.recipe_id)   # одне затвердження за раз
    if version.status != "PENDING":
        raise DomainError(_("Затвердити можна лише версію на погодженні."))
    version.recipe.versions.filter(status="APPROVED").update(status="SUPERSEDED")
    version.status, version.approved_by, version.approved_at = "APPROVED", user, timezone.now()
    version.save(...)
    log(user, version, "approve")
```

**Документація API.** drf-spectacular: Swagger `/api/docs/`, схема [api/openapi.yaml](api/openapi.yaml), колекція
Postman `docs/api/CakeERP.postman_collection.json`. Пагінація — `core/pagination.py` (50, до 500).

- **Навіщо services.py, якщо є ViewSet?** — View — лише HTTP; правила в сервісі можна викликати з адмінки, Celery
  й імпорту з 1С, і тестувати без HTTP.
- **Навіщо `select_for_update`?** — Два технологи одночасно затверджують — без блокування могло б стати дві чинні версії.
- **Як фронтенд дізнається про зміну API?** — Зі схеми OpenAPI генерую типи TypeScript (`make api-types`); розбіжність
  ламає збирання, а не роботу користувача.

---

## 10. Автентифікація: JWT, 2FA, OAuth Google, ліміти

**[backend/apps/core/auth.py](../backend/apps/core/auth.py)**

```python
class LoginSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)                        # логін і пароль → access + refresh
        if self.user.totp_enabled:
            if not attrs.get("otp"):
                raise ValidationError({"otp": [_l("Введіть код із застосунку-автентифікатора.")]})
            if not totp_check(self.user, attrs["otp"]):
                raise ValidationError({"otp": [_l("Код не підходить або вже використаний…")]})
        return data
```

**[backend/apps/core/totp.py](../backend/apps/core/totp.py)** — TOTP (RFC 6238) без бібліотек

```python
def code_at(secret: str, step: int) -> str:
    mac = hmac.new(base64.b32decode(secret), step.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = int.from_bytes(mac[offset:offset + 4], "big") & 0x7FFFFFFF
    return f"{value % 10**6:06d}"
```

**[backend/apps/core/google.py](../backend/apps/core/google.py)** — OpenID Connect

```python
claims = jwt.decode(credential, key, algorithms=["RS256"], audience=settings.GOOGLE_CLIENT_ID, …)
if claims.get("email_verified") is not True: raise DomainError(…, status=401)
users = list(User.objects.filter(email__iexact=email, is_active=True)[:2])   # лише наявний користувач
```

**[backend/apps/core/throttling.py](../backend/apps/core/throttling.py)** — `LoginThrottle`: 10 спроб входу/хв з адреси;
анонімно 30/хв, користувачу 600/хв; адреса клієнта — з урахуванням довірених проксі.

- **Де зберігаєте токени?** — Access (30 хв) — у пам'яті вкладки, refresh — у localStorage; refresh одноразовий
  (ротація + чорний список), «Вийти» відкликає його на сервері.
- **Що, як змінили пароль?** — `RefreshSerializer` порівнює відбиток пароля в токені: старі сесії більше не оновлюються.
- **Як працює 2FA?** — Спільний секрет у застосунку (QR `otpauth://`), код = HMAC-SHA1(секрет, номер 30-секундного
  кроку). Приймаю ±1 крок, той самий код удруге — ні.
- **Чому Google-вхід не створює користувачів?** — Внутрішня система: акаунт створює адміністратор; Google лише
  підтверджує пошту. Кому ввімкнено 2FA — Google-вхід заборонено, бо Google не перевіряє другий фактор.

**[backend/config/settings.py](../backend/config/settings.py)** — `SIMPLE_JWT`

```python
"CHECK_REVOKE_TOKEN": True,          # у токені відбиток пароля: новий пароль завершує всі інші сесії
"ROTATE_REFRESH_TOKENS": True,       # кожне оновлення видає новий refresh…
"BLACKLIST_AFTER_ROTATION": True,    # …а старий — у чорний список
```

- **Що, як refresh-токен украли?** — Він одноразовий: щойно справжній користувач оновить сесію, вкрадений не
  спрацює. «Вийти» шле `POST /api/auth/logout/` і відкликає токен на сервері, а не лише в браузері.

---

## 11. Celery, Redis, Celery Beat, листи

**[backend/config/settings.py](../backend/config/settings.py)**

```python
CELERY_BEAT_SCHEDULE = {
    "analytics-export": {"task": "apps.analytics.tasks.export_analytics", "schedule": 60},
    "email-notifications": {"task": "apps.core.tasks.email_notifications", "schedule": 60 * 10},
    "cost-rise": {"task": "apps.recipes.tasks.check_cost_rise_task", "schedule": 60 * 60},
    "pull-1c": {"task": "apps.integration_1c.tasks.pull_from_1c", "schedule": crontab(hour=4, minute=0)},
    "recipe-cost-snapshot": {"task": "apps.analytics.tasks.snapshot_recipe_costs", "schedule": crontab(hour=5)},
    "warm-drafts-review": {"task": "apps.recipes.tasks.warm_drafts_review", "schedule": crontab(hour=5, minute=30)},
    "flush-expired-tokens": {"task": "apps.core.tasks.flush_expired_tokens", "schedule": crontab(hour=3, minute=30)},
}
```

**Що робить.** Брокер — Redis; окремі контейнери `worker`, `beat`, `flower` (:5555). Вночі: обмін з 1С, знімок
собівартості, прогрів «Розбору чернеток»; щохвилини — перенесення подій у базу аналітики; листи — фоном.

- **Навіщо Celery, а не просто функція у view?** — Довгі роботи (обмін 16 000 цін, лист) не тримають HTTP-запит;
  розклад без cron на сервері.
- **Що, як воркер упав посеред задачі?** — Задачі ідемпотентні: outbox позначається відправленим лише після запису,
  повтор пакета з 1С за `package_id` не імпортується вдруге.

---

## 12. Кеш і сигнали

**[backend/apps/core/cache.py](../backend/apps/core/cache.py)**

```python
def cached(space, parts, ttl, compute):
    key = make_key(space, *parts)                 # f"{space}:v{версія}:{хеш параметрів}"
    hit = cache.get(key, _MISSING)
    if hit is not _MISSING:
        return hit
    value = compute(); cache.set(key, value, ttl); return value

def invalidate(space):
    cache.incr(f"ver:{space}")                    # нова версія — усі старі ключі простору недійсні
```

**[backend/apps/recipes/signals.py](../backend/apps/recipes/signals.py)**

```python
WATCHED = (Recipe, RecipeVersion, RecipeLine, RecipeAlias, Ingredient, IngredientAlias, Price)
for model in WATCHED:
    post_save.connect(data_changed, sender=model, …)
    post_delete.connect(data_changed, sender=model, …)
# data_changed → transaction.on_commit(invalidate_drafts) — один раз на транзакцію
```

- **Як скидаєте кеш, якщо ключів багато?** — Не шукаю ключі: збільшую версію простору, і старі ключі просто
  перестають читатися (самі зникнуть за TTL).
- **Чому `on_commit`?** — Якщо скинути кеш до коміту, інший запит встигне закешувати старі дані; і при відкаті
  скидати нічого не треба.
- **А `bulk_create`/`update` сигналів не шлють?** — Так, тому там сервіси скидають кеш явно.

---

## 13. Асинхронність і WebSockets

**[backend/apps/core/async_views.py](../backend/apps/core/async_views.py)** — async-в'ю з async ORM

```python
async def counters(request):
    jobs = {
        "unread": notifications.acount(),
        "no_price": raw.filter(prices__isnull=True).acount(),
        "no_nutrition": raw.filter(protein__isnull=True).acount(),
    }
    values = await asyncio.gather(*jobs.values())     # кілька запитів паралельно
```

**[backend/apps/core/consumers.py](../backend/apps/core/consumers.py)** — Django Channels

```python
class LiveConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        token = protocols[1] if len(protocols) == 2 and protocols[0] == "cakeerp" else ""
        found = await database_sync_to_async(user_from_token)(token)
        if found is None:
            await self.close(); return
        for group in await database_sync_to_async(live.groups_for)(user):
            await self.channel_layer.group_add(group, self.channel_name)
        await self.accept(subprotocol="cakeerp")
```

**[backend/apps/core/live.py](../backend/apps/core/live.py)** — `notification()` шле подію групі ролі після коміту;
`ExchangeProgress.step()` — хід обміну з 1С, не частіше ніж раз на 0,5 с. Клієнт —
[frontend/src/lib/live.ts](../frontend/src/lib/live.ts).

- **Як автентифікуєте WebSocket?** — Браузер не дає додати заголовок `Authorization`, а токен в адресі потрапив би
  в журнали проксі; тому JWT іде другим підпротоколом. Токен минув — сервер закриває з кодом 4401, клієнт
  під'єднується з новим.
- **Як подія з Celery доходить до браузера?** — Через шар каналів у Redis: воркер шле в групу, Redis доставляє в
  процес, де відкрите з'єднання.
- **Що буде, якщо Redis упаде?** — Подія загубиться, але запис у БД не зірветься: живі події — лише підказка,
  дані все одно читаються через API.
- **Як запускаєте?** — ASGI: gunicorn з воркерами uvicorn (`backend/entrypoint.sh`), HTTP і WebSocket на одному порту.

---

## 14. Дві бази даних

**[backend/apps/analytics/routers.py](../backend/apps/analytics/routers.py)**

```python
MODELS = {"priceevent", "recipecostsnapshot"}
class AnalyticsRouter:
    def db_for_read(self, model, **hints):  return "analytics" if is_analytics(model) else None
    def db_for_write(self, model, **hints): return "analytics" if is_analytics(model) else None
    def allow_migrate(self, db, app_label, model_name=None, **hints):
        return (db == "analytics") == is_analytics(app_label, model_name)
```

**[backend/apps/analytics/events.py](../backend/apps/analytics/events.py)**,
**[tasks.py](../backend/apps/analytics/tasks.py)** — transactional outbox

```python
def emit(stream, rows):                                   # у тій самій транзакції, що й зміна ціни
    Outbox.objects.bulk_create(Outbox(stream=stream, payload=row) for row in rows)

def flush_outbox():                                       # Celery, щохвилини
    events = Outbox.objects.select_for_update(skip_locked=True).filter(sent_at__isnull=True)[:BATCH]
    upsert_prices(...)                                    # запис у SQLite
    Outbox.objects.filter(pk__in=...).update(sent_at=timezone.now())
```

- **Навіщо друга база?** — Облік (PostgreSQL) і історія для звітів (SQLite) розділені: важкі звіти не навантажують
  робочу базу, а аналітику можна перебудувати з нуля (`rebuild_analytics --if-empty`).
- **Чому не писати в SQLite одразу?** — Дві бази не мають спільної транзакції: якщо PostgreSQL відкотиться, а SQLite
  ні — дані розійдуться. Outbox пишеться в одній транзакції зі зміною, тож подія не губиться й не з'являється зайва.
- **Що таке SKIP LOCKED?** — Два воркери не беруть ті самі рядки: заблоковані іншим просто пропускаються.
- **Чому SQLite, а не ClickHouse?** — Спершу був ClickHouse; для обсягів одного підприємства він зайвий і не влазить
  у дешевий сервер. SQLite у режимі WAL — файл поруч, без окремого сервісу.

---

## 15. Docker, Gunicorn, ASGI, Nginx/Caddy

**[docker-compose.prod.yml](../docker-compose.prod.yml)** — сервіси: `postgres`, `redis`, `backend`, `worker`, `beat`,
`flower`, `labels`, `web`, `backup`; томи `pgdata`, `analytics`, `static`, `labels`.

**[backend/entrypoint.sh](../backend/entrypoint.sh)**

```sh
exec gunicorn config.asgi:application \
  --worker-class uvicorn_worker.UvicornWorker \
  --workers "${GUNICORN_WORKERS:-3}" \
  --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}"
```

**Що робить.** Перед стартом — міграції обох баз, потім gunicorn з воркерами uvicorn. `web` — Nginx із зібраним React
і проксі `/api/`, `/ws/` (з `Upgrade`) і `/labels-api/`. На сервері попереду — Caddy з HTTPS.

- **Навіщо gunicorn, якщо є uvicorn?** — Gunicorn керує процесами (перезапуск, кілька воркерів), uvicorn обробляє
  ASGI всередині кожного.

**[frontend/nginx.conf](../frontend/nginx.conf)** — Content-Security-Policy

```nginx
add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'
  https://accounts.google.com/gsi/client; … frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'";
```

- **Від чого захищає CSP?** — Браузер виконує скрипти лише з нашого сайту й кнопки Google: вставлений через дані
  `<script>` не запуститься, а сайт не можна вкласти в чужий `iframe`. `wasm-unsafe-eval` потрібен pdf.js для
  великих PDF-макетів.

---

## 16. CI/CD і розгортання

**[.github/workflows/ci.yml](../.github/workflows/ci.yml)** — задачі `backend` (Poetry lock, ruff, mypy, міграції,
`check --deploy`, pytest з покриттям ≥ 80 %), `frontend` (ESLint, Vitest, build, збіг типів API), `labels`
(Alembic на PostgreSQL, тести), `e2e` (Playwright), `docker` (збирання й перевірка всього стеку через Nginx).

**[.github/workflows/deploy-hetzner.yml](../.github/workflows/deploy-hetzner.yml)** +
**[deploy/hetzner/update.sh](../deploy/hetzner/update.sh)**

```sh
compose="docker compose -f docker-compose.prod.yml -f deploy/hetzner/docker-compose.hetzner.yml"
COMPOSE_PARALLEL_LIMIT=1 $compose build
$compose up -d --wait                         # чекає, доки контейнери здорові
docker image prune -f
```

**Що робить.** Push у `main` → архів коду на сервер Hetzner по SSH (ключ дозволяє лише розпакувати й запустити
`update.sh`) → збирання й перезапуск. Сервер готує [cloud-init.yaml](../deploy/hetzner/cloud-init.yaml): користувач
deploy, firewall, fail2ban, swap. Копії бази — Hetzner Backups + нічний `pg_dump`. Докладно — `deploy/hetzner/`.

- **Чому свій сервер, а не Render?** — Безкоштовний Render засинав і мав 0,1 CPU (перевірка етикетки 300 с, на сервері
  35 с); база там видалялася б через місяць.
- **Що, як деплой зламає сайт?** — `up -d --wait` чекає healthcheck; Caddy під час перезапуску повторює запит до 60 с.

---

## 17. FastAPI, Pydantic, SQLAlchemy 2, Alembic

Окремий сервіс перевірки етикеток **[services/labels](../services/labels/)** зі своєю схемою бази `labels`.

**[labels_service/routers.py](../services/labels/labels_service/routers.py)**

```python
@router.post("/audits", response_model=JobDetail, status_code=202, summary="Звірка макета з еталоном")
async def create_audit(
    db: Db, user: Auditor,                                     # Depends: сесія БД і перевірка права
    layout: Annotated[UploadFile, File(description="Макет: JPG, PNG, TIFF, BMP, WebP або PDF")],
    reference: Annotated[UploadFile | None, File(...)] = None,
    recipe_id: Annotated[int | None, Form(...)] = None,
) -> JobDetail:
    job = await services.create_audit(db, user, layout, reference, recipe_id, options, text_layer)
    return _detail(db, job)
```

**[labels_service/models.py](../services/labels/labels_service/models.py)** — SQLAlchemy 2

```python
class Job(Base):
    __tablename__ = "job"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.QUEUED, index=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
```

**[labels_service/auth.py](../services/labels/labels_service/auth.py)** — `Viewer = Annotated[User, require(PERM_VIEW)]`,
`Auditor = Annotated[User, require(PERM_AUDIT)]`: перевіряє підпис JWT від Django, роль бере з `/api/me/`.

- **Чому окремий сервіс на FastAPI?** — OCR важкий і довгий (до хвилини): окремий процес не блокує Django, має свою
  базу й масштабується окремо; FastAPI зручний для завантаження файлів і async.
- **Як він знає користувача?** — Той самий JWT, що видав Django (спільний ключ); права — з `/api/me/`, тож
  деактивований користувач і зміна ролі діють і тут.
- **Чому 202?** — Перевірка йде у фоні: відповідь одразу з номером задачі, фронтенд опитує її стан.

**[labels_service/deepl.py](../services/labels/labels_service/deepl.py)** — переклад: DeepL основний, офлайн запасний

```python
class FallbackMachine:
    """DeepL — основний перекладач; якщо DeepL відмовив (ліміт, ключ, мережа), решта — офлайн-моделями."""
    def translate_scored(self, texts):
        if not self.reason:
            try:
                return self.primary.translate_scored(texts)
            except DeepLError as exc:
                self.reason = str(exc)
                self.active = self.backup()        # Argos/OPUS-MT, моделі в томі сервера
        return self.active.translate_scored(texts)
```

Глосарій термінів перекладається першим, у DeepL ідуть лише решта фраз; кеш `translation_cache` береже місячний
ліміт (500 тис. символів). «Макет у макет» (`POST /layouts`) порівнює стару й нову версію макета: «Текст %» і
«Зображення %», список місць «було / стало», де перевіряльник ставить «Помилка» чи «Не помилка».

- **Що, як DeepL недоступний?** — Задача не падає: після першої помилки DeepL решту перекладає офлайн-модель, а у
  файлі перекладу написано, чим перекладено й чому не DeepL.

---

## 18. Моніторинг, профілювання, навантаження

- **Журнали JSON + `request_id`**, **Sentry** (`SENTRY_DSN`), **Prometheus** `/api/metrics/` за `METRICS_TOKEN`,
  правила алертів `deploy/monitoring/alerts.yml`, UptimeRobot на головну й `/api/health/` — [MONITORING.md](MONITORING.md).
- **Профілювання**: django-debug-toolbar і django-silk лише з `DEV_TOOLS=1` (`core/devtools.py`).
- **Навантаження**: Locust `loadtest/` + `manage.py seed_load` (1000 виробів) — [LOAD-TESTING.md](LOAD-TESTING.md).

- **Що знайшло навантажувальне тестування?** — N+1 у реєстрі калькуляцій (1284 → 11 запитів) і повільний пошук
  за синонімами (корельований `EXISTS`): свій `SearchFilter` з `pk IN (підзапит)` дав p95 9,2 → 0,17 с.

---

## 19. Інтернаціоналізація

**[frontend/src/lib/i18n.ts](../frontend/src/lib/i18n.ts)**

```ts
export const t = (key: string, opts?: Record<string, unknown>): string => i18n.t(key, { ...opts }) as string;
// t('Рецептури') → «Рецептури» або «Recipes» з src/locales/en.json
```

Бекенд: `_()` / `_l()` + `backend/locale/en/LC_MESSAGES/django.po`, `manage.py translations extract|compile|check`.
Мову шле фронтенд заголовком `Accept-Language`.

- **Чому ключ — сам український текст?** — Код читається без словника, а відсутній переклад просто показує українську.

---

## 20. Фронтенд (React + TypeScript)

- **[App.tsx](../frontend/src/App.tsx)** — маршрути, сторінки `lazy(() => import(...))` (вантажаться за потреби).
- **[modules.ts](../frontend/src/modules.ts)** — ліве меню: `{ path: '/costing', title: 'Калькуляції', perm: 'view.prices' }`;
  розділ видно, лише якщо роль має право; те саме — у пошуку Ctrl+K.
- **[api/client.ts](../frontend/src/api/client.ts)** — `api()` додає `Bearer`, при 401 один спільний `refresh()` на всі
  запити сторінки й повтор; дані — TanStack Query ([hooks.ts](../frontend/src/api/hooks.ts)).
- **[api/types.ts](../frontend/src/api/types.ts)** — `type Recipe = Schema<'Recipe'>` з OpenAPI-схеми бекенду.
- **[auth/RequirePerm.tsx](../frontend/src/auth/RequirePerm.tsx)** — `<RequirePerm>` для сторінки, `<Can perm="view.prices">` для кнопок.
- **[components/IngredientPicker.tsx](../frontend/src/components/IngredientPicker.tsx)** — спільне вікно «Додати складники».

---

## 21. Предметна логіка (питатимуть «а що воно рахує?»)

**Собівартість — [recipes/calc.py](../backend/apps/recipes/calc.py)**

```python
def calc_recipe(id, r: Resolver, memo=None, stack=()) -> RecipeCalc:
    """Рекурсивно розраховує рецептуру; цикли повідомляються як issues, а не винятки."""
    if id in stack:
        return _empty(id, "cycle:" + ">".join(map(str, (*stack, id))), rec.name)
    for ln in rec.lines:
        if ln.type == "SEMI":                           # напівфабрикат рахується тією ж функцією
            sub = calc_recipe(ln.semi_id, r, memo, (*stack, id))
            lc.cost = ln.qty * sub.cost_per_g
```

Немає ціни — не нуль, а «неповна собівартість» з причиною. `cost_factors` — яка сировина скільки додала до зміни
ціни; `ean_valid` — контрольна цифра штрихкоду GS1. Формули — [calc-rules.md](calc-rules.md).

**Обмін з 1С — [integration_1c/services.py](../backend/apps/integration_1c/services.py)**

```python
def check_push_token(header):
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip().encode(), expected.encode()):
        raise DomainError(_("Невірний токен обміну з 1С."), status=401)

def run_import(data, user, *, dry_run=False, …):
    with transaction.atomic():
        _items(...); _prices(...); _receipts(...); _norms(...)   # ТМЦ, ціни, надходження, нормативи → чернетки
        relink_semis(res)
        if dry_run:
            raise _DryRun                                        # перевірка: усе відкотиться
```

1С сама шле пакет на `/api/integration/push/`; повтор того самого `package_id` не імпортується вдруге. Код 1С —
[1c/CakeTechExchange.bsl](1c/CakeTechExchange.bsl).

Крім ТМЦ, цін і нормативів, обмін приносить **ціни продажу** виробів (`_sale_prices`), **факт витрат** і норму за
місяць (`_facts` → `ProductionFact`), **брак і списання** (`_defects`), **залишки** на складах (`_stock`) і замінники.
Важке — лише вночі, удень 1С шле тільки зміни.

**Маржа — [recipes/calc.py](../backend/apps/recipes/calc.py)**

```python
def margin(full_cost, price):
    """Маржа й % маржі: `ціна − повна`, `маржа / ціна × 100`; ціна 0 чи невідома собівартість → невідомо."""
    if full_cost is None or price is None or price <= 0:
        return None, None
    m = price - full_cost
    return m, m * HUNDRED / price

def margin_risk(p, raise_pct, *, include_pack=False, monthly_qty=None) -> MarginRisk:
    base = p.material + (p.overhead or ZERO) + …       # накладні — % від сировини, ростуть разом з нею
    extra = base * raise_pct / HUNDRED                   # «сировина подорожчає на 10 %»
    level = "LOSS" if m < 0 else ("RISK" if m - extra < 0 else "OK")
```

- **Звідки ціна продажу?** — З регістру цін 1С (усі типи: опт, роздріб, мережа), без ПДВ; основний тип задає
  `ONEC_SALE_PRICE_TYPES`. Немає ціни — маржа «невідома», а не нуль.

**PDF і Excel — [core/export.py](../backend/apps/core/export.py)**

```python
class ExportMixin:
    """Для ViewSet: `export_specs = {"list": Spec(...)}` — ці дії приймають `?format=pdf|xlsx`."""
    def get_renderers(self):
        spec = self.export_specs.get(self.action)
        return super().get_renderers() if spec is None else [r() for r in renderers(spec)]
```

Будь-який список стає PDF/Excel через DRF-рендерери — та сама вибірка, фільтри й права (20 списків і звітів).
Документи (техкарта, калькуляція, картка на підпис, робоча рецептура, ТІ, акт) — [recipes/pdf.py](../backend/apps/recipes/pdf.py)
(ReportLab) і `?file=xlsx` — той самий документ в Excel ([doc_export.py](../backend/apps/recipes/doc_export.py)).

---

## Каверзні питання

| Питання | Коротка відповідь |
|---|---|
| Чому дві бази, а не одна? | Вимога курсу + реальна причина: звіти окремо від обліку, аналітику можна перебудувати. Узгодженість — через outbox. |
| Як уникаєте N+1? | `select_related`/`prefetch_related`, `DbResolver.preload`, `Subquery` в адмінці; перевірено Locust і тестами на кількість запитів. |
| Що, як два користувачі змінюють одне? | `transaction.atomic` + `select_for_update` у сервісах. |
| Чому JWT, а не сесії? | SPA і другий сервіс (етикетки) на тому ж токені; сесії Django — лише для сторінок цеху й адмінки. |
| Як захищаєтесь від XSS із токеном у localStorage? | Access лише в пам'яті; суворий CSP у `frontend/nginx.conf`, React екранує вивід; refresh одноразовий і відкликається. |
| Як захищено вхід? | Ліміт 10/хв з адреси, 2FA TOTP, адреса клієнта з довірених проксі (не підробити `X-Forwarded-For`). |
| CSRF? | JWT іде заголовком, а не cookie, тож чужий сайт його не підставить; Django-форми й сесійний вхід DRF перевіряють `csrf_token`. |
| Що, як Celery/Redis лежить? | Сайт працює; фонові задачі й живі події почекають; аналітика дотягне outbox пізніше. |
| Async у Django справді async? | `counters` — так (async ORM, `gather`); WebSocket-консюмер — async; звичайні DRF-в'ю — sync, і це нормально. |
| Як перевіряєте якість? | ruff, mypy strict, pytest ≈ 95 %, Vitest, Playwright, Locust, `check --deploy`, pip-audit/npm audit. |
| Секрети? | Лише в `.env` на сервері й секретах GitHub; у репо — `.env.example`. |

---

## Де що шукати швидко

| Питання | Файл |
|---|---|
| Хто що може | `backend/apps/core/rbac.py`, `permissions.py` |
| Як рахується собівартість | `backend/apps/recipes/calc.py`, `docs/calc-rules.md` |
| Затвердження рецептури | `backend/apps/recipes/services.py` |
| Обмін з 1С | `backend/apps/integration_1c/services.py`, `docs/1c/CakeTechExchange.bsl` |
| Друга база | `backend/apps/analytics/routers.py`, `events.py`, `tasks.py` |
| Розклад нічних задач | `backend/config/settings.py` → `CELERY_BEAT_SCHEDULE` |
| PDF / Excel | `backend/apps/core/export.py`, `backend/apps/recipes/pdf.py` |
| Вхід, 2FA, Google | `backend/apps/core/auth.py`, `totp.py`, `google.py`, `throttling.py` |
| Живі події | `backend/apps/core/consumers.py`, `live.py`, `frontend/src/lib/live.ts` |
| Сторінки цеху (CBV) | `backend/apps/recipes/workshop.py`, `templates/workshop/` |
| Етикетки (FastAPI) | `services/labels/labels_service/` |
| Меню й маршрути | `frontend/src/modules.ts`, `frontend/src/App.tsx` |
| Переклади | `frontend/src/locales/en.json`, `backend/locale/en/LC_MESSAGES/django.po` |
| Деплой | `.github/workflows/deploy-hetzner.yml`, `deploy/hetzner/` |
| Маржа й ціни продажу | `backend/apps/recipes/calc.py` → `margin`, `margin_risk`, `price_for_margin` |
| Факт витрат, брак, залишки з 1С | `backend/apps/integration_1c/services.py` → `_facts`, `_defects`, `_stock` |
| Безпека сайту (CSP) | `frontend/nginx.conf` |
| Мова адмінки | `backend/apps/core/middleware.py` → `UserLanguageMiddleware` |
| Переклад етикеток | `services/labels/labels_service/deepl.py` |

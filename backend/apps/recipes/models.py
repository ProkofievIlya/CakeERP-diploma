"""Рецептури, їхні версії, рядки складу та лабораторні пробні випікання."""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l

from apps.catalog.models import MASS, PCT, PRICE, Category, Ingredient
from apps.core.models import BaseModel

KINDS = {"PRODUCT": _l("Виріб"), "SEMI": _l("Напівфабрикат")}
SCOPES = {"PRODUCTION": _l("Виробництво"), "LAB": _l("Лабораторія")}
PROD_STATUS = {
    "ACTIVE": _l("Активний"),
    "SEASONAL": _l("Сезонний"),
    "DISCONTINUED": _l("Знятий з виробництва"),
    "ARCHIVED": _l("Архів"),
}
LAB_STATUS = {
    "IDEA": _l("Ідея"),
    "DEVELOPMENT": _l("Розробка"),
    "TESTING": _l("Тестування"),
    "READY_FOR_APPROVAL": _l("Готово до затвердження"),
    "APPROVED": _l("Затверджено"),
    "REJECTED": _l("Відхилено"),
}
VERSION_STATUS = {
    "DRAFT": _l("Чернетка"),
    "PENDING": _l("На погодженні"),
    "APPROVED": _l("Чинна"),
    "SUPERSEDED": _l("Замінена"),
}
LINE_TYPES = {"RAW": _l("Сировина"), "SEMI": _l("Напівфабрикат"), "PACK": _l("Упаковка")}
LINE_UNITS = {"g": _l("г"), "pcs": _l("шт")}
LINE_UNIT_CHOICES = list(LINE_UNITS.items())
OUTPUT_UNITS = {"kg": _l("кг"), "pcs": _l("шт")}


class Recipe(BaseModel):
    """Одна модель для виробів, НФ і лабораторних експериментів: kind + scope + статус (правило CakeLab)."""

    kind = models.CharField(_l("вид"), max_length=8, choices=list(KINDS.items()))
    scope = models.CharField(_l("контур"), max_length=12, choices=list(SCOPES.items()), default="PRODUCTION")
    status = models.CharField(
        _l("статус"), max_length=24, choices=list({**PROD_STATUS, **LAB_STATUS}.items()), default="ACTIVE"
    )
    name = models.CharField(_l("найменування"), max_length=255, db_index=True)
    code = models.CharField(_l("код"), max_length=64, blank=True)
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL, verbose_name=_l("категорія")
    )
    piece_mass_g = models.DecimalField(_l("маса 1 шт, г"), null=True, blank=True, **MASS)
    pcs_per_batch = models.DecimalField(_l("шт у партії"), null=True, blank=True, **MASS)
    overhead_pct = models.DecimalField(_l("накладні, %"), null=True, blank=True, **PCT)
    markup_pct = models.DecimalField(_l("націнка, %"), null=True, blank=True, **PCT)
    actual_price = models.DecimalField(_l("ціна продажу"), null=True, blank=True, **PRICE)
    # where the sale price came from: a price type of 1C (calc §28) or empty — entered by hand
    actual_price_type = models.CharField(_l("тип ціни продажу в 1С"), max_length=100, blank=True)
    actual_price_date = models.DateField(_l("дата ціни продажу"), null=True, blank=True)
    actual_price_unit = models.CharField(
        _l("одиниця ціни продажу"), max_length=4, choices=list(OUTPUT_UNITS.items()), blank=True
    )
    may_contain = models.JSONField(_l("може містити"), default=list, blank=True)
    storage = models.CharField(_l("умови зберігання"), max_length=255, blank=True)
    shelf_life_hours = models.PositiveIntegerField(_l("термін придатності, год"), null=True, blank=True)
    manual_cost_per_kg = models.DecimalField(_l("собівартість вручну, за кг"), null=True, blank=True, **PRICE)
    variant_group = models.IntegerField(_l("група варіантів"), null=True, blank=True)
    variant_label = models.CharField(_l("назва варіанта"), max_length=64, blank=True)
    source_recipe = models.ForeignKey(
        "self",
        verbose_name=_l("вихідна рецептура"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="derived",
    )
    origin = models.CharField(_l("походження"), max_length=255, blank=True)
    external_id = models.CharField(_l("GUID в 1С"), max_length=64, blank=True, db_index=True)
    ean = models.CharField(_l("штрихкод (EAN)"), max_length=32, blank=True, db_index=True)
    # from the 1C catalogue of items: brand («Марка», private labels of retail chains) and additional properties
    brand = models.CharField(_l("марка в 1С"), max_length=255, blank=True)
    group_1c = models.CharField(_l("група в 1С"), max_length=255, blank=True)
    normative_doc = models.CharField(_l("нормативний документ"), max_length=255, blank=True)
    onec_props = models.JSONField(_l("додаткові властивості з 1С"), default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_l("автор"), null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["scope", "kind", "status"])]
        verbose_name = _l("рецептура")
        verbose_name_plural = _l("рецептури")

    def __str__(self) -> str:
        return self.name

    def current_version(self, include_drafts: bool = False) -> "RecipeVersion | None":
        """Затверджена версія для виробництва; у Лабораторії — остання (зокрема чернетки).

        Працює на `versions.all()`, тож `prefetch_related("versions")` прибирає запит на кожен рядок.
        """
        versions = sorted(self.versions.all(), key=lambda v: v.no, reverse=True)
        if not versions:
            return None
        if include_drafts or self.scope == "LAB":
            return versions[0]
        return next((v for v in versions if v.status == "APPROVED"), versions[0])


class RecipeAlias(models.Model):
    """Інші назви рецептури: стара назва з 1С (до перейменування менеджерами) і заголовок блоку з файлу технолога.

    Показується завжди назва з 1С; синоніми потрібні, щоб імпорт xlsx і пошук знаходили рецептуру за старою
    назвою. `alias_key` — нормалізована назва (apps/integration_1c/matching.normalize).
    """

    SOURCES = {"XLSX": _l("Файл технолога"), "1C": _l("1С"), "MANUAL": _l("Вручну")}

    recipe = models.ForeignKey(Recipe, related_name="aliases", on_delete=models.CASCADE)
    alias_key = models.CharField(max_length=255, unique=True)
    name = models.CharField(_l("назва у джерелі"), max_length=255, blank=True)
    source = models.CharField(max_length=8, choices=list(SOURCES.items()), default="MANUAL")
    confirmed = models.BooleanField(default=False)

    def __str__(self) -> str:
        return self.alias_key


class RecipeVersion(models.Model):
    """Тут живе склад. Затверджена версія незмінна: будь-яка зміна = нова версія."""

    recipe = models.ForeignKey(Recipe, verbose_name=_l("рецептура"), related_name="versions", on_delete=models.CASCADE)
    no = models.PositiveIntegerField(_l("номер"))
    status = models.CharField(_l("статус"), max_length=12, choices=list(VERSION_STATUS.items()), default="DRAFT")
    yield_g = models.DecimalField(_l("вихід партії, г"), default=Decimal("1000"), **MASS)
    process = models.TextField(_l("технологічний процес"), blank=True)
    comment = models.TextField(_l("коментар"), blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_l("автор"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(_l("створено"), auto_now_add=True)
    submitted_at = models.DateTimeField(_l("подано на затвердження"), null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_l("затвердив"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    approved_at = models.DateTimeField(_l("затверджено"), null=True, blank=True)

    class Meta:
        ordering = ["recipe", "-no"]
        verbose_name = _l("версія рецептури")
        verbose_name_plural = _l("версії рецептур")
        constraints = [models.UniqueConstraint(fields=["recipe", "no"], name="uniq_recipe_version_no")]

    def __str__(self) -> str:
        return f"{self.recipe.name} v{self.no}"

    @property
    def editable(self) -> bool:
        return self.status == "DRAFT"


class RecipeLine(models.Model):
    version = models.ForeignKey(
        RecipeVersion, verbose_name=_l("версія"), related_name="lines", on_delete=models.CASCADE
    )
    pos = models.PositiveIntegerField(_l("№"), default=0)
    type = models.CharField(_l("тип"), max_length=4, choices=list(LINE_TYPES.items()))
    ingredient = models.ForeignKey(
        Ingredient,
        verbose_name=_l("сировина"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="recipe_lines",
    )
    semi = models.ForeignKey(
        Recipe,
        verbose_name=_l("напівфабрикат"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="used_in_lines",
    )
    qty = models.DecimalField(_l("кількість"), **MASS)
    unit = models.CharField(_l("одиниця"), max_length=4, choices=list(LINE_UNITS.items()), default="g")
    waste_pct = models.DecimalField(_l("відходи, %"), null=True, blank=True, **PCT)

    class Meta:
        verbose_name = _l("рядок складу")
        verbose_name_plural = _l("склад рецептури")
        ordering = ["version", "pos", "id"]

    def __str__(self) -> str:
        return f"{self.version} #{self.pos}"


class TrialBake(models.Model):
    """Лабораторне пробне випікання з дегустаційними оцінками."""

    recipe = models.ForeignKey(Recipe, related_name="trial_bakes", on_delete=models.CASCADE)
    date = models.DateField()
    batch_g = models.DecimalField(null=True, blank=True, **MASS)
    expected_yield_g = models.DecimalField(null=True, blank=True, **MASS)
    actual_yield_g = models.DecimalField(null=True, blank=True, **MASS)
    taste = models.PositiveSmallIntegerField(null=True, blank=True)
    look = models.PositiveSmallIntegerField(null=True, blank=True)
    texture = models.PositiveSmallIntegerField(null=True, blank=True)
    aroma = models.PositiveSmallIntegerField(null=True, blank=True)
    comments = models.TextField(blank=True)
    decision = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]
        verbose_name = _l("пробне випікання")
        verbose_name_plural = _l("пробні випікання")

    def __str__(self) -> str:
        return _("{recipe}: проба {date:%d.%m.%Y}").format(recipe=self.recipe.name, date=self.date)


INSTRUCTION_SECTIONS = {
    "scope": _l("Сфера застосування"),
    "raw": _l("Вимоги до сировини"),
    "process": _l("Технологічний процес"),
    "quality": _l("Показники якості"),
    "packaging": _l("Пакування й маркування"),
    "storage": _l("Зберігання й транспортування"),
    "control": _l("Контроль виробництва"),
    "safety": _l("Вимоги безпеки"),
}


class TechInstruction(BaseModel):
    """Технологічна інструкція виробу: розділи тексту; порожні розділи заповнюються з рецептури під час друку."""

    recipe = models.OneToOneField(Recipe, related_name="instruction", on_delete=models.CASCADE)
    number = models.CharField(_l("номер ТІ"), max_length=64, blank=True)
    sections = models.JSONField(_l("розділи"), default=dict, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        verbose_name = _l("технологічна інструкція")
        verbose_name_plural = _l("технологічні інструкції")

    def __str__(self) -> str:
        return self.number or self.recipe.name


class CostBaseline(models.Model):
    """База для сповіщень про ріст собівартості: собівартість 1 кг виробу, від якої рахується ріст (calc.cost_watch)."""

    recipe = models.OneToOneField(Recipe, primary_key=True, on_delete=models.CASCADE, related_name="cost_baseline")
    cost_per_kg = models.DecimalField(_l("собівартість 1 кг, база"), **PRICE)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.recipe_id}: {self.cost_per_kg}"


class TechCard(BaseModel):
    """Дані технологічної карти, яких немає в рецептурі (зразок технолога «тех карта»): № рецептури, органолептика,
    норми фізико-хімічних показників з допусками, мікробіологія, токсичні елементи й мікотоксини.

    Порожнє значення — програма бере типове або розраховане (apps/recipes/techcard.py).
    """

    recipe = models.OneToOneField(Recipe, related_name="tech_card", on_delete=models.CASCADE)
    number = models.CharField(_l("№ рецептури"), max_length=64, blank=True)
    organoleptic = models.JSONField(_l("органолептика"), default=dict, blank=True)
    physchem = models.JSONField(_l("фізико-хімічні показники"), default=dict, blank=True)
    micro = models.JSONField(_l("мікробіологічні показники"), default=dict, blank=True)
    toxic = models.JSONField(_l("токсичні елементи"), default=list, blank=True)
    mycotoxins = models.TextField(_l("мікотоксини й пестициди"), blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        verbose_name = _l("дані технологічної карти")
        verbose_name_plural = _l("дані технологічних карт")

    def __str__(self) -> str:
        return self.number or self.recipe.name


class MonthlyOutput(models.Model):
    """Випуск виробу за місяць з 1С (регістр накопичення «Производство»): скільки зробили, у базовій одиниці ТМЦ.

    Потрібен технологу, щоб знати, які рецептури затверджувати першими і скільки грошей на місяць коштує зміна
    собівартості. Обмін перезаписує місяць цілком (1С надсилає обороти, а не рух).
    """

    recipe = models.ForeignKey(Recipe, related_name="monthly_output", on_delete=models.CASCADE)
    month = models.DateField(_l("місяць"))  # the first day of the month
    qty = models.DecimalField(_l("випуск"), **MASS)
    unit = models.CharField(_l("одиниця"), max_length=4, choices=list(OUTPUT_UNITS.items()))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["recipe", "-month"]
        verbose_name = _l("випуск за місяць")
        verbose_name_plural = _l("випуск за місяцями")
        constraints = [models.UniqueConstraint(fields=["recipe", "month"], name="uniq_output_recipe_month")]

    def __str__(self) -> str:
        return f"{self.recipe_id} {self.month:%Y-%m}: {self.qty}"

    @property
    def kg(self) -> Decimal | None:
        """Випуск у кілограмах: штуки — через масу 1 шт; невідома маса — None."""
        if self.unit == "kg":
            return self.qty
        mass = self.recipe.piece_mass_g
        return self.qty * mass / 1000 if mass else None


class SalePrice(models.Model):
    """Ціна продажу виробу з 1С (регістр «Цены номенклатуры», типи цін готової продукції): історія за датами.

    Цін кілька — за типами (опт, роздріб, мережі; ще «Ціна реалізації» з картки ТМЦ); основна йде без ПДВ у
    `Recipe.actual_price` і в маржу калькуляції (docs/calc-rules.md §28). Ціна — як у 1С, в одиниці `unit`.
    """

    recipe = models.ForeignKey(Recipe, related_name="sale_prices", on_delete=models.CASCADE)
    price_type = models.CharField(_l("тип ціни"), max_length=100)
    date = models.DateField(_l("дата"))
    price = models.DecimalField(_l("ціна"), **PRICE)
    unit = models.CharField(_l("одиниця"), max_length=4, choices=list(OUTPUT_UNITS.items()), blank=True)
    vat_included = models.BooleanField(_l("ціна з ПДВ"), default=False)  # «ЦенаВключаетНДС» of the price type in 1C
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["recipe", "price_type", "-date"]
        verbose_name = _l("ціна продажу")
        verbose_name_plural = _l("ціни продажу")
        constraints = [
            models.UniqueConstraint(fields=["recipe", "price_type", "date"], name="uniq_sale_price_recipe_type_date")
        ]

    def __str__(self) -> str:
        return f"{self.recipe_id} {self.price_type} {self.date}: {self.price}"


class ProductionFact(models.Model):
    """Норма й факт витрат складника на виріб за місяць з 1С (документ «Приемный ГПиП», таблиця «Товар»).

    Кількості — у базовій одиниці ТМЦ складника (`unit`). `ingredient` / `semi` — зв'язок, якщо складник
    є в програмі; назва з 1С зберігається завжди. Нічний обмін перезаписує місяць виробу цілком.
    """

    recipe = models.ForeignKey(Recipe, related_name="production_facts", on_delete=models.CASCADE)
    month = models.DateField(_l("місяць"))
    item_guid = models.CharField(_l("GUID складника в 1С"), max_length=64)
    item_name = models.CharField(_l("складник"), max_length=255)
    ingredient = models.ForeignKey(Ingredient, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    semi = models.ForeignKey(Recipe, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    unit = models.CharField(_l("одиниця"), max_length=16, blank=True)
    qty = models.DecimalField(_l("факт"), **MASS)
    norm_qty = models.DecimalField(_l("норма"), null=True, blank=True, **MASS)
    waste_qty = models.DecimalField(_l("відходи"), null=True, blank=True, **MASS)
    defect_qty = models.DecimalField(_l("брак"), null=True, blank=True, **MASS)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["recipe", "-month", "item_name"]
        verbose_name = _l("факт витрат за місяць")
        verbose_name_plural = _l("факт витрат за місяцями")
        constraints = [
            models.UniqueConstraint(fields=["recipe", "month", "item_guid"], name="uniq_fact_recipe_month_item")
        ]

    def __str__(self) -> str:
        return f"{self.recipe_id} {self.month:%Y-%m} {self.item_name}"


DEFECT_SOURCES = {"PRODUCTION": _l("Брак у виробництві"), "WRITEOFF": _l("Списання")}


class ProductDefect(models.Model):
    """Брак виробу за місяць з причиною: брак у виробництві («Приемный ГПиП», «КвоБрак», «ПричинаБрака») і
    списання готової продукції («СписаниеТМЦ», «ВидЗатрат»). Кількість — у базовій одиниці виробу."""

    recipe = models.ForeignKey(Recipe, related_name="defects", on_delete=models.CASCADE)
    month = models.DateField(_l("місяць"))
    source = models.CharField(_l("джерело"), max_length=12, choices=list(DEFECT_SOURCES.items()))
    reason = models.CharField(_l("причина"), max_length=255, blank=True)
    qty = models.DecimalField(_l("кількість"), **MASS)
    output_qty = models.DecimalField(_l("випуск у документах"), null=True, blank=True, **MASS)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["recipe", "-month", "source", "reason"]
        verbose_name = _l("брак за місяць")
        verbose_name_plural = _l("брак за місяцями")
        constraints = [
            models.UniqueConstraint(
                fields=["recipe", "month", "source", "reason"], name="uniq_defect_recipe_month_source_reason"
            )
        ]

    def __str__(self) -> str:
        return f"{self.recipe_id} {self.month:%Y-%m} {self.reason}: {self.qty}"


class OnecCost(models.Model):
    """Фактична собівартість виробу за місяць, як її рахує 1С (документ «ФактПроизводственнойСебестоимости»):
    на одиницю виробу — усього, сировина, зарплата, енергія, змінні й постійні витрати. Для звірки з плановою
    собівартістю програми."""

    recipe = models.ForeignKey(Recipe, related_name="onec_costs", on_delete=models.CASCADE)
    month = models.DateField(_l("місяць"))
    unit = models.CharField(_l("одиниця"), max_length=16, blank=True)
    qty = models.DecimalField(_l("випуск"), null=True, blank=True, **MASS)
    unit_cost = models.DecimalField(_l("собівартість одиниці"), null=True, blank=True, **PRICE)
    materials = models.DecimalField(_l("сировина й матеріали на одиницю"), null=True, blank=True, **PRICE)
    labour = models.DecimalField(_l("зарплата на одиницю"), null=True, blank=True, **PRICE)
    energy = models.DecimalField(_l("енергія на одиницю"), null=True, blank=True, **PRICE)
    variable = models.DecimalField(_l("змінні витрати на одиницю"), null=True, blank=True, **PRICE)
    fixed = models.DecimalField(_l("постійні витрати на одиницю"), null=True, blank=True, **PRICE)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["recipe", "-month"]
        verbose_name = _l("собівартість 1С за місяць")
        verbose_name_plural = _l("собівартість 1С за місяцями")
        constraints = [models.UniqueConstraint(fields=["recipe", "month"], name="uniq_onec_cost_recipe_month")]

    def __str__(self) -> str:
        return f"{self.recipe_id} {self.month:%Y-%m}: {self.unit_cost}"

"""Довідник сировини й пакування, категорії, синоніми назв та історія закупівельних цін."""

from decimal import Decimal
from typing import Any, TypedDict

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _l

from apps.core.models import BaseModel

from .domain import ITEM_KINDS, UNITS


class DecimalArgs(TypedDict):
    max_digits: int
    decimal_places: int


# DB precision (docs/calc-rules.md §1): prices (14,4), masses in grams (14,3), percentages (7,4)
PRICE: DecimalArgs = {"max_digits": 14, "decimal_places": 4}
MASS: DecimalArgs = {"max_digits": 14, "decimal_places": 3}
PCT: DecimalArgs = {"max_digits": 7, "decimal_places": 4}


class Category(models.Model):
    name = models.CharField(_l("назва"), max_length=255, unique=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _l("категорія")
        verbose_name_plural = _l("категорії")

    def __str__(self) -> str:
        return self.name


class Ingredient(BaseModel):
    """Сировина або пакування (1С: довідник номенклатури, ТМЦ). Готова продукція й напівфабрикати — це рецептури."""

    name = models.CharField(_l("найменування"), max_length=255, db_index=True)
    kind = models.CharField(_l("вид"), max_length=8, choices=list(ITEM_KINDS.items()), default="RAW")
    unit = models.CharField(_l("одиниця"), max_length=4, choices=list(UNITS.items()), default="kg")
    unit_mass_g = models.DecimalField(_l("маса одиниці, г"), null=True, blank=True, **MASS)
    waste_pct = models.DecimalField(_l("відходи, %"), default=Decimal("0"), **PCT)
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL, verbose_name=_l("категорія")
    )
    protein = models.DecimalField(_l("білки на 100 г"), null=True, blank=True, **MASS)
    fat = models.DecimalField(_l("жири на 100 г"), null=True, blank=True, **MASS)
    carbs = models.DecimalField(_l("вуглеводи на 100 г"), null=True, blank=True, **MASS)
    fiber = models.DecimalField(_l("клітковина на 100 г"), null=True, blank=True, **MASS)
    dry_matter_pct = models.DecimalField(_l("сухі речовини, %"), null=True, blank=True, **PCT)
    sugar_pct = models.DecimalField(_l("цукор, %"), null=True, blank=True, **PCT)
    sat_fat = models.DecimalField(_l("насичені жири на 100 г"), null=True, blank=True, **MASS)
    salt = models.DecimalField(_l("сіль на 100 г"), null=True, blank=True, **MASS)
    label_name = models.CharField(
        _l("назва для етикетки"), max_length=255, blank=True, help_text=_l("порожньо — найменування")
    )
    composition = models.TextField(
        _l("склад (компоненти)"), blank=True, help_text=_l("як на етикетці постачальника, через кому")
    )
    allergens = models.JSONField(_l("алергени"), default=list, blank=True)
    allergens_verified = models.BooleanField(_l("алергени перевірено"), default=False)
    storage = models.CharField(_l("умови зберігання"), max_length=255, blank=True)
    shelf_life_days = models.PositiveIntegerField(_l("термін придатності, днів"), null=True, blank=True)
    external_id = models.CharField(_l("GUID в 1С"), max_length=64, blank=True, db_index=True)
    code_1c = models.CharField(_l("код в 1С"), max_length=64, blank=True)
    group_1c = models.CharField(_l("група в 1С"), max_length=255, blank=True)
    ean = models.CharField(_l("штрихкод (EAN)"), max_length=32, blank=True, db_index=True)
    needs_review = models.BooleanField(_l("потребує перевірки"), default=False)
    note = models.TextField(_l("примітка"), blank=True)
    # stock on all warehouses of 1C (register «Остатки», nightly exchange), in the unit of the item in 1C
    stock_qty = models.DecimalField(_l("залишок на складах 1С"), null=True, blank=True, **MASS)
    stock_at = models.DateTimeField(_l("залишок на дату"), null=True, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _l("сировина / упаковка")
        verbose_name_plural = _l("сировина та упаковка")

    def __str__(self) -> str:
        return self.name

    def grams_per_unit(self) -> Decimal | None:
        """Грамів в 1 одиниці закупівлі (кг = 1000, л = густина × 1000, шт = маса штуки)."""
        u, m = self.unit, self.unit_mass_g
        if u == "kg":
            return Decimal(1000)
        if u == "g":
            return Decimal(1)
        if u == "l":
            return m * 1000 if m else Decimal(1000)
        if u == "ml":
            return m or Decimal(1)
        return m

    def price_on(self, on_date: Any = None) -> Decimal | None:
        """Остання ціна з датою <= on_date (правило CakeLab §4); None = ціни немає (ніколи не 0).

        Ціни, схожі на ціну в іншій одиниці (`Price.unit_check`), не враховуються, доки технолог їх не перевірить."""
        qs = self.prices.filter(deleted_at__isnull=True, unit_check="")
        if on_date:
            qs = qs.filter(date__lte=on_date)
        p = qs.order_by("-date", "-id").first()
        return p.price if p else None


class IngredientAlias(models.Model):
    """Синоніми: назви з файлів рецептур (xlsx технолога, CakeLab) ↔ актуальні назви з 1С.

    `alias_key` — нормалізована назва (apps/integration_1c/matching.normalize). Підтверджений синонім
    технолог прив'язав сам: за ним наступні завантаження з 1С і xlsx зіставляються без питань.
    """

    SOURCES = {"XLSX": _l("Файл технолога"), "1C": _l("1С"), "MANUAL": _l("Вручну"), "CAKELAB": _l("CakeLab")}

    ingredient = models.ForeignKey(
        Ingredient, verbose_name=_l("сировина"), related_name="aliases", on_delete=models.CASCADE
    )
    alias_key = models.CharField(_l("ключ зіставлення"), max_length=255, unique=True)
    name = models.CharField(_l("назва у джерелі"), max_length=255, blank=True)
    source = models.CharField(_l("джерело"), max_length=8, choices=list(SOURCES.items()), default="MANUAL")
    confirmed = models.BooleanField(_l("підтверджено"), default=False)

    class Meta:
        verbose_name = _l("синонім назви")
        verbose_name_plural = _l("синоніми назв")

    def __str__(self) -> str:
        return self.alias_key


UNIT_CHECKS = {
    "UNIT": _l("ціна в іншій одиниці"),
    "OUTLIER": _l("ціна відрізняється від звичайної в рази"),
}


class Price(BaseModel):
    SOURCES = {"MANUAL": _l("Вручну"), "IMPORT": _l("Імпорт"), "1C": _l("1С"), "RECEIPT": _l("Прибуткова накладна")}

    ingredient = models.ForeignKey(
        Ingredient, verbose_name=_l("сировина"), related_name="prices", on_delete=models.CASCADE
    )
    date = models.DateField(_l("дата"), db_index=True)
    supplier = models.CharField(_l("постачальник"), max_length=255, blank=True)
    price = models.DecimalField(_l("ціна за одиницю без ПДВ"), **PRICE)
    source = models.CharField(_l("джерело"), max_length=8, choices=list(SOURCES.items()), default="MANUAL")
    doc = models.CharField(_l("документ"), max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_l("хто додав"), null=True, blank=True, on_delete=models.SET_NULL
    )
    # units (docs/calc-rules.md §19): `price` is always per purchase unit of the ingredient; a price quoted for
    # another unit (a pack of N pieces) keeps the source value and is recalculated once the technologist gives N
    unit = models.CharField(_l("одиниця ціни в джерелі"), max_length=32, blank=True)
    source_price = models.DecimalField(_l("ціна в джерелі"), null=True, blank=True, **PRICE)
    pack_qty = models.DecimalField(_l("одиниць закупівлі в одиниці ціни"), null=True, blank=True, **PRICE)
    unit_check = models.CharField(
        _l("перевірка одиниці"), max_length=8, choices=list(UNIT_CHECKS.items()), blank=True, db_index=True
    )
    typical_price = models.DecimalField(_l("звичайна ціна сировини"), null=True, blank=True, **PRICE)
    unit_confirmed = models.BooleanField(_l("одиницю перевірено"), default=False)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = _l("ціна")
        verbose_name_plural = _l("ціни")


class IngredientAnalog(models.Model):
    """Замінник сировини з 1С (регістр «Аналоги номенклатуры»): чим можна замінити ТМЦ і в якій пропорції.

    `product` — виріб, для якого діє заміна (порожньо — для всіх). Обмін перезаписує список цілком (нічний зріз).
    """

    ingredient = models.ForeignKey(Ingredient, related_name="analogs", on_delete=models.CASCADE)
    analog = models.ForeignKey(Ingredient, related_name="+", on_delete=models.CASCADE)
    product_guid = models.CharField(_l("GUID виробу в 1С"), max_length=64, blank=True)
    product_name = models.CharField(_l("виріб"), max_length=255, blank=True)
    qty = models.DecimalField(_l("кількість"), null=True, blank=True, **MASS)
    analog_qty = models.DecimalField(_l("кількість замінника"), null=True, blank=True, **MASS)
    priority = models.IntegerField(_l("пріоритет"), null=True, blank=True)
    waste_pct = models.DecimalField(_l("брак замінника, %"), null=True, blank=True, **PCT)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["ingredient", "priority", "id"]
        verbose_name = _l("замінник сировини")
        verbose_name_plural = _l("замінники сировини")
        constraints = [
            models.UniqueConstraint(
                fields=["ingredient", "analog", "product_guid"], name="uniq_analog_ingredient_analog_product"
            )
        ]

    def __str__(self) -> str:
        return f"{self.ingredient_id} → {self.analog_id}"

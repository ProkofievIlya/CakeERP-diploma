"""Проробки «що-якщо» й акти списання сировини на проробку.

Проробка — копія складу рецептури з іншими нормами й (за бажанням) іншими цінами сировини. Вона не змінює
рецептуру й не йде в бухгалтерію: це попередній розрахунок технолога (пункт ТЗ 3). Акт списання (пункт 4)
формується автоматично з проробки або рецептури на задану масу заміса й проводиться технологом; для обліку в 1С
з нього вивантажується файл — у 1С програма нічого не пише сама.
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _l

from apps.catalog.models import MASS, PCT, PRICE, Ingredient
from apps.core.documents import Document
from apps.core.models import BaseModel
from apps.recipes.models import LINE_TYPES, LINE_UNITS, Recipe

SCENARIO_STATUS = {"OPEN": _l("У роботі"), "ACCEPTED": _l("Прийнято"), "REJECTED": _l("Відхилено")}


class Scenario(BaseModel):
    """Сценарій «що-якщо» на основі рецептури."""

    recipe = models.ForeignKey(Recipe, verbose_name=_l("рецептура"), related_name="scenarios", on_delete=models.PROTECT)
    name = models.CharField(_l("назва"), max_length=255)
    status = models.CharField(_l("статус"), max_length=10, choices=list(SCENARIO_STATUS.items()), default="OPEN")
    yield_g = models.DecimalField(_l("вихід партії, г"), **MASS)
    comment = models.TextField(_l("коментар"), blank=True)
    # the margin of a new product before 1C has its sale price (calc §30): per 1 kg, without VAT
    planned_price = models.DecimalField(_l("планова ціна продажу за 1 кг"), null=True, blank=True, **PRICE)
    target_margin_pct = models.DecimalField(_l("бажана маржа, %"), null=True, blank=True, **PCT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_l("автор"), null=True, blank=True, on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["-updated_at"]
        verbose_name = _l("проробка")
        verbose_name_plural = _l("проробки")

    def __str__(self) -> str:
        return self.name


class ScenarioLine(models.Model):
    scenario = models.ForeignKey(Scenario, verbose_name=_l("проробка"), related_name="lines", on_delete=models.CASCADE)
    pos = models.PositiveIntegerField(_l("№"), default=0)
    type = models.CharField(_l("тип"), max_length=4, choices=list(LINE_TYPES.items()))
    ingredient = models.ForeignKey(
        Ingredient, verbose_name=_l("сировина"), null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    semi = models.ForeignKey(
        Recipe, verbose_name=_l("напівфабрикат"), null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    qty = models.DecimalField(_l("кількість"), **MASS)
    unit = models.CharField(_l("одиниця"), max_length=4, choices=list(LINE_UNITS.items()), default="g")
    waste_pct = models.DecimalField(_l("відходи, %"), null=True, blank=True, **PCT)
    price = models.DecimalField(
        _l("ціна для сценарію"), null=True, blank=True, help_text=_l("за одиницю закупівлі; порожньо — з 1С"), **PRICE
    )

    class Meta:
        verbose_name = _l("рядок проробки")
        verbose_name_plural = _l("склад проробки")
        ordering = ["scenario", "pos", "id"]

    def __str__(self) -> str:
        return f"{self.scenario_id}:{self.pos}"


class ScenarioSupplier(models.Model):
    """Сировина в проробці береться в іншого постачальника: його остання ціна замість ціни собівартості — в усьому
    дереві виробу, зокрема в напівфабрикатах (docs/calc-rules.md §25). Ціну запам'ятовано на момент вибору."""

    scenario = models.ForeignKey(
        Scenario, verbose_name=_l("проробка"), related_name="suppliers", on_delete=models.CASCADE
    )
    ingredient = models.ForeignKey(Ingredient, verbose_name=_l("сировина"), on_delete=models.PROTECT, related_name="+")
    supplier = models.CharField(_l("постачальник"), max_length=255)
    price = models.DecimalField(_l("ціна постачальника за одиницю закупівлі"), **PRICE)
    price_date = models.DateField(_l("дата ціни"))

    class Meta:
        ordering = ["scenario", "id"]
        verbose_name = _l("постачальник у проробці")
        verbose_name_plural = _l("постачальники в проробках")
        constraints = [
            models.UniqueConstraint(fields=["scenario", "ingredient"], name="uniq_scenario_supplier_ingredient")
        ]

    def __str__(self) -> str:
        return f"{self.scenario_id}: {self.ingredient_id} ← {self.supplier}"


class WriteOff(Document):
    """Акт списання сировини на проробку (номер СП-рік-NNNNN після проведення)."""

    PREFIX = "СП"

    scenario = models.ForeignKey(
        Scenario, verbose_name=_l("проробка"), null=True, blank=True, on_delete=models.PROTECT, related_name="writeoffs"
    )
    recipe = models.ForeignKey(Recipe, verbose_name=_l("рецептура"), on_delete=models.PROTECT, related_name="writeoffs")
    batch_g = models.DecimalField(_l("маса заміса, г"), **MASS)
    purpose = models.CharField(_l("мета проробки"), max_length=255, blank=True)

    class Meta(Document.Meta):
        verbose_name = _l("акт списання на проробку")
        verbose_name_plural = _l("акти списання на проробку")


class WriteOffLine(models.Model):
    doc = models.ForeignKey(WriteOff, verbose_name=_l("акт"), related_name="lines", on_delete=models.CASCADE)
    ingredient = models.ForeignKey(Ingredient, verbose_name=_l("сировина"), on_delete=models.PROTECT, related_name="+")
    qty = models.DecimalField(_l("кількість в одиницях закупівлі"), **MASS)
    unit = models.CharField(_l("одиниця"), max_length=4)
    price = models.DecimalField(_l("ціна"), null=True, blank=True, **PRICE)
    amount = models.DecimalField(_l("сума"), null=True, blank=True, **PRICE)

    class Meta:
        verbose_name = _l("рядок акта")
        verbose_name_plural = _l("рядки акта")
        ordering = ["doc", "id"]

    def __str__(self) -> str:
        return f"{self.doc_id}:{self.ingredient_id}"

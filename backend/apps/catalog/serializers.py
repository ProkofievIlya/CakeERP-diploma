"""Серіалізатори довідника сировини; приховування цін для ролей без `view.prices`."""

from collections.abc import Mapping
from typing import Any

from django.utils.translation import gettext as _
from rest_framework import serializers

from apps.core.schema import HIDDEN_PRICE_FIELDS

from .domain import ALLERGENS
from .label_names import suggest_label_name
from .models import Category, Ingredient, IngredientAlias, Price


def can_see_prices(context: Mapping[str, Any], perm: str = "view.prices") -> bool:
    req = context.get("request")
    return bool(req and req.user.is_authenticated and req.user.has_role_perm(perm))


class HidePricesMixin(serializers.Serializer):
    """Очищує грошові поля у відповіді для користувачів без `view.prices` (перевірка на сервері, не лише в UI)."""

    price_fields: tuple[str, ...] = ()
    price_perm = "view.prices"

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls.price_fields:
            HIDDEN_PRICE_FIELDS[cls] = cls.price_fields  # the OpenAPI schema marks them nullable

    def to_representation(self, instance: Any) -> dict[str, Any]:
        data = super().to_representation(instance)
        if self.price_fields and not can_see_prices(self.context, self.price_perm):
            for f in self.price_fields:
                if f in data:
                    data[f] = None
        return data


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name"]


def allergen_codes(value: list[str]) -> list[str]:
    """Перевіряє коди алергенів за довідником; повертає їх без повторів, за абеткою."""
    bad = [a for a in value if a not in ALLERGENS]
    if bad:
        raise serializers.ValidationError(_("Невідомі алергени: {bad}").format(bad=", ".join(bad)))
    return sorted(set(value))


def allergen_list_field() -> serializers.ListField:
    # a list of codes (not arbitrary JSON): typed in the schema, a plain string is rejected
    return serializers.ListField(child=serializers.CharField(), required=False)


class IngredientSerializer(serializers.ModelSerializer):
    allergens = allergen_list_field()
    category_name = serializers.CharField(source="category.name", read_only=True, allow_null=True, default=None)
    current_price = serializers.SerializerMethodField()
    other_names = serializers.SerializerMethodField(help_text="старі назви з 1С і назви з файлу технолога")
    label_name_suggestion = serializers.SerializerMethodField(
        help_text="назва для етикетки, поки технолог її не задав: назва з 1С без тари, фасування й торгової марки"
    )

    class Meta:
        model = Ingredient
        exclude = ["deleted_at"]
        # owned by 1C: changed only by the exchange
        read_only_fields = ["external_id", "code_1c", "group_1c", "stock_qty", "stock_at"]

    def get_current_price(self, obj: Ingredient) -> str | None:
        if not can_see_prices(self.context):
            return None
        p = getattr(obj, "latest_price", None) if hasattr(obj, "latest_price") else obj.price_on()
        return None if p is None else str(p)

    def get_other_names(self, obj: Ingredient) -> list[str]:
        seen, out = {obj.name.strip().lower()}, []
        for a in obj.aliases.all():
            n = (a.name or "").strip()
            if n and n.lower() not in seen:
                seen.add(n.lower())
                out.append(n)
        return out

    def get_label_name_suggestion(self, obj: Ingredient) -> str:
        return suggest_label_name(obj.name)

    def validate_allergens(self, value: list[str]) -> list[str]:
        return allergen_codes(value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Сухі речовини й цукор — частки 0…100 %; цукор і жир не більші за сухі речовини."""
        get = lambda f: attrs.get(f, getattr(self.instance, f, None))  # noqa: E731
        dry, sugar, fat = get("dry_matter_pct"), get("sugar_pct"), get("fat")
        for f, v in (("dry_matter_pct", dry), ("sugar_pct", sugar)):
            if v is not None and not (0 <= v <= 100):
                raise serializers.ValidationError({f: _("Значення має бути від 0 до 100 %.")})
        if dry is not None:
            if sugar is not None and sugar > dry:
                raise serializers.ValidationError({"sugar_pct": _("Цукру не може бути більше, ніж сухих речовин.")})
            if fat is not None and fat > dry:
                raise serializers.ValidationError({"fat": _("Жиру не може бути більше, ніж сухих речовин.")})
        sat, salt = get("sat_fat"), get("salt")
        if sat is not None and fat is not None and sat > fat:
            raise serializers.ValidationError({"sat_fat": _("Насичених жирів не може бути більше, ніж жирів.")})
        if salt is not None and not (0 <= salt <= 100):
            raise serializers.ValidationError({"salt": _("Значення має бути від 0 до 100 %.")})
        return attrs


class IngredientAliasSerializer(serializers.ModelSerializer):
    class Meta:
        model = IngredientAlias
        fields = "__all__"


class PriceSerializer(serializers.ModelSerializer):
    """Ціна завжди за одиницю закупівлі сировини (`ingredient_unit`); `unit` і `source_price` — як задано в 1С
    (docs/calc-rules.md §19). `unit_check` не порожній — ціна не входить у собівартість, доки її не перевірять."""

    supplier_name = serializers.CharField(source="supplier", read_only=True)
    ingredient_name = serializers.CharField(source="ingredient.name", read_only=True)
    ingredient_unit = serializers.CharField(source="ingredient.unit", read_only=True)

    class Meta:
        model = Price
        exclude = ["deleted_at"]
        read_only_fields = [
            "created_by", "unit", "source_price", "pack_qty", "unit_check", "typical_price", "unit_confirmed",
        ]  # fmt: skip


class PriceUnitResolveSerializer(serializers.Serializer):
    """Рішення технолога щодо одиниці ціни: `pack_qty` — ціну задано за упаковку з N одиниць; порожньо — ціна
    правильна."""

    pack_qty = serializers.DecimalField(max_digits=14, decimal_places=4, required=False, allow_null=True)


class NutritionImportSerializer(serializers.Serializer):
    """Результат завантаження шаблону харчової цінності."""

    rows = serializers.IntegerField()
    updated = serializers.IntegerField()
    unchanged = serializers.IntegerField()
    issues = serializers.ListField(child=serializers.CharField(), help_text="помилки рядків (рядок пропущено)")
    dry_run = serializers.BooleanField()


class NutritionStatsSerializer(serializers.Serializer):
    """Скільки сировини без харчової цінності і СР: усього й серед тієї, що є в рецептурах."""

    raw_total = serializers.IntegerField(help_text="уся сировина в довіднику")
    used = serializers.IntegerField(help_text="сировина в чинних версіях і чернетках рецептур")
    used_missing_kbzhv = serializers.IntegerField()
    used_missing_dry = serializers.IntegerField()
    used_missing_declaration = serializers.IntegerField(help_text="без насичених жирів або солі")
    used_missing_with_typical = serializers.IntegerField(help_text="з них є в довіднику типових значень")
    unused_missing = serializers.IntegerField(help_text="без харчової цінності, але ні в одній рецептурі")


class SolidsRowSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="назва у файлі технолога")
    target_id = serializers.IntegerField(allow_null=True)
    target = serializers.CharField(allow_blank=True, help_text="сировина з 1С")
    score = serializers.FloatField()
    dry = serializers.DecimalField(max_digits=7, decimal_places=4, allow_null=True)
    fat = serializers.DecimalField(max_digits=7, decimal_places=4, allow_null=True)
    sugar = serializers.DecimalField(max_digits=7, decimal_places=4, allow_null=True)
    filled = serializers.ListField(child=serializers.CharField())
    note = serializers.CharField(allow_blank=True)


class SolidsImportSerializer(serializers.Serializer):
    """Результат підтягування СР, жиру й цукру з файлу технолога."""

    names = serializers.IntegerField()
    matched = serializers.IntegerField()
    updated = serializers.IntegerField()
    rows = SolidsRowSerializer(many=True)
    dry_run = serializers.BooleanField()


class SupplierPricePointSerializer(serializers.Serializer):
    date = serializers.DateField()
    price = serializers.DecimalField(max_digits=14, decimal_places=4)


class SupplierPricesSerializer(serializers.Serializer):
    """Ціни одного постачальника сировини за рік (прибуткові накладні 1С або вручну)."""

    supplier = serializers.CharField()
    count = serializers.IntegerField()
    first_date = serializers.DateField(allow_null=True)
    first_price = serializers.DecimalField(max_digits=14, decimal_places=4, allow_null=True)
    last_date = serializers.DateField(allow_null=True)
    last_price = serializers.DecimalField(max_digits=14, decimal_places=4, allow_null=True)
    min_price = serializers.DecimalField(max_digits=14, decimal_places=4, allow_null=True)
    max_price = serializers.DecimalField(max_digits=14, decimal_places=4, allow_null=True)
    change_pct = serializers.DecimalField(max_digits=9, decimal_places=1, allow_null=True)
    history = SupplierPricePointSerializer(many=True)


def _price(**kw: Any) -> serializers.DecimalField:
    return serializers.DecimalField(max_digits=14, decimal_places=4, allow_null=True, **kw)


def _pct(**kw: Any) -> serializers.DecimalField:
    return serializers.DecimalField(max_digits=12, decimal_places=1, allow_null=True, **kw)


def _money(**kw: Any) -> serializers.DecimalField:
    return serializers.DecimalField(max_digits=16, decimal_places=2, allow_null=True, **kw)


class ComparedSupplierSerializer(serializers.Serializer):
    supplier = serializers.CharField()
    count = serializers.IntegerField(help_text="закупівель за рік")
    last_price = _price()
    last_date = serializers.DateField()
    prev_price = _price(help_text="ціна попередньої закупівлі")
    rise_pct = _pct(help_text="зміна останньої ціни від попередньої, %")
    rose = serializers.BooleanField(help_text="підняв ціну за останні 30 днів")
    fresh = serializers.BooleanField(help_text="закупівля не старша за 90 днів — бере участь у порівнянні")
    diff_pct = _pct(help_text="різниця з ціною собівартості, %")


class SupplierComparisonSerializer(serializers.Serializer):
    """Постачальники однієї сировини: хто дешевший, хто підняв ціну і скільки це в гривнях за місяць."""

    ingredient = serializers.IntegerField()
    name = serializers.CharField()
    unit = serializers.CharField()
    kind = serializers.CharField()
    current_price = _price(help_text="ціна, з якою рахується собівартість")
    suppliers = ComparedSupplierSerializer(many=True)
    fresh_count = serializers.IntegerField()
    best_supplier = serializers.CharField(allow_null=True)
    best_price = _price()
    best_diff_pct = _pct()
    usage_month = serializers.DecimalField(
        max_digits=16, decimal_places=3, allow_null=True, help_text="потреба за місяць за випуском з 1С"
    )
    best_effect_month = _money(help_text="зміна витрат за місяць у найдешевшого, ₴ (мінус — економія)")
    rose = serializers.ListField(child=serializers.CharField())


class SupplierComparisonPageSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    results = SupplierComparisonSerializer(many=True)


class SupplierEffectSerializer(serializers.Serializer):
    supplier = serializers.CharField()
    per_kg = _money(help_text="зміна собівартості 1 кг виробу, ₴")
    pct = _pct(help_text="зміна собівартості, %")
    month = _money(help_text="за місячний випуск, ₴")


class ImpactProductSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    qty = serializers.DecimalField(max_digits=16, decimal_places=4, help_text="одиниць закупівлі на 1 кг виробу")
    cost_per_kg = _money()
    kg_month = serializers.DecimalField(max_digits=16, decimal_places=1, allow_null=True)
    effects = SupplierEffectSerializer(many=True)


class ImpactTotalSerializer(serializers.Serializer):
    supplier = serializers.CharField()
    price = _price()
    diff_pct = _pct()
    month = _money(help_text="разом за місяць по всіх виробах, ₴ (мінус — економія)")


class SupplierImpactSerializer(serializers.Serializer):
    """Вплив вибору постачальника на собівартість виробів, у гривнях на 1 кг і за місяць."""

    current_price = _price()
    usage_month = serializers.DecimalField(max_digits=16, decimal_places=3)
    totals = ImpactTotalSerializer(many=True)
    products = ImpactProductSerializer(many=True)


class AnalogSerializer(serializers.Serializer):
    """Замінник сировини з 1С (лише для читання)."""

    analog = serializers.IntegerField()
    name = serializers.CharField()
    unit = serializers.CharField()
    product_name = serializers.CharField(allow_blank=True, help_text="для якого виробу; порожньо — для всіх")
    qty = serializers.CharField(allow_null=True, help_text="кількість сировини")
    analog_qty = serializers.CharField(allow_null=True, help_text="замість неї — стільки замінника")
    priority = serializers.IntegerField(allow_null=True)
    waste_pct = serializers.CharField(allow_null=True)
    stock_qty = serializers.CharField(allow_null=True, help_text="залишок замінника на складах 1С")

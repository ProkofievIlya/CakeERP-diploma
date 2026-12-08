"""Серіалізатори проробок і актів списання."""

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext as _
from rest_framework import serializers

from apps.catalog.serializers import HidePricesMixin
from apps.core.documents import LinesSerializer

from .models import Scenario, ScenarioLine, ScenarioSupplier, WriteOff, WriteOffLine
from .services import Resize


class ScenarioLineSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()

    class Meta:
        model = ScenarioLine
        fields = ["id", "pos", "type", "ingredient", "semi", "name", "qty", "unit", "waste_pct", "price"]

    def get_name(self, obj: ScenarioLine) -> str | None:
        ref = obj.semi if obj.type == "SEMI" else obj.ingredient
        return ref.name if ref else None

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        if data["type"] == "SEMI" and not data.get("semi"):
            raise serializers.ValidationError({"semi": _("Оберіть напівфабрикат.")})
        if data["type"] != "SEMI" and not data.get("ingredient"):
            raise serializers.ValidationError({"ingredient": _("Оберіть сировину або упаковку.")})
        if data["qty"] <= 0:
            raise serializers.ValidationError({"qty": _("Кількість має бути більшою за нуль.")})
        return data


class ScenarioSupplierSerializer(serializers.ModelSerializer):
    """Сировина, яку в проробці беруть в іншого постачальника, і його ціна на момент вибору."""

    name = serializers.CharField(source="ingredient.name", read_only=True)
    unit = serializers.CharField(source="ingredient.unit", read_only=True)

    class Meta:
        model = ScenarioSupplier
        fields = ["ingredient", "name", "unit", "supplier", "price", "price_date"]


class SetSupplierSerializer(serializers.Serializer):
    """Вибір постачальника сировини в проробці; порожній `supplier` — повернути ціну собівартості."""

    ingredient = serializers.IntegerField()
    supplier = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=255)


class ScenarioSerializer(serializers.ModelSerializer):
    lines = ScenarioLineSerializer(many=True, required=False)
    suppliers = ScenarioSupplierSerializer(many=True, read_only=True)
    recipe_name = serializers.CharField(source="recipe.name", read_only=True)
    status_title = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Scenario
        fields = [
            "id", "recipe", "recipe_name", "name", "status", "status_title", "yield_g", "comment", "lines",
            "suppliers", "planned_price", "target_margin_pct", "created_by", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = ["created_by", "created_at", "updated_at"]


def _cm() -> serializers.DecimalField:
    return serializers.DecimalField(
        max_digits=7, decimal_places=2, min_value=Decimal("0.01"), required=False, allow_null=True
    )


class CreateScenarioSerializer(serializers.Serializer):
    """Нова проробка з рецептури; з діаметрами (і висотами) — перерахунок торта під інший розмір, см."""

    recipe = serializers.IntegerField()
    name = serializers.CharField(required=False, allow_blank=True, max_length=255)
    diameter_from = _cm()
    diameter_to = _cm()
    height_from = _cm()
    height_to = _cm()
    supplier_ingredient = serializers.IntegerField(required=False, allow_null=True)
    supplier = serializers.CharField(required=False, allow_blank=True, max_length=255)

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        if bool(data.get("supplier_ingredient")) != bool(data.get("supplier")):
            raise serializers.ValidationError({"supplier": _("Вкажіть сировину й постачальника разом.")})
        for a, b, msg in (
            ("diameter_from", "diameter_to", _("Вкажіть обидва діаметри: було й стане.")),
            ("height_from", "height_to", _("Вкажіть обидві висоти: було й стане.")),
        ):
            if (data.get(a) is None) != (data.get(b) is None):
                raise serializers.ValidationError({b: msg})
        if data.get("height_from") is not None and data.get("diameter_from") is None:
            raise serializers.ValidationError({"diameter_to": _("Висота змінюється лише разом із діаметром.")})
        return data

    def resize(self) -> Resize | None:
        d = self.validated_data
        if d.get("diameter_from") is None:
            return None
        return Resize(d["diameter_from"], d["diameter_to"], d.get("height_from"), d.get("height_to"))


class CompareSupplierSerializer(serializers.Serializer):
    ingredient = serializers.IntegerField()
    name = serializers.CharField()
    unit = serializers.CharField()
    supplier = serializers.CharField()
    price_before = serializers.DecimalField(
        max_digits=14, decimal_places=4, allow_null=True, help_text="ціна собівартості"
    )
    price_after = serializers.DecimalField(max_digits=14, decimal_places=4)
    price_date = serializers.DateField()
    change_pct = serializers.DecimalField(max_digits=12, decimal_places=1, allow_null=True)


class PlannedPricingSerializer(serializers.Serializer):
    """Маржа нового виробу до появи ціни в 1С (calc §30): усе за 1 кг, без ПДВ."""

    full_cost_per_kg = serializers.CharField(allow_null=True, help_text="повна собівартість 1 кг проробки")
    planned_price = serializers.CharField(allow_null=True)
    margin_amount = serializers.CharField(allow_null=True)
    margin_pct = serializers.CharField(allow_null=True)
    target_margin_pct = serializers.CharField(allow_null=True)
    price_for_target = serializers.CharField(allow_null=True, help_text="ціна під бажану маржу")
    recipe_price_per_kg = serializers.CharField(allow_null=True, help_text="ціна продажу рецептури з 1С за 1 кг")
    similar_price_per_kg = serializers.CharField(allow_null=True, help_text="медіана цін схожих виробів з 1С")
    similar_count = serializers.IntegerField()
    similar_by = serializers.CharField(allow_blank=True, help_text="brand — та сама марка, category — категорія")


class CompareSerializer(serializers.Serializer):
    """Порівняння чинної рецептури зі сценарієм."""

    scenario = serializers.IntegerField()
    base = serializers.DictField(child=serializers.CharField(allow_null=True))
    scenario_totals = serializers.DictField(child=serializers.CharField(allow_null=True))
    cost_change_pct = serializers.CharField(allow_null=True)
    complete = serializers.BooleanField()
    suppliers = CompareSupplierSerializer(many=True)
    lines = serializers.ListField(child=serializers.DictField())
    pricing = PlannedPricingSerializer(allow_null=True, help_text="null — роль не бачить цін")


class WriteOffLineSerializer(HidePricesMixin, serializers.ModelSerializer):
    price_fields = ("price", "amount")
    name = serializers.CharField(source="ingredient.name", read_only=True)

    class Meta:
        model = WriteOffLine
        fields = ["id", "ingredient", "name", "qty", "unit", "price", "amount"]
        read_only_fields = ["price", "amount"]


class WriteOffSerializer(LinesSerializer):
    lines = WriteOffLineSerializer(many=True, read_only=True)
    recipe_name = serializers.CharField(source="recipe.name", read_only=True)
    status_title = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = WriteOff
        fields = [
            "id", "number", "date", "status", "status_title", "recipe", "recipe_name", "scenario", "batch_g",
            "purpose", "comment", "lines", "posted_at", "created_at",
        ]  # fmt: skip
        read_only_fields = ["number", "status", "recipe", "scenario", "batch_g", "posted_at", "created_at"]


class CreateWriteOffSerializer(serializers.Serializer):
    recipe = serializers.IntegerField(required=False)
    scenario = serializers.IntegerField(required=False)
    batch_g = serializers.DecimalField(max_digits=14, decimal_places=3)
    purpose = serializers.CharField(required=False, allow_blank=True, max_length=255)

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        if not data.get("recipe") and not data.get("scenario"):
            raise serializers.ValidationError(_("Вкажіть рецептуру або проробку."))
        return data

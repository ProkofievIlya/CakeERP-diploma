"""Серіалізатори відповідей аналітики (лише для читання й опису схеми API)."""

from rest_framework import serializers


class CostFactorSerializer(serializers.Serializer):
    ingredient = serializers.IntegerField()
    name = serializers.CharField()
    qty = serializers.CharField(allow_null=True, help_text="одиниць закупівлі на 1 кг виробу")
    unit = serializers.CharField()
    price_from = serializers.CharField(allow_null=True)
    price_to = serializers.CharField(allow_null=True)
    effect = serializers.CharField(allow_null=True, help_text="зміна собівартості 1 кг, ₴")
    share_pct = serializers.CharField(allow_null=True, help_text="частка у зміні, %")
    effect_month = serializers.CharField(allow_null=True, help_text="вплив на місячний випуск, ₴ (дані 1С)")


class ApprovedVersionSerializer(serializers.Serializer):
    no = serializers.IntegerField()
    approved_at = serializers.DateTimeField()


class CostExplainSerializer(serializers.Serializer):
    """Пояснення зміни собівартості 1 кг за період."""

    recipe = serializers.IntegerField()
    name = serializers.CharField()
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    cost_from = serializers.CharField(allow_null=True)
    cost_to = serializers.CharField(allow_null=True)
    delta = serializers.CharField(allow_null=True)
    change_pct = serializers.CharField(allow_null=True)
    complete = serializers.BooleanField()
    output_kg_month = serializers.CharField(allow_null=True, help_text="середній випуск за місяць з 1С, кг")
    impact_month = serializers.CharField(allow_null=True, help_text="зміна собівартості × випуск за місяць, ₴")
    factors = CostFactorSerializer(many=True)
    other = serializers.CharField(allow_null=True, help_text="не пояснено цінами сировини")
    versions = ApprovedVersionSerializer(many=True)


STABILITY_LEVELS = ["STABLE", "MODERATE", "VOLATILE", "UNKNOWN"]


def _pct() -> serializers.DecimalField:
    return serializers.DecimalField(max_digits=12, decimal_places=1, allow_null=True)


def _price() -> serializers.DecimalField:
    return serializers.DecimalField(max_digits=14, decimal_places=4)


class SupplierStabilitySerializer(serializers.Serializer):
    """Надійність постачальника за період (аналітична база SQLite)."""

    supplier = serializers.CharField()
    ingredients = serializers.IntegerField(help_text="скільки різної сировини купували")
    purchases = serializers.IntegerField()
    last_date = serializers.DateField()
    cv_pct = _pct()
    level = serializers.ChoiceField(choices=STABILITY_LEVELS)
    rises = serializers.IntegerField(help_text="скільки разів наступна закупівля дорожча за попередню")
    falls = serializers.IntegerField()
    avg_change_pct = _pct()


class PricePointSerializer(serializers.Serializer):
    date = serializers.DateField()
    price = _price()


class SupplierHistorySerializer(serializers.Serializer):
    """Ціни однієї сировини в постачальника за період і їх стабільність."""

    ingredient_id = serializers.IntegerField()
    ingredient = serializers.CharField()
    unit = serializers.CharField()
    count = serializers.IntegerField()
    first_price = _price()
    last_price = _price()
    last_date = serializers.DateField()
    change_pct = _pct()
    cv_pct = _pct()
    max_rise_pct = _pct()
    rises = serializers.IntegerField()
    level = serializers.ChoiceField(choices=STABILITY_LEVELS)
    history = PricePointSerializer(many=True)

"""Серіалізатори рецептур і версій; перевірка прав на ціноутворення."""

from collections.abc import Iterable
from typing import Any

from django.utils.translation import gettext as _
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.catalog.serializers import HidePricesMixin, allergen_codes, allergen_list_field
from apps.core.models import User

from .models import LAB_STATUS, PROD_STATUS, Recipe, RecipeLine, RecipeVersion, TrialBake


class RecipeLineSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()

    class Meta:
        model = RecipeLine
        fields = ["id", "pos", "type", "ingredient", "semi", "name", "qty", "unit", "waste_pct"]

    def get_name(self, obj: RecipeLine) -> str | None:
        ref = obj.semi if obj.type == "SEMI" else obj.ingredient
        return ref.name if ref else None

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        if data.get("type") == "SEMI":
            if not data.get("semi") or data.get("ingredient"):
                raise serializers.ValidationError(_("Рядок-напівфабрикат має посилатися лише на напівфабрикат."))
            if data["semi"].kind != "SEMI":
                raise serializers.ValidationError(_("«{semi}» не є напівфабрикатом.").format(semi=data["semi"].name))
        elif not data.get("ingredient") or data.get("semi"):
            raise serializers.ValidationError(_("Рядок сировини або упаковки має посилатися на позицію номенклатури."))
        if data.get("qty") is not None and data["qty"] <= 0:
            raise serializers.ValidationError(_("Кількість має бути більшою за нуль."))
        if data.get("waste_pct") is not None and not 0 <= data["waste_pct"] < 100:
            raise serializers.ValidationError(_("Відходи — від 0 до 100 %."))
        return data


def _user_name(user: User | None) -> str:
    """ПІБ користувача для історії версій; порожньо — версія з обміну з 1С або файлу (без автора)."""
    return "" if user is None else (user.get_full_name() or user.username)


class RecipeVersionSerializer(serializers.ModelSerializer):
    """Лише форма вхідних даних; життєвий цикл версії — у services.py."""

    lines = RecipeLineSerializer(many=True, required=False)
    created_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()

    class Meta:
        model = RecipeVersion
        fields = [
            "id",
            "recipe",
            "no",
            "status",
            "yield_g",
            "process",
            "comment",
            "created_by",
            "created_at",
            "submitted_at",
            "approved_by",
            "approved_at",
            "created_by_name",
            "approved_by_name",
            "lines",
        ]
        read_only_fields = [
            "no",
            "status",
            "created_by",
            "created_at",
            "submitted_at",
            "approved_by",
            "approved_at",
        ]

    def get_created_by_name(self, obj: RecipeVersion) -> str:
        return _user_name(obj.created_by)

    def get_approved_by_name(self, obj: RecipeVersion) -> str:
        return _user_name(obj.approved_by)

    def validate_yield_g(self, value: Any) -> Any:
        if value <= 0:
            raise serializers.ValidationError(_("Вихід має бути більшим за нуль."))
        return value


class CurrentVersionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    no = serializers.IntegerField()
    status = serializers.CharField()
    yield_g = serializers.DecimalField(max_digits=14, decimal_places=3)
    created_at = serializers.DateTimeField()
    approved_at = serializers.DateTimeField(allow_null=True)
    comment = serializers.CharField(help_text="звідки версія: «Нормативи 1С від …», файл технолога")


def _other_names(name: str, aliases: Iterable[Any]) -> list[str]:
    """Назви-синоніми без поточної (з точністю до регістру), без повторів."""
    seen = {name.strip().lower()}
    out = []
    for a in aliases:
        n = (a.name or "").strip()
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out


class RecipeSerializer(HidePricesMixin, serializers.ModelSerializer):
    """Картка рецептури; собівартість вручну, накладні, націнка й ціна продажу — лише для ролей з `view.prices`."""

    may_contain = allergen_list_field()
    category_name = serializers.CharField(source="category.name", read_only=True, allow_null=True, default=None)
    current_version = serializers.SerializerMethodField()
    other_names = serializers.SerializerMethodField(help_text="старі назви з 1С і назви з файлу технолога")

    PRICING_FIELDS = ("overhead_pct", "markup_pct", "actual_price")
    # commercial data: the production line and viewers get null (checked on the server, not only in the UI)
    price_fields = ("manual_cost_per_kg", *PRICING_FIELDS)

    class Meta:
        model = Recipe
        exclude = ["deleted_at"]
        read_only_fields = ["created_by", "actual_price_type", "actual_price_date", "actual_price_unit"]

    @extend_schema_field(CurrentVersionSerializer(allow_null=True))
    def get_current_version(self, obj: Recipe) -> dict[str, Any] | None:
        v = obj.current_version()
        return None if v is None else CurrentVersionSerializer(v).data

    def get_other_names(self, obj: Recipe) -> list[str]:
        return _other_names(obj.name, obj.aliases.all())

    def validate_may_contain(self, value: list[str]) -> list[str]:
        return allergen_codes(value)

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        user: User | None = getattr(self.context.get("request"), "user", None)
        if user is not None and not user.has_role_perm("recipe.pricing"):
            changed = [
                f
                for f in self.PRICING_FIELDS
                if f in data and (self.instance is None or getattr(self.instance, f) != data[f])
            ]
            if changed:
                raise serializers.ValidationError(_("Немає прав змінювати накладні, націнку та ціну продажу."))
        if "actual_price" in data and (self.instance is None or self.instance.actual_price != data["actual_price"]):
            # a price entered by hand: per unit of the calculation, not a 1C price type (calc §28)
            data.update(actual_price_type="", actual_price_date=None, actual_price_unit="")
        scope = data.get("scope") or getattr(self.instance, "scope", "PRODUCTION")
        allowed = LAB_STATUS if scope == "LAB" else PROD_STATUS
        if "status" not in data and (self.instance is None or self.instance.status not in allowed):
            data["status"] = "IDEA" if scope == "LAB" else "ACTIVE"  # default that fits the scope
        if data.get("status", getattr(self.instance, "status", None)) not in allowed:
            raise serializers.ValidationError({"status": _("Статус не підходить для цього контуру.")})
        moving_semi_to_lab = (
            self.instance is not None
            and self.instance.kind == "SEMI"
            and self.instance.scope != "LAB"
            and scope == "LAB"
        )
        if (
            moving_semi_to_lab
            and self.instance is not None
            and self.instance.used_in_lines.filter(version__recipe__scope="PRODUCTION").exists()
        ):
            raise serializers.ValidationError(
                {"scope": _("Напівфабрикат входить у виробничі рецептури, його не можна перевести в лабораторію.")}
            )
        return data


class TrialBakeSerializer(serializers.ModelSerializer):
    class Meta:
        model = TrialBake
        fields = "__all__"
        read_only_fields = ["created_by"]

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        for f in ("taste", "look", "texture", "aroma"):
            if data.get(f) is not None and not 1 <= data[f] <= 5:
                raise serializers.ValidationError({f: _("Оцінка від 1 до 5.")})
        return data


class CostingRowSerializer(serializers.Serializer):
    """Рядок реєстру калькуляцій (лише для читання)."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    kind = serializers.CharField()
    version = serializers.IntegerField(allow_null=True)
    version_status = serializers.CharField(allow_null=True)
    complete = serializers.BooleanField()
    issues = serializers.IntegerField(help_text="скільки зауважень у розрахунку")
    cost_per_kg = serializers.CharField(allow_null=True)
    basis = serializers.CharField(help_text="pcs — на 1 шт, kg — на 1 кг")
    full_cost = serializers.CharField(allow_null=True)
    actual_price = serializers.CharField(allow_null=True)
    price_type = serializers.CharField(allow_blank=True, help_text="тип ціни продажу з 1С; порожньо — введена вручну")
    margin_pct = serializers.CharField(allow_null=True)
    breakeven_pct = serializers.CharField(
        allow_null=True, help_text="на скільки % може подорожчати сировина до нульової маржі; мінус — збиток"
    )


class SalePriceTypeSerializer(serializers.Serializer):
    """Тип ціни продажу з 1С (лише для читання)."""

    price_type = serializers.CharField()
    products = serializers.IntegerField(help_text="скільки виробів мають ціну цього типу")
    main_for = serializers.IntegerField(help_text="для скількох виробів це основна ціна (маржа калькуляції)")


class SalePriceRowSerializer(serializers.Serializer):
    """Ціна продажу одного типу на картці рецептури (calc §28)."""

    price_type = serializers.CharField()
    date = serializers.DateField()
    price = serializers.CharField(help_text="як у 1С, за одиницю unit")
    unit = serializers.CharField(allow_blank=True, help_text="pcs | kg; порожньо — в одиниці розрахунку")
    vat_included = serializers.BooleanField(help_text="ціна в 1С з ПДВ (тип ціни «ЦенаВключаетНДС»)")
    basis_price = serializers.CharField(
        allow_null=True, help_text="без ПДВ, в одиниці розрахунку; null — невідома маса 1 шт"
    )
    margin_amount = serializers.CharField(allow_null=True)
    margin_pct = serializers.CharField(allow_null=True)
    main = serializers.BooleanField(help_text="основна ціна: з неї маржа калькуляції")


class MarginRiskRowSerializer(serializers.Serializer):
    """Рядок «Маржа й подорожчання сировини» (calc §29, лише для читання)."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    basis = serializers.CharField(help_text="pcs — на 1 шт, kg — на 1 кг")
    complete = serializers.BooleanField()
    price_type = serializers.CharField(allow_blank=True)
    price = serializers.CharField(allow_null=True)
    full_cost = serializers.CharField(allow_null=True)
    margin_amount = serializers.CharField(allow_null=True)
    margin_pct = serializers.CharField(allow_null=True)
    extra_cost = serializers.CharField(allow_null=True, help_text="на скільки зросте повна собівартість одиниці")
    margin_after = serializers.CharField(allow_null=True)
    margin_after_pct = serializers.CharField(allow_null=True)
    breakeven_pct = serializers.CharField(allow_null=True)
    level = serializers.ChoiceField(choices=["LOSS", "RISK", "OK", "UNKNOWN"])
    monthly_qty = serializers.CharField(allow_null=True, help_text="середній випуск за місяць з 1С, в одиниці basis")
    monthly_margin = serializers.CharField(allow_null=True)
    monthly_extra_cost = serializers.CharField(allow_null=True)


class LabelPartSerializer(serializers.Serializer):
    ingredient = serializers.IntegerField()
    name = serializers.CharField()
    share_pct = serializers.CharField(help_text="частка в масі нетто закладки, %")
    components = serializers.CharField(allow_blank=True)
    allergen = serializers.BooleanField()
    name_suggested = serializers.BooleanField(help_text="назву для етикетки не задано: взято назву з 1С без тари")


class LabelSerializer(serializers.Serializer):
    """Етикетка виробу (лише для читання)."""

    recipe = serializers.IntegerField()
    name = serializers.CharField()
    ean = serializers.CharField(allow_blank=True)
    ean_valid = serializers.BooleanField(allow_null=True)
    mass_g = serializers.CharField(allow_null=True)
    composition = LabelPartSerializer(many=True)
    allergens = serializers.ListField(child=serializers.CharField())
    may_contain = serializers.ListField(child=serializers.CharField())
    nutrition100 = serializers.DictField(child=serializers.CharField(allow_null=True))
    nutrition_complete = serializers.BooleanField()
    declaration_complete = serializers.BooleanField()
    text = serializers.CharField()
    issues = serializers.ListField(child=serializers.CharField())


class LabelCheckSerializer(serializers.Serializer):
    """Результат перевірки одного рядка файлу зі штрихкодами."""

    row = serializers.IntegerField()
    ean = serializers.CharField(allow_blank=True)
    name = serializers.CharField(allow_blank=True)
    recipe = serializers.IntegerField(allow_null=True)
    recipe_name = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=["ok", "warn", "error"])
    findings = serializers.ListField(child=serializers.CharField())


class LineRecipeLineSerializer(serializers.Serializer):
    type = serializers.CharField()
    ref = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    qty = serializers.CharField(allow_null=True)
    unit = serializers.ChoiceField(choices=["kg", "pcs"])


class LineRecipeSectionSerializer(serializers.Serializer):
    """Розділ робочої рецептури: виріб або НФ з потребою на заміс."""

    recipe = serializers.IntegerField()
    name = serializers.CharField()
    need_kg = serializers.CharField(allow_null=True)
    k = serializers.CharField(allow_null=True)
    lines = LineRecipeLineSerializer(many=True)


class LineRecipeSerializer(serializers.Serializer):
    """Робоча рецептура на заміс: маса заміса й розділи (виріб, далі НФ у порядку приготування)."""

    target_kg = serializers.CharField(allow_null=True)
    sections = LineRecipeSectionSerializer(many=True)


class InstructionSectionSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    text = serializers.CharField(allow_blank=True)
    auto = serializers.BooleanField(help_text="текст заповнено з рецептури")


class InstructionSerializer(serializers.Serializer):
    recipe = serializers.IntegerField()
    number = serializers.CharField(allow_blank=True)
    sections = InstructionSectionSerializer(many=True)


class InstructionSaveSerializer(serializers.Serializer):
    number = serializers.CharField(required=False, allow_blank=True, max_length=64)
    sections = serializers.DictField(child=serializers.CharField(allow_blank=True, max_length=20000))


# ---- technological card data (apps/recipes/techcard.py) -------------------------------------------------------------


class TechKeyValueSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    value = serializers.CharField(allow_blank=True)
    auto = serializers.BooleanField(required=False)


class TechColumnSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()


class TechPhyschemRowSerializer(serializers.Serializer):
    key = serializers.CharField(required=False)
    title = serializers.CharField()
    tolerance = serializers.CharField(allow_blank=True)
    values = serializers.DictField(child=serializers.CharField(allow_blank=True))
    computed = serializers.DictField(child=serializers.CharField(allow_blank=True), required=False)


class TechPhyschemSerializer(serializers.Serializer):
    columns = TechColumnSerializer(many=True)
    rows = TechPhyschemRowSerializer(many=True)
    extra = TechPhyschemRowSerializer(many=True)


class TechToxicSerializer(serializers.Serializer):
    name = serializers.CharField()
    level = serializers.CharField(allow_blank=True)
    method = serializers.CharField(allow_blank=True)


class TechMatrixColumnSerializer(serializers.Serializer):
    title = serializers.CharField()
    semi = serializers.IntegerField(allow_null=True)
    output_kg = serializers.CharField(allow_null=True)


class TechMatrixRowSerializer(serializers.Serializer):
    ingredient = serializers.IntegerField()
    name = serializers.CharField()
    dry_pct = serializers.CharField(allow_null=True)
    by_column_kg = serializers.ListField(child=serializers.CharField(allow_null=True))
    total_kg = serializers.CharField(allow_null=True)
    dry_kg = serializers.CharField(allow_null=True)
    fat_pct = serializers.CharField(allow_null=True)
    fat_kg = serializers.CharField(allow_null=True)
    sugar_pct = serializers.CharField(allow_null=True)
    sugar_kg = serializers.CharField(allow_null=True)


class TechMatrixSerializer(serializers.Serializer):
    """Рецептура «сировина × НФ» (кг на партію, нетто в момент закладки)."""

    columns = TechMatrixColumnSerializer(many=True)
    rows = TechMatrixRowSerializer(many=True)
    column_totals_kg = serializers.ListField(child=serializers.CharField(allow_null=True))
    total_kg = serializers.CharField(allow_null=True)
    dry_kg = serializers.CharField(allow_null=True)
    fat_kg = serializers.CharField(allow_null=True)
    sugar_kg = serializers.CharField(allow_null=True)
    yield_kg = serializers.CharField(allow_null=True)
    fat_on_dry_pct = serializers.CharField(allow_null=True)
    sugar_on_dry_pct = serializers.CharField(allow_null=True)


class TechCardDataSerializer(serializers.Serializer):
    """Дані технологічної карти: збережене технологом поверх розрахованого й типового."""

    recipe = serializers.IntegerField()
    number = serializers.CharField(allow_blank=True)
    organoleptic = TechKeyValueSerializer(many=True)
    physchem = TechPhyschemSerializer()
    micro = TechKeyValueSerializer(many=True)
    toxic = TechToxicSerializer(many=True)
    mycotoxins = serializers.CharField(allow_blank=True)
    energy = serializers.DictField(child=serializers.JSONField())
    matrix = TechMatrixSerializer()


class TechCardSaveSerializer(serializers.Serializer):
    """Збереження даних техкарти: значення за ключами; порожнє — розраховане або типове."""

    number = serializers.CharField(required=False, allow_blank=True, max_length=64)
    organoleptic = serializers.DictField(child=serializers.CharField(allow_blank=True, max_length=500), required=False)
    physchem = serializers.JSONField(
        required=False, help_text="{tolerance: {key: str}, values: {key: {col: str}}, extra: [...]}"
    )
    micro = serializers.DictField(child=serializers.CharField(allow_blank=True, max_length=500), required=False)
    toxic = TechToxicSerializer(many=True, required=False)
    mycotoxins = serializers.CharField(required=False, allow_blank=True, max_length=5000)


class DraftRowSerializer(serializers.Serializer):
    """Чернетка рецептури в розборі: готова до затвердження чи з зауваженнями."""

    version = serializers.IntegerField()
    recipe = serializers.IntegerField()
    name = serializers.CharField()
    kind = serializers.CharField()
    no = serializers.IntegerField()
    comment = serializers.CharField(allow_blank=True)
    created_at = serializers.CharField(allow_null=True)
    ready = serializers.BooleanField()
    issues = serializers.ListField(child=serializers.CharField(), help_text="зауваження (до 5)")
    issue_count = serializers.IntegerField()
    output_month = serializers.DecimalField(
        max_digits=14, decimal_places=3, allow_null=True, help_text="середній випуск за місяць з 1С"
    )
    output_unit = serializers.CharField(allow_blank=True, help_text="kg або pcs")


class OutputMonthSerializer(serializers.Serializer):
    """Випуск виробу за один місяць з 1С."""

    month = serializers.DateField()
    qty = serializers.DecimalField(max_digits=14, decimal_places=3)
    unit = serializers.CharField()
    kg = serializers.DecimalField(max_digits=14, decimal_places=3, allow_null=True)


class OutputSerializer(serializers.Serializer):
    """Випуск виробу з 1С: середній за останні місяці й помісячно (до 12 місяців)."""

    avg_month = serializers.DecimalField(max_digits=14, decimal_places=3, allow_null=True)
    avg_kg = serializers.DecimalField(max_digits=14, decimal_places=3, allow_null=True)
    unit = serializers.CharField(allow_blank=True)
    months = OutputMonthSerializer(many=True)


class DraftReasonSerializer(serializers.Serializer):
    code = serializers.CharField()
    text = serializers.CharField()
    count = serializers.IntegerField()


class DraftSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    ready = serializers.IntegerField()
    with_issues = serializers.IntegerField()
    reasons = DraftReasonSerializer(many=True, help_text="чому не готові: скільки чернеток з кожною причиною")


class ApproveDraftsSerializer(serializers.Serializer):
    versions = serializers.ListField(
        child=serializers.IntegerField(), required=False, allow_null=True, help_text="порожньо — усі готові"
    )


class ApproveSkippedSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(allow_blank=True)
    reason = serializers.CharField(allow_blank=True)


class ApproveDraftsResultSerializer(serializers.Serializer):
    approved = serializers.IntegerField()
    skipped = ApproveSkippedSerializer(many=True)


class FactLineSerializer(serializers.Serializer):
    item_name = serializers.CharField()
    ingredient = serializers.IntegerField(allow_null=True)
    semi = serializers.IntegerField(allow_null=True)
    unit = serializers.CharField(allow_blank=True)
    qty = serializers.CharField(help_text="факт за місяць")
    norm_qty = serializers.CharField(allow_null=True, help_text="норма на фактичний випуск")
    deviation_pct = serializers.CharField(allow_null=True, help_text="факт проти норми, %")
    waste_qty = serializers.CharField(allow_null=True)
    defect_qty = serializers.CharField(allow_null=True)
    flag = serializers.BooleanField(help_text="відхилення від норми 5 % і більше")


class FactMonthSerializer(serializers.Serializer):
    month = serializers.DateField()
    lines = FactLineSerializer(many=True)


class DefectRowSerializer(serializers.Serializer):
    month = serializers.DateField()
    origin = serializers.CharField(help_text="PRODUCTION — брак у виробництві, WRITEOFF — списання")
    reason = serializers.CharField(allow_blank=True)
    qty = serializers.CharField()
    output_qty = serializers.CharField(allow_null=True)


class OnecCostRowSerializer(serializers.Serializer):
    month = serializers.DateField()
    unit = serializers.CharField(allow_blank=True)
    qty = serializers.CharField(allow_null=True)
    unit_cost = serializers.CharField(allow_null=True)
    materials = serializers.CharField(allow_null=True)
    labour = serializers.CharField(allow_null=True)
    energy = serializers.CharField(allow_null=True)
    variable = serializers.CharField(allow_null=True)
    fixed = serializers.CharField(allow_null=True)
    planned_full_cost = serializers.CharField(allow_null=True, help_text="планова повна собівартість програми")
    planned_diff_pct = serializers.CharField(allow_null=True, help_text="1С проти планової, %")


class OnecProductionSerializer(serializers.Serializer):
    """Виробництво виробу за даними 1С (лише для читання)."""

    facts = FactMonthSerializer(many=True)
    defects = DefectRowSerializer(many=True)
    costs = OnecCostRowSerializer(many=True)

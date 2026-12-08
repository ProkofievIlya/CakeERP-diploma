"""Серіалізатори журналу обміну з 1С."""

from rest_framework import serializers

from .models import ExchangeLog


class ExchangeLogSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source="user.username", read_only=True, allow_null=True, default=None)
    direction_title = serializers.CharField(source="get_direction_display", read_only=True)
    source_title = serializers.CharField(source="get_source_display", read_only=True)
    status_title = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = ExchangeLog
        fields = "__all__"


class MatchCandidateSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    group_1c = serializers.CharField()
    code_1c = serializers.CharField()
    score = serializers.FloatField()


class UnmatchedSerializer(serializers.Serializer):
    """Запис без GUID 1С і підказки з довідника 1С (екран «Зіставлення з 1С»)."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    kind = serializers.CharField()
    unit = serializers.CharField()
    used_in = serializers.IntegerField(help_text="у скількох рецептурах")
    candidates = MatchCandidateSerializer(many=True)


class LinkSerializer(serializers.Serializer):
    ingredient = serializers.IntegerField(help_text="запис без GUID 1С (з файлу технолога)")
    target = serializers.IntegerField(help_text="запис з 1С")


class LinkRecipeSerializer(serializers.Serializer):
    recipe = serializers.IntegerField(help_text="рецептура з файлу технолога")
    target = serializers.IntegerField(help_text="рецептура з 1С")


class LinkPairSerializer(serializers.Serializer):
    record = serializers.IntegerField(help_text="запис без GUID 1С")
    target = serializers.IntegerField(help_text="запис з 1С")


LINK_TYPES = [("ingredient", "ingredient"), ("recipe", "recipe")]


class LinkBulkSerializer(serializers.Serializer):
    entity = serializers.ChoiceField(choices=LINK_TYPES, default="ingredient", help_text="що прив'язувати")
    pairs = serializers.ListField(child=LinkPairSerializer(), allow_empty=False, max_length=200)


class LinkBulkResultSerializer(serializers.Serializer):
    linked = serializers.IntegerField()
    remarks = serializers.ListField(child=serializers.CharField(), help_text="пари, які не вдалося прив'язати")


class PushResultSerializer(serializers.Serializer):
    """Коротка відповідь для 1С: за нею обробка 1С вирішує, чи прибрати пакет з черги."""

    log_id = serializers.IntegerField()
    status = serializers.CharField()
    duplicate = serializers.BooleanField(help_text="пакет з цим package_id уже приймали")
    error_count = serializers.IntegerField()
    stats = serializers.DictField()


class WorkbookDiffLineSerializer(serializers.Serializer):
    """Рядок складу, що у файлі інакше, ніж у чинній версії: added, removed або changed (г або шт)."""

    type = serializers.CharField()
    name = serializers.CharField()
    unit = serializers.CharField()
    before = serializers.DecimalField(max_digits=14, decimal_places=3, allow_null=True)
    after = serializers.DecimalField(max_digits=14, decimal_places=3, allow_null=True)
    change = serializers.ChoiceField(choices=["added", "removed", "changed"])


class WorkbookDiffSerializer(serializers.Serializer):
    """Калькуляція файлу, яка відрізняється від програми: нова рецептура або зміни складу й виходу."""

    recipe_id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    kind = serializers.CharField()
    from_1c = serializers.BooleanField()
    status = serializers.ChoiceField(choices=["new", "changed"])
    version = serializers.CharField()
    sheet = serializers.CharField()
    row = serializers.IntegerField()
    yield_before = serializers.DecimalField(max_digits=14, decimal_places=3, allow_null=True)
    yield_after = serializers.DecimalField(max_digits=14, decimal_places=3)
    lines = WorkbookDiffLineSerializer(many=True)


class WorkbookCompareSerializer(serializers.Serializer):
    """Порівняння файлу технолога з програмою: лічильники, відмінності й зауваження до файлу."""

    blocks = serializers.IntegerField()
    same = serializers.IntegerField()
    changed = serializers.IntegerField()
    new = serializers.IntegerField()
    recipes = WorkbookDiffSerializer(many=True)
    warnings = serializers.ListField(child=serializers.CharField())

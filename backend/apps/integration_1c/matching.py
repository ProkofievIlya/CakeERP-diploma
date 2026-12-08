"""Зіставлення назв сировини з різних джерел із номенклатурою 1С.

Рядок рецептури посилається на запис сировини (FK), а не на назву, тож назва — лише підпис. Назви з файлу
технолога (xlsx) застарілі, актуальні — у 1С. Порядок зіставлення ТМЦ з 1С:

1. GUID 1С (`Ingredient.external_id`) — точний збіг;
2. підтверджений синонім (`IngredientAlias.alias_key` = нормалізована назва);
3. точна назва без урахування регістру;
4. нечіткий пошук — лише підказка: прив'язує технолог на екрані «Зіставлення з 1С» (`link`).

Після прив'язки рядки рецептур, ціни й синоніми переходять на запис з 1С, а запис з xlsx позначається
видаленим (м'яко) — назва з 1С одразу видна в усіх рецептурах.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from django.db import transaction
from django.utils.translation import gettext as _

from apps.catalog.models import Ingredient, IngredientAlias, Price
from apps.core.audit import log
from apps.core.exceptions import DomainError
from apps.core.models import User
from apps.recipes.models import Recipe, RecipeAlias, RecipeLine

_SPACES = re.compile(r"\s+")
_PUNCT = re.compile(r"[\"'«»“”„`.,;:!?()\[\]{}*_/\\|+-]+")
# Ukrainian and Russian spellings of the same letters (the technologist's files mix both)
_FOLD = str.maketrans({"ё": "е", "ї": "і", "є": "е", "ы": "и", "э": "е", "ъ": "", "'": "", "’": "", "ʼ": ""})
MIN_SCORE = 0.45
MAX_CANDIDATES = 5
SURE_SCORE = 0.9  # a suggestion this close is pre-selected for bulk linking (the technologist still confirms)

# Old (Russian) words of the technologist's files and common abbreviations → the words 1C uses now.
# Only for comparing names: alias keys (normalize) keep the spelling as it is.
WORDS = {
    "мука": "борошно", "сахар": "цукор", "сахарная": "цукрова", "сахарный": "цукровий", "яйцо": "яйце",
    "яйца": "яйце", "яичный": "яєчний", "яичная": "яєчна", "белок": "білок", "желток": "жовток",
    "масло": "масло", "сливочное": "вершкове", "растительное": "рослинна", "подсолнечное": "соняшникова",
    "сливки": "вершки", "молоко": "молоко", "сгущенное": "згущене", "сгущенка": "згущене", "сгущ": "згущене",
    "вареное": "варене", "уваренное": "уварене", "творог": "сир", "творожная": "сирна", "творожный": "сирний",
    "сыр": "сир", "сметана": "сметана", "кефир": "кефір", "орех": "горіх", "орехи": "горіхи",
    "грецкий": "волоський", "миндаль": "мигдаль", "арахис": "арахіс", "фундук": "фундук",
    "разрыхлитель": "розпушувач", "соль": "сіль", "крахмал": "крохмаль", "картофельный": "картопляний",
    "кукурузный": "кукурудзяний", "дрожжи": "дріжджі", "прессованные": "пресовані", "сухие": "сухі",
    "ванилин": "ванілін", "корица": "кориця", "изюм": "родзинки", "мак": "мак", "кокосовая": "кокосова",
    "стружка": "стружка", "глазурь": "глазур", "кондитерская": "кондитерська", "кондитерский": "кондитерський",
    "краситель": "барвник", "пищевой": "харчовий", "ароматизатор": "ароматизатор", "лимонная": "лимонна",
    "кислота": "кислота", "сорбиновая": "сорбінова", "желатин": "желатин", "вода": "вода", "питьевая": "питна",
    "пшеничная": "пшеничне", "пшеничный": "пшеничний", "ржаная": "житнє", "белый": "білий", "белая": "біла",
    "черный": "чорний", "темный": "темний", "молочный": "молочний", "горький": "гіркий", "шоколад": "шоколад",
    "какао": "какао", "порошок": "порошок", "пудра": "пудра", "сода": "сода", "пищевая": "харчова",
    "повидло": "повидло", "джем": "джем", "начинка": "начинка", "вишня": "вишня", "замороженная": "заморожена",
    "клубника": "полуниця", "малина": "малина", "смородина": "смородина", "черника": "чорниця",
    "яблоко": "яблуко", "яблочный": "яблучний", "сок": "сік", "лимон": "лимон", "апельсин": "апельсин",
    "цукаты": "цукати", "мед": "мед", "патока": "патока", "сироп": "сироп", "маргарин": "маргарин",
    "жир": "жир", "пальмовое": "пальмова", "сливок": "вершків", "смесь": "суміш", "стабилизатор": "стабілізатор",
    "загуститель": "загусник", "эмульгатор": "емульгатор", "кристаллический": "кристалічний",
    "кристал": "кристалічний", "высший": "вищий", "высшего": "вищого", "сорта": "гатунку", "сорт": "гатунок",
    "коробка": "коробка", "пленка": "плівка", "плёнка": "плівка", "этикетка": "етикетка", "лента": "стрічка",
    "подложка": "підкладка", "контейнер": "контейнер", "крышка": "кришка", "пакет": "пакет", "упаковка": "упаковка",
    "торта": "торта", "тортов": "тортів", "пирожное": "тістечко", "печенье": "печиво", "бисквит": "бісквіт",
    "крем": "крем", "заварной": "заварний", "корж": "корж", "тесто": "тісто", "песочное": "пісочне",
    "слоеное": "листкове", "семечки": "насіння", "кунжут": "кунжут", "куриные": "куряче",
    "куриное": "куряче", "куриный": "курячий", "цельное": "незбиране", "сухое": "сухе", "обезжиренное": "знежирене",
}  # fmt: skip
ABBREVIATIONS = {
    "в/г": "вищого гатунку", "в/с": "вищого гатунку", "в г": "вищого гатунку", "в с": "вищого гатунку",
    "1/с": "першого гатунку", "1/г": "першого гатунку", "раст": "рослинна", "сгущ": "згущене",
}  # fmt: skip
_ABBR = re.compile(r"(?<![\w/])(" + "|".join(re.escape(k) for k in ABBREVIATIONS if "/" in k) + r")(?![\w/])")


def normalize(name: str) -> str:
    """Ключ синоніма: нижній регістр, без розділових знаків і зайвих пробілів, однакові літери укр./рос."""
    s = name.lower().translate(_FOLD)
    s = _PUNCT.sub(" ", s)
    return _SPACES.sub(" ", s).strip()[:255]


_WORDS = {normalize(k): normalize(v) for k, v in {**WORDS, **ABBREVIATIONS}.items() if "/" not in k}


def canonical(name: str) -> str:
    """Назва для порівняння: розкриті скорочення («в/г» → «вищого гатунку») і старі російські слова файлу
    технолога, замінені на українські слова 1С («мука» → «борошно»). Ключ синоніма не змінюється."""
    s = _ABBR.sub(lambda m: f" {ABBREVIATIONS[m.group(1).lower()]} ", name.lower())
    words = normalize(s).split()
    return " ".join(_WORDS.get(w, w) for w in words)


def similarity(a: str, b: str) -> float:
    """Схожість назв 0…1: максимум з посимвольної схожості й частки спільних слів (порядок слів не важить).

    Назви порівнюються в канонічному вигляді (canonical): «Мука пшеничная в/с» ≈ «Борошно пшеничне вищого
    гатунку».
    """
    return max(_score(normalize(a), normalize(b)), _score(canonical(a), canonical(b)))


def _score(ka: str, kb: str) -> float:
    if not ka or not kb:
        return 0.0
    seq = SequenceMatcher(None, ka, kb).ratio()
    ta, tb = set(ka.split()), set(kb.split())
    tokens = len(ta & tb) / max(len(ta), len(tb))
    sorted_seq = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    return round(max(seq, tokens, sorted_seq), 3)


@dataclass(frozen=True)
class Candidate[T: (Ingredient, Recipe)]:
    ingredient: T  # an Ingredient, or a Recipe when recipes are matched
    score: float


def candidates[T: (Ingredient, Recipe)](name: str, pool: list[T], limit: int = MAX_CANDIDATES) -> list[Candidate[T]]:
    """Найсхожіші записи з 1С для назви (від найкращого), не нижче MIN_SCORE."""
    scored = [Candidate(ing, similarity(name, ing.name)) for ing in pool]
    scored = [c for c in scored if c.score >= MIN_SCORE]
    scored.sort(key=lambda c: (-c.score, c.ingredient.name))
    return scored[:limit]


def find_by_alias(name: str) -> Ingredient | None:
    """Запис за підтвердженим синонімом назви (крок 2 зіставлення)."""
    alias = (
        IngredientAlias.objects.select_related("ingredient")
        .filter(alias_key=normalize(name), confirmed=True, ingredient__deleted_at__isnull=True)
        .first()
    )
    return alias.ingredient if alias else None


def remember_alias(ingredient: Ingredient, name: str, source: str, *, confirmed: bool) -> None:
    """Зберігає синонім назви; підтверджений синонім ніколи не перезаписується непідтвердженим."""
    key = normalize(name)
    if not key:
        return
    alias = IngredientAlias.objects.filter(alias_key=key).first()
    if alias is None:
        IngredientAlias.objects.create(
            ingredient=ingredient, alias_key=key, name=name[:255], source=source, confirmed=confirmed
        )
    elif confirmed or not alias.confirmed:
        alias.ingredient, alias.confirmed = ingredient, confirmed or alias.confirmed
        alias.save(update_fields=["ingredient", "confirmed"])


@transaction.atomic
def link(source: Ingredient, target: Ingredient, user: User) -> Ingredient:
    """Прив'язує запис без GUID (з xlsx або створений вручну) до запису з 1С.

    Рядки рецептур (усіх версій: це той самий матеріал, змінюється лише підпис), ціни й синоніми переходять
    на запис з 1С; назва джерела стає підтвердженим синонімом; запис-джерело м'яко видаляється.
    """
    source = Ingredient.objects.select_for_update().get(pk=source.pk)
    target = Ingredient.objects.select_for_update().get(pk=target.pk)
    if source.pk == target.pk:
        raise DomainError(_("Оберіть інший запис: не можна прив'язати запис до самого себе."))
    if source.external_id:
        raise DomainError(_("«{name}» уже прив'язано до 1С.").format(name=source.name))
    if not target.external_id:
        raise DomainError(_("Прив'язувати можна лише до запису з 1С."))
    if source.kind != target.kind:
        raise DomainError(
            _("Вид не збігається: «{source}» — {a}, «{target}» — {b}.").format(
                source=source.name, target=target.name, a=source.get_kind_display(), b=target.get_kind_display()
            )
        )
    lines = RecipeLine.objects.filter(ingredient=source).update(ingredient=target)
    prices = Price.objects.filter(ingredient=source).update(ingredient=target)
    IngredientAlias.objects.filter(ingredient=source).update(ingredient=target, confirmed=True)
    remember_alias(target, source.name, "MANUAL", confirmed=True)
    for f in ("protein", "fat", "carbs", "fiber", "shelf_life_days"):
        if getattr(target, f) is None and getattr(source, f) is not None:
            setattr(target, f, getattr(source, f))
    if not target.allergens and source.allergens:
        target.allergens, target.allergens_verified = source.allergens, source.allergens_verified
    target.save()
    source.soft_delete()
    log(
        user, target, "link_1c", before={"id": source.pk, "name": source.name}, after={"lines": lines, "prices": prices}
    )
    return target


def remember_recipe_alias(recipe: Recipe, name: str, source: str, *, confirmed: bool) -> None:
    """Синонім назви рецептури (стара назва з 1С, заголовок блоку з xlsx); підтверджений не перезаписується."""
    key = normalize(name)
    if not key:
        return
    alias = RecipeAlias.objects.filter(alias_key=key).first()
    if alias is None:
        RecipeAlias.objects.create(recipe=recipe, alias_key=key, name=name[:255], source=source, confirmed=confirmed)
    elif confirmed or not alias.confirmed:
        alias.recipe, alias.confirmed = recipe, confirmed or alias.confirmed
        alias.save(update_fields=["recipe", "confirmed"])


def find_recipe(name: str) -> Recipe | None:
    """Виробнича рецептура з 1С за назвою з файлу технолога: підтверджений синонім, далі однакова назва
    з точністю до регістру, розділових знаків і укр./рос. літер."""
    key = normalize(name)
    if not key:
        return None
    alias = (
        RecipeAlias.objects.select_related("recipe")
        .filter(alias_key=key, confirmed=True, recipe__deleted_at__isnull=True)
        .first()
    )
    if alias is not None:
        return alias.recipe
    alias = (
        RecipeAlias.objects.select_related("recipe")
        .filter(alias_key=key, recipe__deleted_at__isnull=True, recipe__scope="PRODUCTION")
        .exclude(recipe__external_id="")
        .first()
    )
    if alias is not None:
        return alias.recipe
    return Recipe.objects.filter(name__iexact=name.strip(), scope="PRODUCTION").exclude(external_id="").first()


def rename_recipe(recipe: Recipe, name: str) -> bool:
    """Назва з 1С — головна: стара назва стає підтвердженим синонімом. True — назву змінено."""
    if not name or recipe.name == name:
        return False
    remember_recipe_alias(recipe, recipe.name, "1C", confirmed=True)
    remember_recipe_alias(recipe, name, "1C", confirmed=True)
    recipe.name = name
    recipe.save(update_fields=["name", "updated_at"])
    return True


@transaction.atomic
def link_recipe(source: Recipe, target: Recipe, user: User) -> Recipe:
    """Прив'язує рецептуру з файлу технолога до рецептури з 1С.

    Рядки чернеток і версій на погодженні, де вона входить як НФ, переходять на рецептуру з 1С (затверджені версії
    незмінні); назва джерела стає підтвердженим синонімом; рецептура-джерело м'яко видаляється (її версії
    зберігаються в архіві).
    """
    source = Recipe.objects.select_for_update().get(pk=source.pk)
    target = Recipe.objects.select_for_update().get(pk=target.pk)
    if source.pk == target.pk:
        raise DomainError(_("Оберіть інший запис: не можна прив'язати запис до самого себе."))
    if source.external_id:
        raise DomainError(_("«{name}» уже прив'язано до 1С.").format(name=source.name))
    if not target.external_id:
        raise DomainError(_("Прив'язувати можна лише до запису з 1С."))
    if source.scope != "PRODUCTION" or target.scope != "PRODUCTION":
        raise DomainError(_("Прив'язувати можна лише виробничі рецептури."))
    lines = RecipeLine.objects.filter(semi=source, version__status__in=("DRAFT", "PENDING")).exclude(
        version__recipe=target
    )
    moved = lines.update(semi=target)
    RecipeAlias.objects.filter(recipe=source).update(recipe=target, confirmed=True)
    remember_recipe_alias(target, source.name, "MANUAL", confirmed=True)
    if moved and target.kind != "SEMI":
        target.kind = "SEMI"
        target.save(update_fields=["kind", "updated_at"])
    source.soft_delete()
    log(user, target, "link_1c", before={"id": source.pk, "name": source.name}, after={"lines": moved})
    return target


class Pool[T: (Ingredient, Recipe)]:
    """Записи з 1С одного виду з індексом за початками слів: нечіткий пошук порівнює назву лише з записами,
    що мають хоч одне спільне слово (перші 4 літери), а не з усім довідником."""

    def __init__(self, items: list[T]) -> None:
        self.items: dict[int, T] = {i.pk: i for i in items}
        self.stems: dict[str, set[int]] = {}
        for ing in items:
            for stem in _stems(ing.name):
                self.stems.setdefault(stem, set()).add(ing.pk)

    def candidates(self, name: str, limit: int = MAX_CANDIDATES) -> list[Candidate[T]]:
        ids: set[int] = set()
        for stem in _stems(name):
            ids |= self.stems.get(stem, set())
        return candidates(name, [self.items[i] for i in ids], limit)


def _stems(name: str) -> set[str]:
    words = normalize(name).split() + canonical(name).split()
    return {w[:4] for w in words if len(w) >= 3}

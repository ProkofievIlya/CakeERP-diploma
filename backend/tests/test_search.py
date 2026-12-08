"""Пошук `?search=` у списках: синоніми знаходяться без дублікатів і без корельованого EXISTS (навантаження)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.catalog.models import IngredientAlias
from apps.recipes.models import RecipeAlias

from .factories import IngredientFactory, RecipeFactory

pytestmark = pytest.mark.django_db


def test_recipe_search_by_name_code_and_aliases_without_duplicates(make_client):
    cake = RecipeFactory(name="Торт «Прага»", code="T-01", kind="PRODUCT")
    RecipeAlias.objects.create(recipe=cake, alias_key="торт прага старий", name="Торт Прага старий")
    RecipeAlias.objects.create(recipe=cake, alias_key="прага 1с", name="Прага 1С")
    RecipeFactory(name="Еклер", code="E-01", kind="PRODUCT")
    c = make_client("TECHNOLOGIST")

    def ids(q: str) -> list[int]:
        return [r["id"] for r in c.get("/api/recipes/", {"search": q}).data["results"]]

    assert ids("Прага") == [cake.pk]  # the name and both aliases match: one row
    assert ids("старий") == [cake.pk]  # only an alias
    assert ids("T-01") == [cake.pk]
    assert ids("Торт старий") == [cake.pk]  # every word must be found, in any of the fields
    assert ids("Еклер старий") == []
    with CaptureQueriesContext(connection) as ctx:
        assert c.get("/api/recipes/", {"search": "Прага"}).data["count"] == 1
    sql = " ".join(q["sql"] for q in ctx.captured_queries if "recipes_recipealias" in q["sql"])
    assert sql and "EXISTS" not in sql.upper()  # a correlated EXISTS made the search seconds-long under load


def test_ingredient_search_by_alias(make_client):
    flour = IngredientFactory(name="Борошно пшеничне в/г")
    IngredientAlias.objects.create(ingredient=flour, alias_key="мука пшеничная", name="Мука пшеничная")
    IngredientFactory(name="Цукор")
    found = make_client("TECHNOLOGIST").get("/api/ingredients/", {"search": "Мука"}).data["results"]
    assert [i["id"] for i in found] == [flour.pk]

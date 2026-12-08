from datetime import date
from decimal import Decimal

import factory

from apps.catalog.models import Category, Ingredient, Price
from apps.core.models import User
from apps.recipes.models import Recipe, RecipeLine, RecipeVersion


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"user{n}")
    role = "ADMIN"
    password = factory.django.Password("pass12345")


class CategoryFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Category
        django_get_or_create = ("name",)

    name = "Сировина"


class IngredientFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Ingredient

    name = factory.Sequence(lambda n: f"Сировина {n}")
    unit = "kg"


class PriceFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Price

    ingredient = factory.SubFactory(IngredientFactory)
    date = date(2026, 12, 1)
    price = Decimal("40.00")
    supplier = factory.Sequence(lambda n: f"Постачальник {n}")


class RecipeFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Recipe

    name = factory.Sequence(lambda n: f"Рецептура {n}")
    kind = "SEMI"
    scope = "PRODUCTION"
    status = "ACTIVE"


class VersionFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = RecipeVersion

    recipe = factory.SubFactory(RecipeFactory)
    no = factory.Sequence(lambda n: n + 1)
    status = "DRAFT"
    yield_g = Decimal("1000")


class LineFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = RecipeLine

    version = factory.SubFactory(VersionFactory)
    pos = 1
    type = "RAW"
    ingredient = factory.SubFactory(IngredientFactory)
    qty = Decimal("1000")


def priced_semi(price="40.00", qty="1000", yield_g="1000", status="APPROVED", **recipe_kw) -> Recipe:
    """A semi with one priced raw line and one version."""
    ing = PriceFactory(price=Decimal(price)).ingredient
    v = VersionFactory(recipe=RecipeFactory(**recipe_kw), no=1, status=status, yield_g=Decimal(yield_g))
    LineFactory(version=v, ingredient=ing, qty=Decimal(qty))
    return v.recipe

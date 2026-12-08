"""Обсяг даних для навантажувального тестування: сотні сировини й напівфабрикатів, тисяча виробів.

Обсяг близький до реального підприємства (~1250 калькуляцій у робочому файлі технолога). Назви починаються
з «Н-», тож тестові дані легко відрізнити й прибрати. Окремі облікові записи `loadtech001…` (технологи)
і `loadecon001…` (економісти) з паролем `load12345`: обмеження частоти запитів рахується на користувача,
тож віртуальні користувачі Locust не повинні ділити один обліковий запис.
Генератор детермінований (seed 42): кожен прогін навантаження працює з тим самим набором.
Команда ідемпотентна: другий запуск нічого не дублює.
"""

import random
from datetime import date
from decimal import Decimal as D
from typing import Any

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction

from apps.catalog.models import Ingredient, Price
from apps.core.models import User
from apps.recipes.models import Recipe, RecipeLine, RecipeVersion

PREFIX = "Н-"
PASSWORD = "load12345"  # noqa: S105 test stand only, like seed_demo


class Command(BaseCommand):
    help = "Дані для навантажувального тестування (docs/LOAD-TESTING.md)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--ingredients", type=int, default=400)
        parser.add_argument("--semis", type=int, default=150)
        parser.add_argument("--products", type=int, default=1000)
        parser.add_argument("--users", type=int, default=50, help="облікових записів кожної ролі")

    @transaction.atomic
    def handle(self, *args: Any, **o: Any) -> None:
        self._users(o["users"])
        if Recipe.objects.filter(name__startswith=PREFIX).exists():
            self.stdout.write("Дані для навантаження вже є")
            return
        rnd = random.Random(42)
        today = date.today()
        ings = Ingredient.objects.bulk_create(
            Ingredient(
                name=f"{PREFIX}сировина {i:04d}",
                unit="kg",
                protein=D(rnd.randint(0, 200)) / 10,
                fat=D(rnd.randint(0, 400)) / 10,
                carbs=D(rnd.randint(0, 900)) / 10,
                fiber=D(0),
            )
            for i in range(1, o["ingredients"] + 1)
        )
        Price.objects.bulk_create(
            Price(ingredient=i, date=today, supplier="Навантаження", price=D(rnd.randint(1000, 50000)) / 100)
            for i in ings
        )
        box = Ingredient.objects.create(name=f"{PREFIX}коробка", unit="pcs", kind="PACK")
        Price.objects.create(ingredient=box, date=today, supplier="Навантаження", price=D("12.00"))

        semis = self._recipes(rnd, "SEMI", "напівфабрикат", o["semis"])
        lines: list[RecipeLine] = []
        for v in RecipeVersion.objects.filter(recipe__in=semis):
            for pos, ing in enumerate(rnd.sample(ings, rnd.randint(3, 6)), 1):
                lines.append(RecipeLine(version=v, pos=pos, type="RAW", ingredient=ing, qty=D(rnd.randint(50, 800))))
        products = self._recipes(rnd, "PRODUCT", "виріб", o["products"])
        for v in RecipeVersion.objects.filter(recipe__in=products):
            parts: list[tuple[str, Any]] = [("SEMI", s) for s in rnd.sample(semis, 2)]
            parts += [("RAW", i) for i in rnd.sample(ings, rnd.randint(1, 3))]
            for pos, (kind, ref) in enumerate(parts, 1):
                lines.append(
                    RecipeLine(
                        version=v,
                        pos=pos,
                        type=kind,
                        qty=D(rnd.randint(50, 500)),
                        ingredient=None if kind == "SEMI" else ref,
                        semi=ref if kind == "SEMI" else None,
                    )
                )
            lines.append(RecipeLine(version=v, pos=len(parts) + 1, type="PACK", ingredient=box, qty=D(1), unit="pcs"))
        RecipeLine.objects.bulk_create(lines, batch_size=2000)
        self.stdout.write(
            self.style.SUCCESS(f"Створено: сировини {len(ings)}, НФ {len(semis)}, виробів {len(products)}")
        )

    @staticmethod
    def _users(n: int) -> None:
        """Технологи й економісти для віртуальних користувачів; пароль хешується один раз на всіх."""
        password = make_password(PASSWORD)
        existing = set(User.objects.filter(username__startswith="load").values_list("username", flat=True))
        User.objects.bulk_create(
            User(username=f"{prefix}{i:03d}", password=password, role=role, first_name="Навантаження")
            for prefix, role in (("loadtech", "TECHNOLOGIST"), ("loadecon", "ECONOMIST"))
            for i in range(1, n + 1)
            if f"{prefix}{i:03d}" not in existing
        )

    @staticmethod
    def _recipes(rnd: random.Random, kind: str, title: str, n: int) -> list[Recipe]:
        """Рецептури з однією затвердженою версією; склад додається окремо."""
        extra: dict[str, Any] = (
            {"pcs_per_batch": D(1), "overhead_pct": D(15), "markup_pct": D(60)} if kind == "PRODUCT" else {}
        )
        recipes = Recipe.objects.bulk_create(
            Recipe(name=f"{PREFIX}{title} {i:04d}", kind=kind, **extra) for i in range(1, n + 1)
        )
        RecipeVersion.objects.bulk_create(
            RecipeVersion(recipe=r, no=1, status="APPROVED", yield_g=D(rnd.randint(500, 3000))) for r in recipes
        )
        return recipes

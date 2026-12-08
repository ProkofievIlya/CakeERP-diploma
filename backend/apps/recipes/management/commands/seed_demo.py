"""Демодані: користувач для кожної ролі (пароль = логін + '12345') і еталонний торт з docs/calc-rules.md."""

from datetime import date, timedelta
from decimal import Decimal as D
from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.catalog.models import Ingredient, Price
from apps.core.models import User
from apps.core.rbac import ROLES
from apps.recipes.models import MonthlyOutput, Recipe, RecipeLine, RecipeVersion

# fictional employees: a profile for each demo login (filled once, the user's own edits are kept)
DEMO_PEOPLE = {
    "ADMIN": ("Мельник", "Андрій", "Олегович", "Системний адміністратор"),
    "HEAD_TECHNOLOGIST": ("Бондаренко", "Ірина", "Василівна", "Головний технолог"),
    "TECHNOLOGIST": ("Ткаченко", "Оксана", "Миколаївна", "Технолог кондитерського цеху"),
    "ECONOMIST": ("Кравченко", "Дмитро", "Іванович", "Економіст з калькуляції"),
    "PRODUCTION": ("Олійник", "Сергій", "Петрович", "Майстер виробництва"),
    "VIEWER": ("Лисенко", "Марія", "Андріївна", "Менеджер з якості"),
}


class Command(BaseCommand):
    help = "Демо-дані: користувачі всіх ролей і еталонний торт"

    @transaction.atomic
    def handle(self, *args: Any, **o: Any) -> None:
        for role in ROLES:
            login = role.lower()
            if not User.objects.filter(username=login).exists():
                User.objects.create_user(
                    login,
                    password=f"{login}12345",
                    role=role,
                    is_staff=role == "ADMIN",
                    is_superuser=role == "ADMIN",
                )
            last, first, middle, position = DEMO_PEOPLE[role]
            User.objects.filter(username=login, last_name="").update(
                last_name=last,
                first_name=first,
                patronymic=middle,
                position=position,
                email=f"{login}@example.com",
            )
        if Recipe.objects.filter(name="Торт «Еталон»").exists():
            self.stdout.write("Демо-рецептури вже є")
            return
        sup = "Демо-постачальник"

        def ing(name: str, unit: str, price: str | int, old: str | None = None, **kw: Any) -> Ingredient:
            i = Ingredient.objects.create(name=name, unit=unit, **kw)
            if old is not None:
                # a month-old price: the analytics page explains why the cost has changed since then
                Price.objects.create(ingredient=i, date=date.today() - timedelta(30), supplier=sup, price=D(old))
            Price.objects.create(ingredient=i, date=date.today(), supplier=sup, price=D(price))
            return i

        eggs = ing(
            "Яйце куряче",
            "pcs",
            "6.00",
            "5.40",
            unit_mass_g=D(60),
            waste_pct=D(12),
            allergens=["EGGS"],
            protein=D("12.7"),
            fat=D("11.5"),
            carbs=D("0.7"),
            fiber=D(0),
        )
        sugar = ing("Цукор-пісок", "kg", "40.00", "36.00", protein=D(0), fat=D(0), carbs=D("99.8"), fiber=D(0))
        flour = ing(
            "Борошно пшеничне в/г",
            "kg",
            "30.00",
            "30.00",
            allergens=["GLUTEN"],
            protein=D("10.3"),
            fat=D("1.1"),
            carbs=D("70.6"),
            fiber=D("3.5"),
        )
        box = ing("Коробка для торта", "pcs", "12.00", kind="PACK")

        def recipe(name: str, kind: str, yield_g: int, lines: list[tuple[str, Any, int, str]], **kw: Any) -> Recipe:
            r = Recipe.objects.create(name=name, kind=kind, **kw)
            v = RecipeVersion.objects.create(recipe=r, no=1, status="APPROVED", yield_g=D(yield_g))
            for pos, (t, ref, qty, unit) in enumerate(lines, 1):
                RecipeLine.objects.create(
                    version=v,
                    pos=pos,
                    type=t,
                    qty=D(qty),
                    unit=unit,
                    ingredient=None if t == "SEMI" else ref,
                    semi=ref if t == "SEMI" else None,
                )
            return r

        biscuit = recipe(
            "Бісквіт основний",
            "SEMI",
            1500,
            [("RAW", eggs, 1000, "g"), ("RAW", sugar, 500, "g"), ("RAW", flour, 500, "g")],
        )
        cream = Recipe.objects.create(name="Крем вершковий", kind="SEMI", manual_cost_per_kg=D(200))
        RecipeVersion.objects.create(recipe=cream, no=1, status="APPROVED", yield_g=D(1000))
        # other suppliers with older purchases (the cost keeps today's price): the «Постачальники» tab compares them
        for item, name, rows in [
            (flour, "Млин «Колос»", [(40, "29.00"), (12, "28.50")]),
            (sugar, "Цукрова компанія", [(7, "38.00")]),
            (eggs, "Ферма «Світанок»", [(45, "5.90"), (5, "6.30")]),
        ]:
            for days, price in rows:
                on = date.today() - timedelta(days)
                Price.objects.create(ingredient=item, date=on, supplier=name, price=D(price))
        cake = recipe(
            "Торт «Еталон»",
            "PRODUCT",
            700,
            [("SEMI", biscuit, 400, "g"), ("SEMI", cream, 300, "g"), ("PACK", box, 1, "pcs")],
            pcs_per_batch=D(1),
            shelf_life_hours=72,
            overhead_pct=D(15),
            markup_pct=D(60),
            actual_price=D("199.00"),
        )
        # output for the last three months (the 1C register «Производство»): money per month in the analytics
        month = date.today().replace(day=1)
        for qty in ("280", "310", "295"):
            month = (month - timedelta(1)).replace(day=1)
            MonthlyOutput.objects.create(recipe=cake, month=month, qty=D(qty), unit="kg")
        self.stdout.write(self.style.SUCCESS("Демо-дані створено. Вхід: admin / admin12345"))

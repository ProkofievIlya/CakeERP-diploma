"""Перенесення довідкових даних з бази CakeLab (SQLite) у CakeERP.

Файл CakeLab відкривається ЛИШЕ НА ЧИТАННЯ й ніколи не змінюється.
    python manage.py import_cakelab --db path/to/cakelab.db [--anonymize] [--no-lab] [--dry-run]
"""

import random
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils.dateparse import parse_date

from apps.analytics.events import emit, price_row
from apps.catalog.domain import ALLERGENS
from apps.catalog.models import Category, Ingredient, IngredientAlias, Price
from apps.recipes.models import Recipe, RecipeLine, RecipeVersion, TrialBake

UNITS = {"kg", "g", "l", "ml", "pcs", "m"}


def dec(v: Any) -> Decimal | None:
    if v in (None, ""):
        return None
    return Decimal(str(v).replace(",", "."))


def req_dec(v: Any) -> Decimal:
    """Як dec(), для стовпця, що в CakeLab NOT NULL."""
    d = dec(v)
    if d is None:
        raise CommandError(f"Порожнє обов’язкове число: {v!r}")
    return d


def req_date(v: Any) -> date:
    """Дата з ISO-стовпця дати/часу CakeLab (береться лише частина з датою)."""
    d = parse_date(str(v or "")[:10])
    if d is None:
        raise CommandError(f"Некоректна дата: {v!r}")
    return d


def split(v: Any) -> list[str]:
    return [x for x in str(v or "").split(",") if x]


def allergen_codes(v: Any, dropped: set[str]) -> list[str]:
    """Коди алергенів зі стовпця CakeLab: лише ті, що є в довіднику (як перевіряє API), невідомі — у `dropped`."""
    codes = split(v)
    dropped.update(c for c in codes if c not in ALLERGENS)
    return sorted({c for c in codes if c in ALLERGENS})


class DryRun(Exception):
    pass


class Command(BaseCommand):
    help = "Переносить довідники та рецептури з бази CakeLab (лише читання)"

    def add_arguments(self, p: CommandParser) -> None:
        p.add_argument("--db", required=True, help="шлях до cakelab.db")
        p.add_argument(
            "--anonymize",
            action="store_true",
            help="знеособити: постачальники → «Постачальник N», ціни × випадковий коефіцієнт 0,8–1,2, без документів",
        )
        p.add_argument("--no-lab", action="store_true", help="не переносити лабораторні рецептури")
        p.add_argument("--force", action="store_true", help="дозволити імпорт у непорожню базу")
        p.add_argument("--dry-run", action="store_true", help="усе порахувати й відкотити")
        p.add_argument("--seed", type=int, default=42, help="seed для знеособлення")

    def handle(self, *args: Any, **o: Any) -> None:
        path = Path(o["db"])
        if not path.is_file():
            raise CommandError(f"Файл не знайдено: {path}")
        if Recipe.all_objects.exists() and not o["force"]:
            raise CommandError("У базі вже є рецептури. Повторний імпорт — лише з --force.")
        src = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        self.rnd = random.Random(o["seed"])
        self.o = o
        try:
            with transaction.atomic():
                stats = self._import(src)
                if o["dry_run"]:
                    raise DryRun
        except DryRun:
            self.stdout.write(self.style.WARNING("Пробний прогін: зміни відкочено."))
        finally:
            src.close()
        for k, v in stats.items():
            self.stdout.write(f"{k}: {v}")

    def _factor(self) -> Decimal:
        return Decimal(str(round(self.rnd.uniform(0.8, 1.2), 4))) if self.o["anonymize"] else Decimal(1)

    def _import(self, src: sqlite3.Connection) -> dict[str, int]:
        anon = self.o["anonymize"]
        rows = lambda sql: src.execute(sql).fetchall()  # noqa: E731
        stats: dict[str, int] = {}
        unknown_allergens: set[str] = set()

        sup: dict[int, str] = {}
        for i, s in enumerate(rows("SELECT id, name FROM suppliers ORDER BY id"), 1):
            sup[s["id"]] = f"Постачальник {i}" if anon else (s["name"] or "")[:255]
        stats["Постачальники"] = len(sup)

        cats: dict[str, Category] = {}

        def cat(name: str | None) -> Category | None:
            name = (name or "").strip()
            if not name:
                return None
            if name not in cats:
                cats[name], _ = Category.objects.get_or_create(name=name)
            return cats[name]

        ing, factor = {}, {}
        for r in rows("SELECT * FROM ingredients WHERE deleted_at IS NULL ORDER BY id"):
            ing[r["id"]] = Ingredient.objects.create(
                name=r["name"],
                kind="PACK" if r["kind"] == "PACK" else "RAW",
                unit=r["unit"] if r["unit"] in UNITS else "kg",
                unit_mass_g=dec(r["unit_mass_g"]),
                waste_pct=dec(r["waste_pct"]) or Decimal(0),
                category=cat(r["category"]),
                protein=dec(r["protein"]),
                fat=dec(r["fat"]),
                carbs=dec(r["carbs"]),
                fiber=dec(r["fiber"]),
                allergens=allergen_codes(r["allergens"], unknown_allergens),
                allergens_verified=bool(r["allergens_verified"]),
                storage=r["storage"] or "",
                external_id=r["external_id"] or "",
                needs_review=bool(r["needs_review"]),
                note="" if anon else (r["note"] or ""),
            )
            factor[r["id"]] = self._factor()
        stats["Сировина та упаковка"] = len(ing)

        aliases = [
            IngredientAlias(
                ingredient=ing[r["ingredient_id"]], alias_key=r["alias_key"], confirmed=bool(r["confirmed"])
            )
            for r in rows("SELECT * FROM ingredient_aliases")
            if r["ingredient_id"] in ing
        ]
        IngredientAlias.objects.bulk_create(aliases, ignore_conflicts=True)
        stats["Синоніми"] = len(aliases)

        prices = [
            Price(
                ingredient=ing[r["ingredient_id"]],
                date=req_date(r["date"]),
                supplier=sup.get(r["supplier_id"], ""),
                price=(req_dec(r["price"]) * factor[r["ingredient_id"]]).quantize(Decimal("0.0001")),
                source="IMPORT",
                doc="" if anon else (r["doc"] or ""),
            )
            for r in rows("SELECT * FROM prices WHERE deleted_at IS NULL")
            if r["ingredient_id"] in ing and r["date"]
        ]
        Price.objects.bulk_create(prices, batch_size=1000)
        emit("prices", [price_row(p) for p in prices])  # bulk_create sends no post_save signal
        stats["Ціни"] = len(prices)

        recipes_sql = "SELECT * FROM recipes WHERE deleted_at IS NULL ORDER BY id"
        if self.o["no_lab"]:
            recipes_sql = "SELECT * FROM recipes WHERE deleted_at IS NULL AND scope = 'PRODUCTION' ORDER BY id"
        rec = {}
        recipe_rows = rows(recipes_sql)
        for r in recipe_rows:
            price = dec(r["actual_price"])
            rec[r["id"]] = Recipe.objects.create(
                kind=r["kind"],
                scope=r["scope"],
                status=r["status"],
                name=r["name"],
                code=r["code"] or "",
                category=cat(r["category"]),
                piece_mass_g=dec(r["piece_mass_g"]),
                pcs_per_batch=dec(r["pcs_per_batch"]),
                overhead_pct=dec(r["overhead_pct"]),
                markup_pct=dec(r["markup_pct"]),
                actual_price=(price * self._factor()).quantize(Decimal("0.01")) if price is not None else None,
                may_contain=allergen_codes(r["may_contain"], unknown_allergens),
                storage=" ".join(filter(None, [r["storage"], r["shelf_life"]])),
                manual_cost_per_kg=dec(r["manual_cost_per_kg"]),
                variant_group=r["variant_group"],
                variant_label=r["variant_label"] or "",
                origin="" if anon else (r["origin"] or ""),
            )
        for r in recipe_rows:
            if r["source_recipe_id"] in rec:
                rec[r["id"]].source_recipe = rec[r["source_recipe_id"]]
                rec[r["id"]].save(update_fields=["source_recipe"])
        stats["Рецептури"] = len(rec)

        ver, lines, skipped = {}, [], 0
        for r in rows("SELECT * FROM recipe_versions ORDER BY recipe_id, no"):
            if r["recipe_id"] not in rec:
                continue
            ver[r["id"]] = RecipeVersion.objects.create(
                recipe=rec[r["recipe_id"]],
                no=r["no"],
                status=r["status"],
                yield_g=dec(r["yield_g"]) or Decimal(0),
                process=r["process"] or "",
                comment=r["comment"] or "",
            )
        for r in rows("SELECT * FROM recipe_lines ORDER BY version_id, pos"):
            if r["version_id"] not in ver:
                continue
            ingr, semi = ing.get(r["ingredient_id"]), rec.get(r["semi_id"])
            if (r["type"] == "SEMI" and semi is None) or (r["type"] != "SEMI" and ingr is None):
                skipped += 1
                continue
            lines.append(
                RecipeLine(
                    version=ver[r["version_id"]],
                    pos=r["pos"],
                    type=r["type"],
                    ingredient=ingr,
                    semi=semi,
                    qty=req_dec(r["qty"]),
                    unit=r["unit"] if r["unit"] in ("g", "pcs") else "g",
                    waste_pct=dec(r["waste_pct"]),
                )
            )
        RecipeLine.objects.bulk_create(lines, batch_size=2000)
        stats["Версії"] = len(ver)
        stats["Рядки складу"] = len(lines)
        stats["Рядки пропущено (посилання на видалене)"] = skipped

        bakes = [
            TrialBake(
                recipe=rec[r["recipe_id"]],
                date=req_date(r["date"]),
                batch_g=dec(r["batch_g"]),
                expected_yield_g=dec(r["expected_yield_g"]),
                actual_yield_g=dec(r["actual_yield_g"]),
                taste=r["taste"],
                look=r["look"],
                texture=r["texture"],
                aroma=r["aroma"],
                comments=r["comments"] or "",
                decision=r["decision"] or "",
            )
            for r in rows("SELECT * FROM trial_bakes")
            if r["recipe_id"] in rec and r["date"]
        ]
        TrialBake.objects.bulk_create(bakes)
        stats["Пробні випічки"] = len(bakes)
        if unknown_allergens:
            stats["Невідомі коди алергенів (пропущено)"] = len(unknown_allergens)
            self.stderr.write("Невідомі коди алергенів: " + ", ".join(sorted(unknown_allergens)))
        return stats

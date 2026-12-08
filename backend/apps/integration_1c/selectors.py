"""Читання для екрана «Зіставлення з 1С»: сировина й рецептури без GUID 1С і підказки з довідника 1С."""

from __future__ import annotations

from typing import Any

from django.db.models import Count, Q, QuerySet

from apps.catalog.models import Ingredient
from apps.recipes.models import Recipe

from .matching import Candidate, Pool


def unmatched(search: str = "") -> QuerySet[Ingredient]:
    """Записи без GUID 1С (з файлу технолога, CakeLab або створені вручну): спершу ті, що в рецептурах."""
    qs = Ingredient.objects.filter(external_id="").annotate(
        used_in=Count("recipe_lines__version__recipe", distinct=True)
    )
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(aliases__name__icontains=search)).distinct()
    return qs.order_by("-used_in", "name")


def _candidate(c: Candidate[Ingredient]) -> dict[str, Any]:
    ing = c.ingredient
    return {"id": ing.pk, "name": ing.name, "group_1c": ing.group_1c, "code_1c": ing.code_1c, "score": c.score}


def unmatched_recipes(search: str = "") -> QuerySet[Recipe]:
    """Виробничі рецептури з файлу технолога, яких немає в 1С за назвою: спершу ті, що входять в інші як НФ."""
    qs = Recipe.objects.filter(scope="PRODUCTION", external_id="", origin__startswith="xlsx").annotate(
        used_in=Count("used_in_lines__version__recipe", distinct=True)
    )
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(aliases__name__icontains=search)).distinct()
    return qs.order_by("-used_in", "name")


def recipes_with_candidates(page: list[Recipe]) -> list[dict[str, Any]]:
    """Рядки сторінки з підказками: до 5 найсхожіших виробничих рецептур з 1С."""
    pool = Pool(list(Recipe.objects.filter(scope="PRODUCTION").exclude(external_id="").only("id", "name", "kind")))
    return [
        {
            "id": rec.pk,
            "name": rec.name,
            "kind": rec.kind,
            "unit": "",
            "used_in": getattr(rec, "used_in", 0),
            "candidates": [
                {"id": c.ingredient.pk, "name": c.ingredient.name, "group_1c": str(c.ingredient.get_kind_display()),
                 "code_1c": "", "score": c.score}
                for c in pool.candidates(rec.name)
            ],
        }
        for rec in page
    ]  # fmt: skip


def with_candidates(page: list[Ingredient]) -> list[dict[str, Any]]:
    """Рядки сторінки з підказками (до 5 найсхожіших записів з 1С того самого виду)."""
    kinds = {i.kind for i in page}
    pools = {k: Pool(list(Ingredient.objects.filter(kind=k).exclude(external_id=""))) for k in kinds}
    return [
        {
            "id": ing.pk,
            "name": ing.name,
            "kind": ing.kind,
            "unit": ing.unit,
            "used_in": getattr(ing, "used_in", 0),
            "candidates": [_candidate(c) for c in pools[ing.kind].candidates(ing.name)],
        }
        for ing in page
    ]

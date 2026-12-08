"""Запис рецептур: життєвий цикл версій і правила складу.

Правила (docs/calc-rules.md, CakeLab): затверджена версія незмінна; виробнича рецептура не може
містити лабораторний НФ; без циклів у складі; версію з нульовим виходом або без рядків не можна подати.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar, cast

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.audit import log
from apps.core.cache import invalidate
from apps.core.exceptions import DomainError
from apps.core.models import AuditLog, User

from .calc import calc_recipe, find_cycle
from .models import Recipe, RecipeLine, RecipeVersion
from .selectors import DRAFTS_CACHE, DbResolver, draft_review, issue_text, version_input

BLOCKING_ISSUES = ("yield_invalid", "no_lines", "cycle")
F = TypeVar("F", bound=Callable[..., Any])


def _drafts_changed[F: Callable[..., Any]](fn: F) -> F:
    """Після зміни версії розбір чернеток рахується заново (зокрема коли сервіс змінює рядки масово, без сигналів)."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = fn(*args, **kwargs)
        transaction.on_commit(lambda: invalidate(DRAFTS_CACHE))
        return result

    return cast(F, wrapper)


def check_lines(recipe: Recipe, lines: list[dict[str, Any]]) -> None:
    for ln in lines:
        semi: Recipe | None = ln.get("semi")
        if semi is None:
            continue
        if recipe.scope == "PRODUCTION" and semi.scope == "LAB":
            raise DomainError(
                _("Виробнича рецептура не може містити лабораторний НФ «{semi}».").format(semi=semi.name), "lines"
            )
        if semi.id == recipe.id:
            raise DomainError(_("Рецептура не може містити саму себе."), "lines")
        cycle = find_cycle(recipe.id, semi.id, DbResolver(include_lab=True))
        if cycle:
            names = dict(Recipe.all_objects.filter(id__in=cycle).values_list("id", "name"))
            path = " → ".join(names.get(i, str(i)) for i in cycle)
            raise DomainError(_("Цикл у складі: {path}.").format(path=path), "lines")


def _replace_lines(version: RecipeVersion, lines: list[dict[str, Any]]) -> None:
    version.lines.all().delete()
    RecipeLine.objects.bulk_create(
        RecipeLine(version=version, **{**ln, "pos": ln.get("pos") or i}) for i, ln in enumerate(lines, 1)
    )


@transaction.atomic
@_drafts_changed
def create_version(recipe: Recipe, data: dict[str, Any], lines: list[dict[str, Any]], user: User) -> RecipeVersion:
    check_lines(recipe, lines)
    Recipe.objects.select_for_update().get(pk=recipe.pk)  # serialize version numbering
    last = recipe.versions.order_by("-no").first()
    version = RecipeVersion.objects.create(recipe=recipe, no=(last.no + 1) if last else 1, created_by=user, **data)
    _replace_lines(version, lines)
    log(user, version, "create")
    return version


@transaction.atomic
@_drafts_changed
def update_version(
    version: RecipeVersion, data: dict[str, Any], lines: list[dict[str, Any]] | None, user: User
) -> RecipeVersion:
    version = RecipeVersion.objects.select_for_update().get(pk=version.pk)
    if not version.editable:
        raise DomainError(_("Версія не чернетка: зміни — лише через нову версію."))
    if lines is not None:
        check_lines(version.recipe, lines)
    for k, v in data.items():
        setattr(version, k, v)
    version.save()
    if lines is not None:
        _replace_lines(version, lines)
    log(user, version, "update")
    return version


@transaction.atomic
@_drafts_changed
def delete_version(version: RecipeVersion, user: User) -> None:
    """Лише чернетки. Повний склад іде в журнал аудиту, тож видалену чернетку можна відновити вручну."""
    version = RecipeVersion.objects.select_for_update().get(pk=version.pk)
    if not version.editable:
        raise DomainError(_("Видалити можна лише чернетку."))
    snapshot = {
        "no": version.no,
        "yield_g": str(version.yield_g),
        "process": version.process,
        "lines": [
            {"type": ln.type, "ingredient": ln.ingredient_id, "semi": ln.semi_id, "qty": str(ln.qty), "unit": ln.unit}
            for ln in version.lines.all()
        ],
    }
    log(user, version, "delete", before=snapshot)
    version.delete()


@transaction.atomic
@_drafts_changed
def submit_version(version: RecipeVersion, user: User) -> RecipeVersion:
    version = RecipeVersion.objects.select_for_update().get(pk=version.pk)
    if version.status != "DRAFT":
        raise DomainError(_("На погодження надсилається лише чернетка."))
    check_lines(version.recipe, [{"semi": ln.semi} for ln in version.lines.select_related("semi") if ln.semi])
    r = DbResolver(include_lab=True, overrides={version.recipe_id: version_input(version)})
    c = calc_recipe(version.recipe_id, r)
    blocking = [i for i in c.issues if any(b in i for b in BLOCKING_ISSUES)]
    if blocking:
        raise DomainError(_("Версію не можна надіслати на погодження."), details=[issue_text(i) for i in blocking])
    version.status, version.submitted_at = "PENDING", timezone.now()
    version.save(update_fields=["status", "submitted_at"])
    log(user, version, "submit")
    return version


@transaction.atomic
@_drafts_changed
def approve_version(version: RecipeVersion, user: User) -> RecipeVersion:
    Recipe.objects.select_for_update().get(pk=version.recipe_id)  # one approval at a time per recipe
    version.refresh_from_db()
    if version.status != "PENDING":
        raise DomainError(_("Затвердити можна лише версію на погодженні."))
    # composition may have become invalid since submission (a semi moved to the Lab, a cycle elsewhere)
    check_lines(version.recipe, [{"semi": ln.semi} for ln in version.lines.select_related("semi") if ln.semi])
    version.recipe.versions.filter(status="APPROVED").update(status="SUPERSEDED")
    version.status, version.approved_by, version.approved_at = "APPROVED", user, timezone.now()
    version.save(update_fields=["status", "approved_by", "approved_at"])
    log(user, version, "approve")
    return version


@transaction.atomic
@_drafts_changed
def reject_version(version: RecipeVersion, user: User, reason: str = "") -> RecipeVersion:
    version = RecipeVersion.objects.select_for_update().get(pk=version.pk)
    if version.status != "PENDING":
        raise DomainError(_("Повернути можна лише версію на погодженні."))
    note = f"Повернуто: {reason}".strip()  # stored: always in the main language
    version.status, version.submitted_at = "DRAFT", None
    version.comment = f"{version.comment}\n{note}" if version.comment else note
    version.save(update_fields=["status", "submitted_at", "comment"])
    log(user, version, "reject", after={"reason": reason})
    return version


@transaction.atomic
@_drafts_changed
def copy_version(src: RecipeVersion, user: User) -> RecipeVersion:
    """Нова чернетка з будь-якої версії (затверджені версії незмінні)."""
    Recipe.objects.select_for_update().get(pk=src.recipe_id)
    last = src.recipe.versions.order_by("-no").first()
    assert last is not None
    v = RecipeVersion.objects.create(
        recipe=src.recipe,
        no=last.no + 1,
        yield_g=src.yield_g,
        process=src.process,
        comment=f"Створена з v{src.no}",  # stored: always in the main language
        created_by=user,
    )
    RecipeLine.objects.bulk_create(
        RecipeLine(
            version=v,
            pos=ln.pos,
            type=ln.type,
            ingredient_id=ln.ingredient_id,
            semi_id=ln.semi_id,
            qty=ln.qty,
            unit=ln.unit,
            waste_pct=ln.waste_pct,
        )
        for ln in src.lines.all()
    )
    log(user, v, "create", after={"copied_from": src.no})
    return v


@transaction.atomic
def delete_recipe(recipe: Recipe, user: User) -> None:
    """М'яке видалення рецептури. НФ, що входить у чинні версії інших рецептур, видалити не можна:
    інакше їхня собівартість, етикетка й техкарта мовчки втратили б цей НФ."""
    recipe = Recipe.objects.select_for_update().get(pk=recipe.pk)
    names = sorted(
        set(
            RecipeLine.objects.filter(semi=recipe, version__recipe__deleted_at__isnull=True)
            .exclude(version__status="SUPERSEDED")
            .exclude(version__recipe=recipe)
            .values_list("version__recipe__name", flat=True)
        )
    )
    if names:
        raise DomainError(
            _("Напівфабрикат входить у рецептури: {names}. Спершу приберіть його звідти.").format(
                names=", ".join(names)
            )
        )
    recipe.soft_delete()
    log(user, recipe, "delete")


MAX_BULK = 5000


def approve_drafts(version_ids: list[int] | None, user: User) -> dict[str, Any]:
    """Масове затвердження чернеток рецептур (головний технолог): лише ті, що «готові до затвердження».

    `version_ids=None` — усі готові. Готовність перевіряється заново, тож чернетка, що встигла отримати
    зауваження, пропускається з поясненням. Кожна версія проходить той самий шлях, що й вручну (чернетка →
    на погодженні → чинна; попередня чинна стає заміненою), у журналі аудиту — окремий запис на кожну.
    """
    rows = {r["version"]: r for r in draft_review(fresh=True)}
    wanted = [v for v in rows if rows[v]["ready"]] if version_ids is None else version_ids[:MAX_BULK]
    ready = [v for v in wanted if v in rows and rows[v]["ready"]]
    skipped = [
        {"version": v, "name": rows[v]["name"] if v in rows else "", "reason": _not_ready(rows.get(v))}
        for v in wanted
        if v not in ready
    ]
    approved = 0
    with transaction.atomic():
        versions = list(RecipeVersion.objects.select_for_update().filter(pk__in=ready, status="DRAFT"))
        recipe_ids = [v.recipe_id for v in versions]
        RecipeVersion.objects.filter(recipe_id__in=recipe_ids, status="APPROVED").update(status="SUPERSEDED")
        now = timezone.now()
        RecipeVersion.objects.filter(pk__in=[v.pk for v in versions]).update(
            status="APPROVED", submitted_at=now, approved_at=now, approved_by=user
        )
        AuditLog.objects.bulk_create(
            AuditLog(user=user, entity="recipes.recipeversion", entity_id=v.pk, action="approve",
                     after={"bulk": True})
            for v in versions
        )  # fmt: skip
        approved = len(versions)
    invalidate(DRAFTS_CACHE)
    return {"approved": approved, "skipped": skipped}


def _not_ready(row: dict[str, Any] | None) -> str:
    if row is None:
        return str(_("не чернетка або рецептуру не знайдено"))
    return "; ".join(issue_text(c) for c in row["issues"][:3])

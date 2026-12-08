"""Сторінки для цеху на Django-шаблонах (класові в'ю): перелік виробів і робоча рецептура з QR-кодом.

Відкриваються з планшета чи телефону на лінії без React: `/api/workshop/` (шлях під /api/, бо саме його
проксіюють Nginx і Caddy). Вхід — сесія Django (форма входу тут же), без JWT.
Ціни й собівартість тут не показуються взагалі: сторінки бачить і майстер виробництва (роль PRODUCTION).
QR-код на сторінці веде на неї саму — його друкують на робочій рецептурі, щоб на лінії відкрити чинну версію.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

import segno
from django.conf import settings
from django.contrib.auth import views as auth
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Max, Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.urls import path, reverse
from django.utils.safestring import mark_safe
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.generic import DetailView, ListView

from apps.core.throttling import login_allowed

from .instructions import line_recipe
from .models import KINDS, Recipe

THOUSAND = Decimal(1000)
MAX_TARGET_KG = Decimal(100000)


def workshop_recipes() -> QuerySet[Recipe]:
    """Вироби й НФ виробничого контуру (без лабораторії й архіву) з номером чинної версії."""
    return (
        Recipe.objects.filter(scope="PRODUCTION")
        .exclude(status="ARCHIVED")
        .annotate(approved_no=Max("versions__no", filter=Q(versions__status="APPROVED")))
    )


class WorkshopLoginView(auth.LoginView):
    """Вхід для цеху; спроби обмежені тим самим лімітом, що й вхід в API (apps/core/throttling.py)."""

    template_name = "workshop/login.html"
    redirect_authenticated_user = True

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not login_allowed(request):
            # an unbound form: the password is not even checked
            form = self.get_form_class()(request)
            ctx = self.get_context_data(form=form, throttled=_("Забагато спроб входу. Спробуйте за хвилину."))
            return self.render_to_response(ctx, status=429)
        return super().post(request, *args, **kwargs)


class WorkshopLogoutView(auth.LogoutView):
    next_page = "workshop:login"


class RecipeListView(LoginRequiredMixin, ListView):
    """Перелік рецептур для цеху: пошук за назвою чи кодом, фільтр «вироби / НФ», по 50 на сторінку."""

    template_name = "workshop/recipe_list.html"
    context_object_name = "recipes"
    paginate_by = 50

    def get_queryset(self) -> QuerySet[Recipe]:
        qs = workshop_recipes().select_related("category").order_by("name")
        q = self.request.GET.get("q", "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q))
        kind = self.request.GET.get("kind", "")
        if kind in KINDS:
            qs = qs.filter(kind=kind)
        return qs

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        ctx = super().get_context_data(**kwargs)
        ctx["q"] = self.request.GET.get("q", "").strip()
        ctx["kind"] = self.request.GET.get("kind", "")
        ctx["kinds"] = list(KINDS.items())
        return ctx


def target_g(raw: str | None, default_g: Decimal) -> Decimal:
    """Маса заміса з параметра `kg` (кома чи крапка); порожній чи хибний параметр — вихід партії версії."""
    if raw:
        try:
            kg = Decimal(raw.replace(",", ".").strip())
        except InvalidOperation:
            return default_g
        if kg.is_finite() and 0 < kg <= MAX_TARGET_KG:
            return kg * THOUSAND
    return default_g


def localized(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Числа робочої рецептури з десятковою комою для української (у даних API — крапка)."""
    if get_language() != "uk":
        return sections

    def comma(x: str | None) -> str | None:
        return x.replace(".", ",") if x else x

    return [
        {**sec, "need_kg": comma(sec["need_kg"]), "lines": [{**ln, "qty": comma(ln["qty"])} for ln in sec["lines"]]}
        for sec in sections
    ]


def qr_svg(url: str) -> str:
    """QR-код посилання як вбудований SVG (без файлів і зовнішніх сервісів)."""
    return str(segno.make(url, error="m").svg_inline(scale=4, border=2, dark="#1f1915", light="#ffffff"))


class RecipeDetailView(LoginRequiredMixin, DetailView):
    """Робоча рецептура на заміс за чинною версією: виріб і кожен НФ окремо, у кг і шт, без цін."""

    template_name = "workshop/recipe_detail.html"
    context_object_name = "recipe"

    def get_queryset(self) -> QuerySet[Recipe]:
        return workshop_recipes().select_related("category").prefetch_related("versions")

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        ctx = super().get_context_data(**kwargs)
        recipe: Recipe = self.object
        version = next((v for v in recipe.versions.all() if v.status == "APPROVED"), None)
        ctx["version"] = version
        if version is not None:
            target = target_g(self.request.GET.get("kg"), version.yield_g)
            ctx["target_kg"] = (target / THOUSAND).quantize(Decimal("0.001")).normalize()
            ctx["target_kg_text"] = format(ctx["target_kg"], "f").replace(".", "," if get_language() == "uk" else ".")
            ctx["sections"] = localized(line_recipe(recipe, target))
        path_ = reverse("workshop:recipe", args=[recipe.pk])
        url = f"{settings.SITE_URL.rstrip('/')}{path_}" if settings.SITE_URL else self.request.build_absolute_uri(path_)
        ctx["page_url"] = url
        ctx["qr"] = mark_safe(qr_svg(url))  # noqa: S308 — SVG built by segno from our own URL
        return ctx


app_name = "workshop"
urlpatterns = [
    path("", RecipeListView.as_view(), name="recipes"),
    path("<int:pk>/", RecipeDetailView.as_view(), name="recipe"),
    path("login/", WorkshopLoginView.as_view(), name="login"),
    path("logout/", WorkshopLogoutView.as_view(), name="logout"),
]

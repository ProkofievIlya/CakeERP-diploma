"""Теми курсу: адмінка Django, сторінки цеху (CBV + шаблони), сторінки 404/500, інструменти розробника,
Celery Beat, сигнали інвалідації кешу, Postman-колекція й Poetry."""

import json
import os
import subprocess
import sys
import tomllib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from celery.schedules import crontab
from django.conf import settings
from django.core.cache import cache
from django.db import connection, transaction
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.catalog.models import Ingredient, Price
from apps.core.cache import make_key
from apps.core.devtools import show_toolbar
from apps.core.errors import server_error
from apps.core.models import AuditLog, User
from apps.core.postman import build, sample
from apps.recipes.models import Recipe, RecipeVersion
from apps.recipes.selectors import DRAFTS_CACHE
from apps.recipes.tasks import warm_drafts_review
from apps.recipes.workshop import target_g

from .factories import IngredientFactory, LineFactory, PriceFactory, RecipeFactory, VersionFactory, priced_semi

pytestmark = pytest.mark.django_db

BACKEND = Path(__file__).resolve().parents[1]
DOCS_API = BACKEND.parent / "docs" / "api"


@pytest.fixture
def admin_client() -> Client:
    user = User.objects.create_superuser("boss", "boss@example.com", "pass12345", role="ADMIN")
    c = Client()
    c.force_login(user)
    c.user = user  # type: ignore[attr-defined]
    return c


def _product(name: str = "Торт «Медовик»", approved: bool = True, scope: str = "PRODUCTION") -> Recipe:
    semi = priced_semi(name="Бісквіт", status="APPROVED")
    recipe = RecipeFactory(name=name, kind="PRODUCT", scope=scope, code="T-01", storage="+2…+6 °C")
    v = VersionFactory(
        recipe=recipe, no=1, status="APPROVED" if approved else "DRAFT", yield_g=Decimal("2000"),
        process="Замісити тісто.\nВипікати 25 хв.",
    )  # fmt: skip
    LineFactory(version=v, type="SEMI", ingredient=None, semi=semi, qty=Decimal("1500"))
    LineFactory(version=v, ingredient=IngredientFactory(name="Мед"), qty=Decimal("500"))
    return recipe


# --- admin -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model",
    [
        "catalog/ingredient",
        "catalog/price",
        "recipes/recipe",
        "recipes/recipeversion",
        "core/user",
        "core/auditlog",
        "trials/scenario",
        "trials/writeoff",
        "integration_1c/exchangelog",
    ],
)
def test_admin_changelists_open(admin_client: Client, model: str) -> None:
    _product()
    resp = admin_client.get(f"/admin/{model}/")
    assert resp.status_code == 200
    assert resp.context["site_header"] == "CakeERP — адміністрування"


def test_admin_ingredient_filters_search_and_last_price(admin_client: Client) -> None:
    priced = PriceFactory(price=Decimal("42.50"), ingredient=IngredientFactory(name="Борошно", protein=Decimal(10),
                                                                              fat=Decimal(1), carbs=Decimal(70)))  # fmt: skip
    IngredientFactory(name="Ваніль")
    resp = admin_client.get("/admin/catalog/ingredient/")
    rows = {r.name: r for r in resp.context["cl"].result_list}
    assert rows["Борошно"].last_price == Decimal("42.50") and rows["Ваніль"].last_price is None
    assert "42.50" in resp.content.decode()

    names = lambda url: [r.name for r in admin_client.get(url).context["cl"].result_list]  # noqa: E731
    assert names("/admin/catalog/ingredient/?priced=no") == ["Ваніль"]
    assert names("/admin/catalog/ingredient/?priced=yes") == ["Борошно"]
    assert names("/admin/catalog/ingredient/?nutrition=filled") == ["Борошно"]
    assert names("/admin/catalog/ingredient/?nutrition=empty") == ["Ваніль"]
    assert names("/admin/catalog/ingredient/?q=Борош") == ["Борошно"]
    priced.ingredient.soft_delete()
    assert names("/admin/catalog/ingredient/") == ["Ваніль"]
    assert names("/admin/catalog/ingredient/?deleted=yes") == ["Борошно"]
    assert sorted(names("/admin/catalog/ingredient/?deleted=all")) == ["Борошно", "Ваніль"]


def test_admin_soft_delete_and_restore_actions_are_audited(admin_client: Client) -> None:
    ing = IngredientFactory(name="Какао")
    url = "/admin/catalog/ingredient/"
    resp = admin_client.post(url, {"action": "soft_delete_selected", "_selected_action": [ing.pk]}, follow=True)
    assert resp.status_code == 200
    ing.refresh_from_db()
    assert ing.deleted_at is not None
    assert Ingredient.all_objects.filter(pk=ing.pk).exists()  # nothing is deleted physically
    admin_client.post(url + "?deleted=yes", {"action": "restore_selected", "_selected_action": [ing.pk]})
    ing.refresh_from_db()
    assert ing.deleted_at is None
    logs = AuditLog.objects.filter(entity="catalog.ingredient", entity_id=ing.pk).order_by("id")
    actions = list(logs.values_list("action", flat=True))
    assert actions == ["delete", "restore"]
    # there is no physical delete in the admin at all
    assert admin_client.get(f"/admin/catalog/ingredient/{ing.pk}/delete/").status_code == 403
    choices = [value for value, _label in admin_client.get(url).context["action_form"].fields["action"].choices]
    assert "delete_selected" not in choices and "soft_delete_selected" in choices


def test_admin_review_actions_and_change_are_audited(admin_client: Client) -> None:
    ing = IngredientFactory(name="Масло", needs_review=True)
    admin_client.post("/admin/catalog/ingredient/", {"action": "mark_reviewed", "_selected_action": [ing.pk]})
    ing.refresh_from_db()
    assert ing.needs_review is False
    admin_client.post("/admin/catalog/ingredient/", {"action": "mark_needs_review", "_selected_action": [ing.pk]})
    ing.refresh_from_db()
    assert ing.needs_review is True

    price_url = "/admin/catalog/price/add/"
    data = {"ingredient": ing.pk, "date": "2026-12-01", "price": "42.50", "source": "MANUAL"}
    assert admin_client.post(price_url, data).status_code == 302
    log = AuditLog.objects.get(entity="catalog.price")
    assert log.action == "create" and log.after["price"] == "42.50"


def test_admin_approved_version_is_read_only(admin_client: Client) -> None:
    recipe = _product()
    v = recipe.versions.get()
    resp = admin_client.get(f"/admin/recipes/recipeversion/{v.pk}/change/")
    assert resp.status_code == 200
    form = resp.context["adminform"].form
    assert "yield_g" not in form.fields  # every field is read-only
    inline = resp.context["inline_admin_formsets"][0]
    assert not inline.has_add_permission and not inline.has_change_permission and not inline.has_delete_permission
    # a draft is editable, but its status changes only through the approval flow of the app
    draft = VersionFactory(recipe=recipe, no=2, status="DRAFT")
    form = admin_client.get(f"/admin/recipes/recipeversion/{draft.pk}/change/").context["adminform"].form
    assert "yield_g" in form.fields and "status" not in form.fields


def test_admin_shows_only_project_sections(admin_client: Client) -> None:
    """Службове (групи, токени JWT, черга аналітики, пробні випікання) прибрано, розділи підписано українською."""
    resp = admin_client.get("/admin/")
    labels = {
        app["app_label"]: (app["name"], {m["object_name"] for m in app["models"]}) for app in resp.context["app_list"]
    }
    assert labels == {
        "core": ("Користувачі й журнал дій", {"User", "AuditLog"}),
        "catalog": ("Сировина і пакування", {"Ingredient", "Price"}),
        "recipes": ("Рецептури", {"Recipe", "RecipeVersion"}),
        "trials": ("Проробки", {"Scenario", "WriteOff"}),
        "integration_1c": ("Обмін з 1С", {"ExchangeLog"}),
    }
    for url in (
        "/admin/auth/group/",
        "/admin/catalog/category/",
        "/admin/token_blacklist/outstandingtoken/",
        "/admin/analytics/outbox/",
    ):
        assert admin_client.get(url).status_code == 404


def test_admin_version_shows_costing_and_exchange_log_is_read_only(admin_client: Client) -> None:
    v = _product().versions.get()
    page = admin_client.get(f"/admin/recipes/recipeversion/{v.pk}/change/").content.decode()
    assert "Калькуляція" in page and "за 1 кг" in page
    assert admin_client.get("/admin/integration_1c/exchangelog/add/").status_code == 403


def test_admin_recipe_filters_and_csv_export(admin_client: Client) -> None:
    approved = _product("Торт «Наполеон»")
    _product("Торт «Прага»", approved=False)
    url = "/admin/recipes/recipe/"
    names = lambda q: sorted(r.name for r in admin_client.get(url + q).context["cl"].result_list)  # noqa: E731
    assert "Торт «Наполеон»" in names("?approved=yes") and "Торт «Прага»" not in names("?approved=yes")
    assert names("?approved=no") == ["Торт «Прага»"]
    page = admin_client.get(url).content.decode()
    assert reverse("workshop:recipe", args=[approved.pk]) in page

    resp = admin_client.post(url, {"action": "export_csv", "_selected_action": [approved.pk]})
    assert resp["Content-Type"].startswith("text/csv")
    text = resp.content.decode("utf-8-sig")
    assert text.splitlines()[0] == "id;Найменування;Код;Вид;Контур;Статус;Чинна версія;EAN"
    assert f"{approved.pk};Торт «Наполеон»;T-01;Виріб;Виробництво;Активний;1;" in text


def test_admin_users_deactivate_not_delete(admin_client: Client) -> None:
    worker = User.objects.create_user("baker", password="pass12345", role="PRODUCTION")
    url = "/admin/core/user/"
    admin_client.post(url, {"action": "deactivate", "_selected_action": [worker.pk, admin_client.user.pk]})  # type: ignore[attr-defined]
    worker.refresh_from_db()
    admin_client.user.refresh_from_db()  # type: ignore[attr-defined]
    assert worker.is_active is False
    assert admin_client.user.is_active is True  # type: ignore[attr-defined]  # one cannot lock oneself out
    admin_client.post(url, {"action": "activate", "_selected_action": [worker.pk]})
    worker.refresh_from_db()
    assert worker.is_active is True
    assert list(
        AuditLog.objects.filter(entity="core.user", entity_id=worker.pk).order_by("id").values_list("action", flat=True)
    ) == [
        "deactivate",
        "activate",
    ]
    assert admin_client.get(f"{url}{worker.pk}/delete/").status_code == 403
    assert admin_client.get("/admin/core/auditlog/add/").status_code == 403


def test_admin_user_change_is_audited_without_password(admin_client: Client) -> None:
    worker = User.objects.create_user("cook", password="pass12345", role="VIEWER")
    form = admin_client.get(f"/admin/core/user/{worker.pk}/change/").context["adminform"].form
    data = {k: v for k, v in form.initial.items() if v is not None and not isinstance(v, (list, tuple))}
    data.update({"username": "cook", "role": "PRODUCTION", "position": "Пекар", "date_joined_0": "2026-12-01",
                 "date_joined_1": "08:00:00", "language": "uk", "theme": "system"})  # fmt: skip
    data.pop("last_login", None)
    resp = admin_client.post(f"/admin/core/user/{worker.pk}/change/", data)
    assert resp.status_code == 302, resp.context["adminform"].form.errors if resp.context else resp
    log = AuditLog.objects.get(entity="core.user", entity_id=worker.pk)
    assert log.before["role"] == "VIEWER" and log.after["role"] == "PRODUCTION"
    assert "password" not in log.after


# --- workshop pages (class-based views on templates) ---------------------------------------------------------------


def _login(role: str = "PRODUCTION") -> Client:
    user = User.objects.create_user(f"w-{role.lower()}", password="pass12345", role=role)
    c = Client()
    c.force_login(user)
    return c


def test_workshop_requires_login_and_signs_in_with_the_form() -> None:
    _product()
    c = Client()
    resp = c.get("/api/workshop/")
    assert resp.status_code == 302 and resp["Location"].startswith("/api/workshop/login/?next=")
    page = c.get("/api/workshop/login/?next=/api/workshop/")
    assert "Вхід для цеху" in page.content.decode()
    User.objects.create_user("master", password="pass12345", role="PRODUCTION")
    resp = c.post("/api/workshop/login/", {"username": "master", "password": "pass12345", "next": "/api/workshop/"})
    assert resp.status_code == 302 and resp["Location"] == "/api/workshop/"
    assert c.get("/api/workshop/").status_code == 200
    assert c.post("/api/workshop/logout/").status_code == 302
    assert c.get("/api/workshop/").status_code == 302


def test_workshop_list_shows_production_only_with_search() -> None:
    _product("Торт «Київський»")
    _product("Новинка", scope="LAB")
    RecipeFactory(name="Старий торт", kind="PRODUCT", status="ARCHIVED")
    c = _login()
    resp = c.get("/api/workshop/")
    names = [r.name for r in resp.context["recipes"]]
    assert "Торт «Київський»" in names and "Бісквіт" in names
    assert "Новинка" not in names and "Старий торт" not in names
    assert [r.name for r in c.get("/api/workshop/?q=Київ").context["recipes"]] == ["Торт «Київський»"]
    kinds = {r.kind for r in c.get("/api/workshop/?kind=SEMI").context["recipes"]}
    assert kinds == {"SEMI"}


def test_workshop_recipe_page_has_line_recipe_and_qr_without_prices(settings) -> None:
    settings.SITE_URL = "https://cakeerp.example.com"
    recipe = _product()
    c = _login()
    resp = c.get(f"/api/workshop/{recipe.pk}/")
    html = resp.content.decode()
    assert resp.status_code == 200
    assert resp.context["page_url"] == f"https://cakeerp.example.com/api/workshop/{recipe.pk}/"
    assert "<svg" in html and "QR" in html
    sections = resp.context["sections"]
    assert [s["name"] for s in sections] == ["Торт «Медовик»", "Бісквіт"]
    assert {ln["name"]: ln["qty"] for ln in sections[0]["lines"]} == {"Бісквіт": "1,500", "Мед": "0,500"}
    assert "Випікати 25 хв." in html and "+2…+6 °C" in html
    assert "₴" not in html and "price" not in html.lower()  # the production line never sees prices
    # a batch of 4 kg doubles every quantity
    doubled = c.get(f"/api/workshop/{recipe.pk}/?kg=4").context["sections"][0]["lines"]
    assert {ln["name"]: ln["qty"] for ln in doubled} == {"Бісквіт": "3,000", "Мед": "1,000"}


def test_workshop_recipe_without_approved_version_and_lab_is_hidden() -> None:
    draft = _product("Еклер", approved=False)
    lab = _product("Ідея", scope="LAB")
    c = _login("ADMIN")
    resp = c.get(f"/api/workshop/{draft.pk}/")
    assert resp.status_code == 200 and resp.context["version"] is None
    assert "ще немає чинної версії" in resp.content.decode()
    assert c.get(f"/api/workshop/{lab.pk}/").status_code == 404


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, "2000"), ("", "2000"), ("3", "3000"), ("1,5", "1500"), ("abc", "2000"), ("-1", "2000"), ("1e9", "2000")],
)
def test_workshop_target_mass(raw: str | None, expected: str) -> None:
    assert target_g(raw, Decimal("2000")) == Decimal(expected)


# --- 404 / 500 -------------------------------------------------------------------------------------------------


def test_custom_404_html_for_pages_and_json_for_api() -> None:
    c = Client()
    page = c.get("/no-such-page/")
    assert page.status_code == 404 and "Сторінку не знайдено" in page.content.decode()
    api = c.get("/api/no-such-endpoint/")
    assert api.status_code == 404 and api.json() == {"detail": "Не знайдено."}
    en = c.get("/api/no-such-endpoint/", HTTP_ACCEPT_LANGUAGE="en")
    assert en.json() == {"detail": "Not found."}
    assert "Сторінку не знайдено" in _login().get("/api/workshop/999999/").content.decode()


def test_custom_500_html_and_json() -> None:
    rf = RequestFactory()
    page = server_error(rf.get("/admin/"))
    assert page.status_code == 500 and "Помилка сервера" in page.content.decode()
    api = server_error(rf.get("/api/recipes/"))
    assert api.status_code == 500 and "detail" in json.loads(api.content)


# --- developer tools, Sentry -------------------------------------------------------------------------------------


def test_dev_tools_are_off_by_default_and_toolbar_skips_api_calls(settings) -> None:
    assert settings.DEV_TOOLS is False
    assert "silk" not in settings.INSTALLED_APPS and "debug_toolbar" not in settings.INSTALLED_APPS
    rf = RequestFactory()
    settings.DEBUG = True
    assert show_toolbar(rf.get("/admin/")) is True
    assert show_toolbar(rf.get("/api/recipes/", HTTP_AUTHORIZATION="Bearer x")) is False
    settings.DEBUG = False
    assert show_toolbar(rf.get("/admin/")) is False


def _settings_in_subprocess(**env: str) -> dict[str, object]:
    code = (
        "import json, django; django.setup(); from django.conf import settings as s; from django.urls import reverse;"
        "print(json.dumps({'dev': s.DEV_TOOLS, 'apps': s.INSTALLED_APPS, 'mw': s.MIDDLEWARE,"
        "'silk': reverse('silk:summary') if s.DEV_TOOLS else None}))"
    )
    full_env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", "SENTRY_DSN": "", **env}
    cmd = [sys.executable, "-c", code]
    out = subprocess.run(cmd, cwd=BACKEND, env=full_env, capture_output=True, text=True, check=True)  # noqa: S603
    result: dict[str, object] = json.loads(out.stdout.strip().splitlines()[-1])
    return result


def test_dev_tools_switch_on_only_with_debug() -> None:
    on = _settings_in_subprocess(DJANGO_DEBUG="1", DEV_TOOLS="1")
    assert on["dev"] is True and on["silk"] == "/silk/"
    assert {"silk", "debug_toolbar"} <= set(on["apps"])  # type: ignore[arg-type]
    assert on["mw"][1:3] == ["debug_toolbar.middleware.DebugToolbarMiddleware", "silk.middleware.SilkyMiddleware"]  # type: ignore[index]
    prod = _settings_in_subprocess(DJANGO_DEBUG="0", DEV_TOOLS="1", DJANGO_SECRET_KEY="x" * 50)
    assert prod["dev"] is False and "silk" not in prod["apps"]  # type: ignore[operator]


def test_sentry_is_off_without_dsn() -> None:
    import sentry_sdk

    assert not os.environ.get("SENTRY_DSN")
    assert sentry_sdk.get_client().is_active() is False


# --- Celery Beat, signals, cache ----------------------------------------------------------------------------------


def test_beat_schedule_runs_nightly_tasks_in_order() -> None:
    sched = settings.CELERY_BEAT_SCHEDULE
    assert settings.CELERY_TIMEZONE == settings.TIME_ZONE
    nightly = {name: sched[name]["schedule"] for name in ("pull-1c", "recipe-cost-snapshot", "warm-drafts-review")}
    assert all(isinstance(s, crontab) for s in nightly.values())
    hours = [(min(s.hour), min(s.minute)) for s in nightly.values()]
    assert hours == sorted(hours)  # 1C first, then the snapshot, then the drafts review on fresh data
    assert sched["warm-drafts-review"]["task"] == "apps.recipes.tasks.warm_drafts_review"


def test_warm_drafts_review_fills_the_cache() -> None:
    v = VersionFactory(recipe=RecipeFactory(kind="PRODUCT"), status="DRAFT")
    LineFactory(version=v)
    assert warm_drafts_review() == 1
    assert cache.get(make_key(DRAFTS_CACHE)) is not None


def _drafts_version() -> int:
    return int(cache.get(f"ver:{DRAFTS_CACHE}") or 0)


def test_signals_invalidate_drafts_cache_once_per_transaction(django_capture_on_commit_callbacks) -> None:
    ing = IngredientFactory()
    warm_drafts_review()
    start = _drafts_version()
    connection.run_on_commit.clear()  # the test's own transaction never commits: forget what the setup scheduled
    with django_capture_on_commit_callbacks(execute=True) as callbacks, transaction.atomic():
        Price.objects.create(ingredient=ing, date=date(2026, 12, 7), price=Decimal("10"))
        Price.objects.create(ingredient=ing, date=date(2026, 12, 8), price=Decimal("11"))
        ing.name = "Нова назва"
        ing.save()
    assert len(callbacks) == 1  # three saves, one invalidation
    assert _drafts_version() == start + 1


def test_signals_after_rollback_still_invalidate(django_capture_on_commit_callbacks) -> None:
    recipe = RecipeFactory()
    connection.run_on_commit.clear()
    with django_capture_on_commit_callbacks(execute=True) as callbacks, transaction.atomic():
        try:
            with transaction.atomic():
                recipe.name = "Перша спроба"
                recipe.save()
                raise RuntimeError
        except RuntimeError:
            pass
        RecipeVersion.objects.create(recipe=recipe, no=5)
    assert len(callbacks) == 1


def test_signals_skip_fixture_loading() -> None:
    from django.db.models.signals import post_save

    from apps.recipes import signals

    calls: list[str] = []
    original = signals.schedule_drafts_invalidation
    signals.schedule_drafts_invalidation = lambda using: calls.append(using)  # type: ignore[assignment]
    try:
        post_save.send(sender=Recipe, instance=RecipeFactory.build(), raw=True, using="default", created=True)
        post_save.send(sender=Recipe, instance=RecipeFactory.build(), raw=False, using="default", created=True)
    finally:
        signals.schedule_drafts_invalidation = original
    assert calls == ["default"]


# --- Postman, Poetry ---------------------------------------------------------------------------------------------


def test_postman_collection_matches_openapi() -> None:
    schema = yaml.safe_load((DOCS_API / "openapi.yaml").read_text(encoding="utf-8"))
    committed = json.loads((DOCS_API / "CakeERP.postman_collection.json").read_text(encoding="utf-8"))
    assert committed == build(schema), "Колекція Postman застаріла: make api-types"
    login = committed["item"][0]["item"][0]
    assert login["name"] == "POST /api/auth/token/" and login["request"]["auth"] == {"type": "noauth"}
    assert "pm.collectionVariables.set('access'" in "".join(login["event"][0]["script"]["exec"])
    assert committed["auth"]["bearer"][0]["value"] == "{{access}}"
    n_ops = sum(1 for ops in schema["paths"].values() for m in ops if m in ("get", "post", "put", "patch", "delete"))
    assert sum(len(f["item"]) for f in committed["item"]) == n_ops


def test_postman_sample_bodies() -> None:
    schema = {"components": {"schemas": {"X": {"type": "object", "required": ["a", "e"], "properties": {
        "a": {"type": "string", "format": "decimal"}, "b": {"type": "integer"},
        "e": {"allOf": [{"$ref": "#/components/schemas/E"}]}, "id": {"type": "integer", "readOnly": True}}},
        "E": {"enum": ["", "RAW", "SEMI"], "type": "string"}}}}  # fmt: skip
    assert sample(schema, {"$ref": "#/components/schemas/X"}) == {"a": "1.000", "e": "RAW"}
    assert sample(schema, {"type": "array", "items": {"type": "boolean"}}) == [False]


def _pins(lines: list[str]) -> set[str]:
    return {ln.split("#")[0].strip().lower() for ln in lines if ln.split("#")[0].strip() and not ln.startswith("-r")}


def test_poetry_and_requirements_pin_the_same_versions() -> None:
    project = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    prod = _pins((BACKEND / "requirements.txt").read_text(encoding="utf-8").splitlines())
    dev = _pins((BACKEND / "requirements-dev.txt").read_text(encoding="utf-8").splitlines())
    assert {d.lower() for d in project["project"]["dependencies"]} == prod
    assert {d.lower() for d in project["dependency-groups"]["dev"]} == dev
    assert project["tool"]["poetry"]["package-mode"] is False
    assert (BACKEND / "poetry.lock").exists()


def test_admin_user_form_keeps_one_active_admin(admin_client: Client) -> None:
    me = admin_client.user  # type: ignore[attr-defined]
    url = f"/admin/core/user/{me.pk}/change/"
    form = admin_client.get(url).context["adminform"].form
    data = {k: v for k, v in form.initial.items() if v is not None and not isinstance(v, (list, tuple))}
    data.update({"role": "VIEWER", "date_joined_0": "2026-12-01", "date_joined_1": "08:00:00", "is_active": "on"})
    data.pop("last_login", None)
    resp = admin_client.post(url, data)
    assert resp.status_code == 200
    assert "Не можна деактивувати себе чи зняти з себе роль адміністратора." in resp.content.decode()
    me.refresh_from_db()
    assert me.role == "ADMIN"

from decimal import Decimal

import pytest

from apps.core.models import AuditLog
from apps.recipes.models import Recipe

pytestmark = pytest.mark.django_db


def _ingredient(c, name, unit="kg", price=None, **kw):
    r = c.post("/api/ingredients/", {"name": name, "unit": unit, **kw}, format="json")
    assert r.status_code == 201, r.data
    if price:
        p = c.post("/api/prices/", {"ingredient": r.data["id"], "date": "2026-12-01", "price": price}, format="json")
        assert p.status_code == 201, p.data
    return r.data["id"]


def _recipe(c, name, kind, lines, yield_g="1500", scope="PRODUCTION"):
    r = c.post(
        "/api/recipes/",
        {"name": name, "kind": kind, "scope": scope, "status": "ACTIVE" if scope == "PRODUCTION" else "IDEA"},
        format="json",
    )
    assert r.status_code == 201, r.data
    v = c.post("/api/recipe-versions/", {"recipe": r.data["id"], "yield_g": yield_g, "lines": lines}, format="json")
    return r.data["id"], v


def test_auth_required(client):
    assert client.get("/api/ingredients/").status_code == 401


def test_biscuit_cost_and_approval_flow(make_client):
    admin = make_client("ADMIN")
    eggs = _ingredient(admin, "Яйця", "pcs", "6.00", unit_mass_g="60", waste_pct="12", allergens=["EGGS"])
    sugar = _ingredient(admin, "Цукор", price="40.00")
    flour = _ingredient(admin, "Борошно", price="30.00")
    rid, v = _recipe(
        admin,
        "Бісквіт",
        "SEMI",
        [
            {"type": "RAW", "ingredient": eggs, "qty": "1000"},
            {"type": "RAW", "ingredient": sugar, "qty": "500"},
            {"type": "RAW", "ingredient": flour, "qty": "500"},
        ],
    )
    assert v.status_code == 201, v.data
    cost = admin.get(f"/api/recipes/{rid}/cost/").data
    assert cost["material_cost"] == "135.00" and cost["cost_per_kg"] == "90.00"
    assert cost["cooking_loss_pct"] == "20.21" and cost["allergens"] == ["EGGS"]

    vid = v.data["id"]
    assert admin.post(f"/api/recipe-versions/{vid}/submit/").data["status"] == "PENDING"
    tech = make_client("TECHNOLOGIST")
    assert tech.post(f"/api/recipe-versions/{vid}/approve/").status_code == 403
    approved = admin.post(f"/api/recipe-versions/{vid}/approve/").data
    assert approved["status"] == "APPROVED" and approved["approved_by_name"] and approved["approved_at"]
    current = admin.get(f"/api/recipes/{rid}/").data["current_version"]  # the card header: version, status, date
    assert (current["no"], current["status"]) == (1, "APPROVED") and current["approved_at"]
    # approved version is immutable
    assert admin.patch(f"/api/recipe-versions/{vid}/", {"yield_g": "1000"}, format="json").status_code == 400
    nv = admin.post(f"/api/recipe-versions/{vid}/new-version/")
    assert nv.status_code == 201 and nv.data["no"] == 2 and len(nv.data["lines"]) == 3

    req = admin.get(f"/api/recipes/{rid}/requirements/?batches=2").data
    assert {r["name"]: r["gross_kg"] for r in req}["Цукор"] == "1.000"


def test_viewer_cannot_edit_or_see_prices(make_client):
    admin = make_client("ADMIN")
    sugar = _ingredient(admin, "Цукор", price="40.00")
    rid, _ = _recipe(admin, "Сироп", "SEMI", [{"type": "RAW", "ingredient": sugar, "qty": "1000"}], yield_g="1000")
    viewer = make_client("VIEWER")
    assert viewer.post("/api/ingredients/", {"name": "X"}, format="json").status_code == 403
    assert viewer.get("/api/prices/").status_code == 403
    assert viewer.get(f"/api/ingredients/{sugar}/").data["current_price"] is None
    cost = viewer.get(f"/api/recipes/{rid}/cost/").data
    assert cost["cost_per_kg"] is None and cost["yield_g"] == "1000.0"


def test_lab_semi_not_allowed_in_production_and_hidden(make_client):
    admin = make_client("ADMIN")
    sugar = _ingredient(admin, "Цукор", price="40.00")
    lab_id, _ = _recipe(
        admin, "Новий крем", "SEMI", [{"type": "RAW", "ingredient": sugar, "qty": "100"}], yield_g="100", scope="LAB"
    )
    _, v = _recipe(admin, "Торт", "PRODUCT", [{"type": "SEMI", "semi": lab_id, "qty": "100"}], yield_g="100")
    assert v.status_code == 400
    prod = make_client("PRODUCTION")
    assert prod.get(f"/api/recipes/{lab_id}/").status_code == 404


def test_cycle_rejected(make_client):
    admin = make_client("ADMIN")
    sugar = _ingredient(admin, "Цукор", price="40.00")
    a, _ = _recipe(admin, "A", "SEMI", [{"type": "RAW", "ingredient": sugar, "qty": "100"}], yield_g="100")
    b, vb = _recipe(admin, "B", "SEMI", [{"type": "SEMI", "semi": a, "qty": "100"}], yield_g="100")
    assert vb.status_code == 201
    va = Recipe.objects.get(pk=a).versions.first()
    r = admin.patch(
        f"/api/recipe-versions/{va.id}/", {"lines": [{"type": "SEMI", "semi": b, "qty": "50"}]}, format="json"
    )
    assert r.status_code == 400 and "Цикл" in str(r.data)


def test_soft_delete_and_audit(make_client):
    admin = make_client("ADMIN")
    sugar = _ingredient(admin, "Цукор")
    assert admin.delete(f"/api/ingredients/{sugar}/").status_code == 204
    assert admin.get(f"/api/ingredients/{sugar}/").status_code == 404
    from apps.catalog.models import Ingredient

    assert Ingredient.all_objects.get(pk=sugar).deleted_at is not None
    assert AuditLog.objects.filter(entity="catalog.ingredient", entity_id=sugar, action="delete").exists()


def test_pricing_fields_need_permission(make_client):
    tech = make_client("TECHNOLOGIST")
    r = tech.post("/api/recipes/", {"name": "Торт", "kind": "PRODUCT", "markup_pct": "60"}, format="json")
    assert r.status_code == 400
    eco = make_client("ECONOMIST")
    assert eco.post("/api/recipes/", {"name": "Торт", "kind": "PRODUCT"}, format="json").status_code == 403


def test_me_and_health(make_client):
    c = make_client("PRODUCTION")
    me = c.get("/api/me/").data
    assert me["role_name"] == "Майстер виробництва" and "view" in me["permissions"]
    assert c.get("/api/health/").data["postgres"] == "ok"
    assert Decimal("1") == 1


def test_scale_used_in_and_cost_on_version(make_client):
    from .factories import priced_semi

    admin = make_client("ADMIN")
    semi = priced_semi(price="40.00", qty="1000", yield_g="1000")
    rid, v = _recipe(admin, "Торт", "PRODUCT", [{"type": "SEMI", "semi": semi.id, "qty": "500"}], yield_g="500")
    assert v.status_code == 201
    s = admin.get(f"/api/recipes/{semi.id}/scale/?target_g=2000").data
    assert s["k"] == "2.0000" and s["lines"][0]["gross_g"] == "2000.0" and s["lines"][0]["cost"] == "80.00"
    assert admin.get(f"/api/recipes/{semi.id}/scale/?k=abc").status_code == 400
    assert admin.get(f"/api/recipes/{semi.id}/scale/?k=-1").status_code == 400
    assert admin.get(f"/api/recipes/{semi.id}/scale/?k=2&pcs=0").data["k"] == "2.0000"  # k wins, pcs is not read
    assert [r["id"] for r in admin.get(f"/api/recipes/{semi.id}/used-in/").data] == [rid]
    cost = admin.get(f"/api/recipes/{rid}/cost/?version={v.data['id']}&date=2026-12-31").data
    assert cost["cost_per_kg"] == "40.00"
    assert admin.get(f"/api/recipes/{rid}/cost/?version=999999").status_code == 400
    assert admin.get(f"/api/recipes/{rid}/cost/?date=2020-01-01").data["complete"] is False  # no price yet


def test_version_api_errors(make_client):
    admin = make_client("ADMIN")
    sugar = _ingredient(admin, "Цукор", price="40.00")
    rid, v = _recipe(admin, "Сироп", "SEMI", [{"type": "RAW", "ingredient": sugar, "qty": "100"}], yield_g="0")
    assert v.status_code == 400 and "yield_g" in v.data
    bad = admin.post(
        "/api/recipe-versions/",
        {"recipe": rid, "lines": [{"type": "SEMI", "ingredient": sugar, "qty": "1"}]},
        format="json",
    )
    assert bad.status_code == 400
    neg = admin.post(
        "/api/recipe-versions/",
        {"recipe": rid, "lines": [{"type": "RAW", "ingredient": sugar, "qty": "-1"}]},
        format="json",
    )
    assert neg.status_code == 400
    ok = admin.post("/api/recipe-versions/", {"recipe": rid, "yield_g": "100"}, format="json")
    assert ok.status_code == 201
    sub = admin.post(f"/api/recipe-versions/{ok.data['id']}/submit/")
    assert sub.status_code == 400 and sub.data["issues"] == ["порожній склад"]
    assert admin.delete(f"/api/recipe-versions/{ok.data['id']}/").status_code == 204


def test_trial_bake_scores_and_lab_status(make_client):
    admin = make_client("ADMIN")
    r = admin.post(
        "/api/recipes/", {"name": "Експеримент", "kind": "SEMI", "scope": "LAB", "status": "ACTIVE"}, format="json"
    )
    assert r.status_code == 400 and "status" in r.data
    r = admin.post(
        "/api/recipes/", {"name": "Експеримент", "kind": "SEMI", "scope": "LAB", "status": "IDEA"}, format="json"
    )
    bake = {"recipe": r.data["id"], "date": "2026-12-05", "taste": 6}
    assert admin.post("/api/trial-bakes/", bake, format="json").status_code == 400
    assert admin.post("/api/trial-bakes/", {**bake, "taste": 5}, format="json").status_code == 201
    assert make_client("PRODUCTION").get("/api/trial-bakes/").status_code == 403


def test_audit_log(make_client):
    admin = make_client("ADMIN")
    r = admin.post("/api/ingredients/", {"name": "Борошно", "unit": "kg"}, format="json")
    assert r.status_code == 201
    assert admin.patch(f"/api/ingredients/{r.data['id']}/", {"storage": "сухо"}, format="json").status_code == 200
    log = admin.get("/api/audit/?entity=catalog.ingredient").data
    assert [e["action"] for e in log["results"]] == ["update", "create"]
    assert make_client("TECHNOLOGIST").get("/api/audit/").status_code == 403
    assert admin.get("/api/dictionaries/").data["allergens"]["EGGS"] == "Яйця"


def test_jwt_login_flow(db, client):
    from apps.core.models import User

    User.objects.create_user("ivan", password="pass12345", role="TECHNOLOGIST")
    tok = client.post("/api/auth/token/", {"username": "ivan", "password": "pass12345"}).json()
    me = client.get("/api/me/", HTTP_AUTHORIZATION=f"Bearer {tok['access']}").json()
    assert me["role"] == "TECHNOLOGIST" and "recipe.edit" in me["permissions"]
    assert client.post("/api/auth/token/", {"username": "ivan", "password": "x"}).status_code == 401


def test_lab_default_status_and_scope_guard(make_client):
    from .factories import priced_semi

    admin = make_client("ADMIN")
    r = admin.post("/api/recipes/", {"name": "Ідея", "kind": "SEMI", "scope": "LAB"}, format="json")
    assert r.status_code == 201 and r.data["status"] == "IDEA"
    semi = priced_semi()
    _, v = _recipe(admin, "Торт", "PRODUCT", [{"type": "SEMI", "semi": semi.id, "qty": "100"}], yield_g="100")
    assert v.status_code == 201
    moved = admin.patch(f"/api/recipes/{semi.id}/", {"scope": "LAB", "status": "IDEA"}, format="json")
    assert moved.status_code == 400 and "scope" in moved.data


def test_deleted_draft_keeps_snapshot(make_client):
    admin = make_client("ADMIN")
    sugar = _ingredient(admin, "Цукор", price="40.00")
    _, v = _recipe(admin, "Сироп", "SEMI", [{"type": "RAW", "ingredient": sugar, "qty": "100"}], yield_g="100")
    assert admin.delete(f"/api/recipe-versions/{v.data['id']}/").status_code == 204
    entry = AuditLog.objects.get(entity="recipes.recipeversion", action="delete")
    assert entry.before["lines"][0]["qty"] == "100.000"


def test_requirements_in_stock_units(make_client):
    """Потреба в сировині показує кількість в одиниці складу: яйця в грамах рецептури → штуки."""
    admin = make_client("ADMIN")
    egg = _ingredient(admin, "Яйце", unit="pcs", unit_mass_g="40")
    sugar = _ingredient(admin, "Цукор")
    rid, _ = _recipe(
        admin,
        "Бісквіт",
        "SEMI",
        [{"type": "RAW", "ingredient": egg, "qty": "100"}, {"type": "RAW", "ingredient": sugar, "qty": "500"}],
        yield_g="600",
    )
    req = {r["name"]: r for r in admin.get(f"/api/recipes/{rid}/requirements/?batches=2").data}
    assert req["Яйце"]["qty"] == Decimal("5.000") and req["Яйце"]["unit"] == "pcs"
    assert req["Цукор"]["qty"] == Decimal("1.000") and req["Цукор"]["unit"] == "kg"


def test_login_error_and_audit_labels(make_client):
    """Невдалий вхід — українською; журнал дій показує назви об'єкта й дії, а не коди."""
    from rest_framework.test import APIClient

    res = APIClient().post("/api/auth/token/", {"username": "nobody", "password": "x"}, format="json")
    assert res.status_code == 401 and res.data["detail"] == "Невірний логін або пароль."
    admin = make_client("ADMIN")
    _ingredient(admin, "Сіль")
    row = admin.get("/api/audit/").data["results"][0]
    assert row["action"] == "create" and row["action_label"] == "створено"
    assert row["entity_label"] == "Сировина / упаковка"


def test_semi_used_in_recipes_cannot_be_deleted(make_client):
    admin = make_client("ADMIN")
    flour = _ingredient(admin, "Борошно", price="20")
    cream, _v = _recipe(admin, "Крем", "SEMI", [{"type": "RAW", "ingredient": flour, "qty": "1000"}], "1000")
    cake, _v = _recipe(admin, "Торт", "PRODUCT", [{"type": "SEMI", "semi": cream, "qty": "500"}], "500")
    r = admin.delete(f"/api/recipes/{cream}/")
    assert r.status_code == 400 and "Торт" in str(r.data)
    assert Recipe.objects.filter(pk=cream).exists()
    # once the product is gone the semi can be deleted (softly, with an audit record)
    assert admin.delete(f"/api/recipes/{cake}/").status_code == 204
    assert admin.delete(f"/api/recipes/{cream}/").status_code == 204
    assert Recipe.all_objects.get(pk=cream).deleted_at is not None
    assert AuditLog.objects.filter(entity="recipes.recipe", entity_id=cream, action="delete").exists()


@pytest.mark.parametrize("role", ["PRODUCTION", "VIEWER"])
def test_recipe_money_fields_hidden_without_price_permission(make_client, role):
    admin = make_client("ADMIN")
    r = admin.post(
        "/api/recipes/",
        {"name": "Торт", "kind": "PRODUCT", "actual_price": "199", "markup_pct": "60", "manual_cost_per_kg": "200"},
        format="json",
    )
    assert r.status_code == 201, r.data
    for url in ("/api/recipes/", f"/api/recipes/{r.data['id']}/"):
        data = make_client(role).get(url).data
        row = data["results"][0] if "results" in data else data
        assert row["actual_price"] is None and row["markup_pct"] is None and row["manual_cost_per_kg"] is None
        assert row["overhead_pct"] is None
    assert admin.get(f"/api/recipes/{r.data['id']}/").data["actual_price"] == "199.0000"

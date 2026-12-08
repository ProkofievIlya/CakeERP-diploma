from decimal import Decimal

import pytest
from django.core.management import call_command

from apps.catalog.models import Price
from apps.core.exceptions import DomainError
from apps.core.models import AuditLog, User
from apps.recipes import services
from apps.recipes.models import Recipe, RecipeVersion
from apps.recipes.selectors import issue_text

from .factories import IngredientFactory, LineFactory, RecipeFactory, UserFactory, VersionFactory, priced_semi

pytestmark = pytest.mark.django_db


def test_version_lifecycle_and_numbering():
    user = UserFactory()
    recipe = RecipeFactory()
    ing = IngredientFactory()
    lines = [{"type": "RAW", "ingredient": ing, "qty": Decimal(100)}]
    v1 = services.create_version(recipe, {"yield_g": Decimal(100)}, lines, user)
    v2 = services.create_version(recipe, {"yield_g": Decimal(90)}, lines, user)
    assert (v1.no, v2.no) == (1, 2) and v1.lines.count() == 1

    services.submit_version(v1, user)
    rejected = services.reject_version(v1, user, "замало цукру")
    assert rejected.status == "DRAFT" and "замало цукру" in rejected.comment

    services.submit_version(v1, user)
    services.approve_version(v1, user)
    services.submit_version(v2, user)
    services.approve_version(v2, user)
    v1.refresh_from_db()
    assert v1.status == "SUPERSEDED" and recipe.current_version().no == 2

    with pytest.raises(DomainError):
        services.update_version(v2, {"yield_g": Decimal(1)}, None, user)
    with pytest.raises(DomainError):
        services.delete_version(v2, user)
    with pytest.raises(DomainError):
        services.approve_version(v2, user)
    with pytest.raises(DomainError):
        services.reject_version(v2, user)
    assert AuditLog.objects.filter(action="approve").count() == 2


def test_submit_blocked_by_empty_composition():
    v = VersionFactory()
    with pytest.raises(DomainError) as e:
        services.submit_version(v, UserFactory())
    assert "порожній склад" in e.value.details


def test_draft_can_be_deleted_and_copied():
    user = UserFactory()
    line = LineFactory()
    copy = services.copy_version(line.version, user)
    assert copy.no == line.version.no + 1 and copy.lines.count() == 1
    services.delete_version(copy, user)
    assert not RecipeVersion.objects.filter(pk=copy.pk).exists()


def test_cycle_message_has_names():
    user = UserFactory()
    a = priced_semi(name="Крем")
    b = RecipeFactory(name="Начинка")
    services.create_version(b, {"yield_g": Decimal(100)}, [{"type": "SEMI", "semi": a, "qty": Decimal(10)}], user)
    with pytest.raises(DomainError, match="Крем → Начинка → Крем"):
        services.check_lines(a, [{"type": "SEMI", "semi": b}])
    with pytest.raises(DomainError, match="саму себе"):
        services.check_lines(a, [{"type": "SEMI", "semi": a}])


def test_current_version_lab_takes_drafts():
    r = RecipeFactory(scope="LAB", status="IDEA")
    VersionFactory(recipe=r, no=1, status="APPROVED")
    VersionFactory(recipe=r, no=2, status="DRAFT")
    assert r.current_version().no == 2
    assert Recipe(name="x").pk is None


def test_issue_text():
    assert issue_text("2:price_missing") == "рядок 2: немає ціни"
    assert issue_text("cycle:1>2>1") == "цикл у складі"
    assert issue_text("unknown") == "unknown"


def test_seed_demo_is_idempotent():
    call_command("seed_demo")
    call_command("seed_demo")
    assert Recipe.objects.filter(name="Торт «Еталон»").count() == 1
    assert Price.objects.filter(supplier="Демо-постачальник").count() == 7


@pytest.mark.django_db(databases=["default", "analytics"])
def test_snapshot_task_writes_rows():
    from apps.analytics.models import RecipeCostSnapshot
    from apps.analytics.tasks import snapshot_recipe_costs

    priced_semi()
    assert snapshot_recipe_costs() == 1
    (snap,) = RecipeCostSnapshot.objects.all()
    assert snap.cost_per_kg == Decimal("40.0000") and snap.complete


def test_seed_load_builds_costable_recipes_once():
    call_command("seed_load", ingredients=20, semis=5, products=10, users=2)
    call_command("seed_load", ingredients=20, semis=5, products=10, users=3)
    assert User.objects.filter(username__startswith="loadtech").count() == 3
    assert User.objects.get(username="loadecon002").check_password("load12345")
    assert Recipe.objects.filter(name__startswith="Н-").count() == 15
    product = Recipe.objects.filter(name__startswith="Н-виріб").first()
    assert product is not None
    lines = product.versions.get().lines.all()
    assert {ln.type for ln in lines} == {"SEMI", "RAW", "PACK"}

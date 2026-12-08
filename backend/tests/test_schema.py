"""OpenAPI-схема — контракт для типів фронтенду (frontend/src/api/schema.d.ts)."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from django.core.management import call_command

pytestmark = pytest.mark.django_db

COMMITTED = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.yaml"


def _generate(tmp_path: Path) -> dict[str, Any]:
    out = tmp_path / "openapi.yaml"
    call_command("spectacular", "--file", str(out), "--fail-on-warn")
    schema: dict[str, Any] = yaml.safe_load(out.read_text(encoding="utf-8"))
    return schema


def test_schema_has_no_warnings_and_matches_committed(tmp_path: Path) -> None:
    schema = _generate(tmp_path)
    assert COMMITTED.exists(), "docs/api/openapi.yaml відсутній: make api-types"
    committed = yaml.safe_load(COMMITTED.read_text(encoding="utf-8"))
    assert schema == committed, "Схема API змінилась: оновіть її й типи фронтенду (make api-types)"


def test_responses_are_complete_and_hidden_prices_nullable(tmp_path: Path) -> None:
    comps = _generate(tmp_path)["components"]["schemas"]
    ing = comps["Ingredient"]
    assert set(ing["required"]) == set(ing["properties"])  # the server always returns every field
    assert ing["properties"]["allergens"]["type"] == "array"
    assert "required" not in comps["PatchedIngredientRequest"]
    assert comps["Recipe"]["properties"]["current_version"]["allOf"][0]["$ref"].endswith("/CurrentVersion")


@pytest.mark.parametrize(
    ("url", "payload", "field"),
    [
        ("/api/ingredients/", {"name": "Горіх", "unit": "kg", "allergens": "NUTS"}, "allergens"),
        ("/api/ingredients/", {"name": "Горіх", "unit": "kg", "allergens": ["ВИГАДКА"]}, "allergens"),
        ("/api/recipes/", {"name": "Торт", "kind": "PRODUCT", "may_contain": ["ВИГАДКА"]}, "may_contain"),
        ("/api/recipes/", {"name": "Торт", "kind": "PRODUCT", "may_contain": "NUTS"}, "may_contain"),
    ],
)
def test_allergen_lists_are_validated(
    make_client: Callable[..., Any], url: str, payload: dict[str, Any], field: str
) -> None:
    r = make_client().post(url, payload, format="json")
    assert r.status_code == 400 and field in r.data

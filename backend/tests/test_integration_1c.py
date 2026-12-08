"""Exchange with 1C: JSON import (dry run, idempotent re-run, errors), HTTP pull, permissions."""

import json
from decimal import Decimal as D
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.catalog.models import Ingredient, Price
from apps.core.exceptions import DomainError
from apps.integration_1c import services
from apps.integration_1c.models import ExchangeLog
from apps.integration_1c.tasks import pull_from_1c

from .factories import IngredientFactory, RecipeFactory, UserFactory

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()
G = {"flour": "a1b2-flour", "sugar": "a1b2-sugar", "cake": "a1b2-cake"}


def payload(**extra):
    data = {
        "format": "cakeerp-1c/1",
        "items": [
            {"guid": G["flour"], "name": "Борошно пшеничне в/г", "unit": "кг", "kind": "RAW"},
            {"guid": G["sugar"], "name": "Цукор", "unit": "кг"},
            {"guid": G["cake"], "name": "Торт Наполеон", "kind": "PRODUCT", "price_sale": "450,50"},
            {"guid": "bad", "name": "", "unit": "кг"},
            {"guid": "x-unit", "name": "Стрічка", "unit": "тонна", "kind": "PACK"},
        ],
        "receipts": [
            {
                "guid": "r1", "number": "ПН-77", "date": "2026-11-20", "supplier": "Млин",
                "lines": [{"item_guid": G["flour"], "qty": "50", "sum": "1525"}, {"item_guid": "nope", "qty": 1, "sum": 1}],
            }
        ],
    }  # fmt: skip
    data.update(extra)
    return data


def test_import_dry_run_then_real_then_repeat():
    user = UserFactory()
    cake = RecipeFactory(name="Торт Наполеон", kind="PRODUCT")
    old = IngredientFactory(name="Цукор", unit="kg", kind="PACK")  # linked by name, gets the GUID

    dry = services.run_import(payload(), user, dry_run=True)
    assert dry.status == "DRY_RUN" and dry.stats["items"]["created"] == 2 and dry.stats["prices"]["created"] == 1
    assert not Ingredient.objects.filter(external_id=G["flour"]).exists()  # nothing was saved

    real = services.run_import(payload(), user)
    assert real.status == "PARTIAL" and len(real.errors) == 3  # empty name, unknown unit (kept as pcs), unknown item
    assert real.stats["items"] == {"created": 2, "linked": 1, "updated": 1, "errors": 2}
    assert real.stats["products"] == {"linked": 1, "updated": 1}
    old.refresh_from_db()
    cake.refresh_from_db()
    assert old.external_id == G["sugar"] and old.name == "Цукор" and cake.actual_price == D("450.5000")
    price = Price.objects.get(source="1C")
    assert (price.price, price.supplier, price.doc) == (D("30.5000"), "Млин", "1С ПН-77")

    again = services.run_import(payload(), user)
    assert again.stats["prices"] == {"unchanged": 1, "errors": 1} and again.stats["items"]["unchanged"] == 3
    assert Price.objects.filter(source="1C").count() == 1


def test_unit_change_is_applied():
    user = UserFactory()
    flour = IngredientFactory(name="Борошно", unit="kg", external_id=G["flour"])
    res = services.run_import(
        {"format": "cakeerp-1c/1", "items": [{"guid": G["flour"], "name": "Борошно", "unit": "г"}]}, user
    )
    assert res.stats["items"] == {"updated": 1}
    flour.refresh_from_db()
    assert flour.unit == "g"


def test_parse_rejects_bad_files():
    for raw, msg in [
        (b"\xff\xfe", "JSON"),
        (b"[]", "формат"),
        (json.dumps({"format": "other"}).encode(), "формат"),
        (json.dumps({"format": "cakeerp-1c/1", "items": {}}).encode(), "списком"),
    ]:
        with pytest.raises(DomainError, match=msg):
            services.parse(raw)
    assert services.parse(("﻿" + json.dumps({"format": "cakeerp-1c/1"})).encode())["format"] == "cakeerp-1c/1"


def test_api_import_and_log(make_client):
    c = make_client("ECONOMIST")
    f = SimpleUploadedFile("1c.json", json.dumps(payload()).encode(), content_type="application/json")
    res = c.post("/api/integration/1c/import/?dry_run=1", {"file": f}, format="multipart")
    assert res.status_code == 201 and res.data["status"] == "DRY_RUN" and res.data["status_title"] == "Перевірка"
    assert c.post("/api/integration/1c/import/", {}, format="multipart").status_code == 400

    log = c.get("/api/integration/1c/log/").data["results"]
    assert [e["direction"] for e in log] == ["IMPORT"] and log[0]["status"] == "DRY_RUN"
    st = c.get("/api/integration/1c/status/").data
    assert st["http_configured"] is False and st["push_configured"] is False and st["format"] == "cakeerp-1c/1"
    assert st["last_push"] is None and st["unmatched"] == Ingredient.objects.filter(external_id="").count()
    assert make_client("TECHNOLOGIST").get("/api/integration/1c/log/").status_code == 403
    assert make_client("PRODUCTION").post("/api/integration/1c/pull/").status_code == 403


def test_http_pull_and_schedule(make_client, settings):
    c = make_client("ADMIN")
    assert c.post("/api/integration/1c/pull/").status_code == 400  # not configured
    assert pull_from_1c() == "skipped: ONEC_URL is not set"
    settings.ONEC_URL, settings.ONEC_USER, settings.ONEC_PASSWORD = "https://1c.local/hs/erp", "erp", "secret"
    body = json.dumps(payload()).encode()
    with mock.patch("urllib.request.urlopen") as op:
        op.return_value.__enter__.return_value.read.return_value = body
        res = c.post("/api/integration/1c/pull/?dry_run=1")
        req = op.call_args.args[0]
        assert req.get_header("Authorization").startswith("Basic ") and res.data["source"] == "HTTP"
        assert res.data["filename"] == "HTTP-сервіс 1С (1c.local)"  # never the URL itself
        assert pull_from_1c() == "PARTIAL"
    assert ExchangeLog.objects.filter(source="SCHEDULE").count() == 1
    with mock.patch("urllib.request.urlopen", side_effect=OSError("timeout")):
        assert "недоступна" in c.post("/api/integration/1c/pull/").data["detail"]


def test_rows_that_are_not_objects_are_row_errors():
    user = UserFactory()
    data = {"format": "cakeerp-1c/1", "items": ["abc", {"guid": G["flour"], "name": "Борошно", "unit": "кг"}],
            "receipts": [{"number": "1", "date": "2026-12-01", "supplier": "x", "lines": ["oops"]}]}  # fmt: skip
    res = services.run_import(data, user)
    assert res.stats["items"] == {"errors": 1, "created": 1}
    assert any("об'єктом" in e for e in res.errors)


def test_same_remark_is_kept_and_counted_once():
    res = services.Result()
    for _ in range(3):
        res.error("semis", "«Крем»: невідома маса 1 шт напівфабрикату")
    res.error("semis", "«Бісквіт»: невідома маса 1 шт напівфабрикату")
    assert res.errors == ["«Крем»: невідома маса 1 шт напівфабрикату", "«Бісквіт»: невідома маса 1 шт напівфабрикату"]
    assert res.as_json() == {"semis": {"errors": 2}}

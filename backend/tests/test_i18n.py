"""API messages follow Accept-Language: Ukrainian by default, English as the second language."""

import pytest
from django.core.management import call_command

from apps.core import po

pytestmark = pytest.mark.django_db


def test_every_backend_string_has_an_english_translation_and_mo_is_fresh():
    assert po.problems() == []
    call_command("translations", "check")


def test_po_round_trip_keeps_quotes_and_placeholders(tmp_path):
    path = tmp_path / "x.po"
    po.write_po({'«{name}» — "лапки"': '"{name}" — "quotes"'}, path)
    assert po.read_po(path) == {'«{name}» — "лапки"': '"{name}" — "quotes"'}


def test_domain_error_in_english(make_client):
    admin = make_client()
    r = admin.post("/api/recipes/", {"name": "Торт", "kind": "PRODUCT"}, format="json")
    assert r.status_code == 201
    v = admin.post("/api/recipe-versions/", {"recipe": r.data["id"], "yield_g": "1000", "lines": []}, format="json")
    assert v.status_code == 201
    uk = admin.post(f"/api/recipe-versions/{v.data['id']}/approve/")
    en = admin.post(f"/api/recipe-versions/{v.data['id']}/approve/", HTTP_ACCEPT_LANGUAGE="en")
    assert uk.status_code == en.status_code == 400
    assert uk.data["detail"] == "Затвердити можна лише версію на погодженні."
    assert en.data["detail"] == "Only a version pending approval can be approved."


def test_choice_titles_and_auth_errors_in_english(make_client):
    anon = make_client().__class__()
    r = anon.get("/api/ingredients/", HTTP_ACCEPT_LANGUAGE="en")
    assert r.status_code == 401
    assert "credentials" in str(r.data["detail"]).lower()
    dic = make_client().get("/api/dictionaries/", HTTP_ACCEPT_LANGUAGE="en")
    assert dic.status_code == 200
    assert "Eggs" in str(dic.data) and "Яйця" not in str(dic.data)
    assert "Яйця" in str(make_client().get("/api/dictionaries/").data)


def test_saved_texts_stay_in_the_main_language(make_client):
    """An English-speaking user must not leave English text in shared records (exchange log, comments)."""
    from django.utils import translation

    from apps.core.models import User
    from apps.integration_1c import services

    user = User.objects.create_user(username="en-user", password="pass12345", role="ADMIN")
    with translation.override("en"):
        entry = services.run_import({"format": services.FORMAT, "items": [{"guid": "g1"}]}, user, dry_run=True)
    assert entry.errors and all("ТМЦ, рядок" in e for e in entry.errors)


def test_admin_speaks_the_profile_language_not_the_browser_one(client, db):
    """Адмінка відкривається мовою з профілю: англійський браузер не перемикає її на англійську."""
    from apps.core.models import User

    user = User.objects.create_superuser(username="boss", password="pass12345", role="ADMIN")
    client.force_login(user)
    resp = client.get("/admin/", HTTP_ACCEPT_LANGUAGE="en-US,en;q=0.9")
    assert resp["Content-Language"] == "uk"
    assert "Users" not in resp.content.decode()

    user.language = "en"
    user.save(update_fields=["language"])
    assert client.get("/admin/", HTTP_ACCEPT_LANGUAGE="uk")["Content-Language"] == "en"


def test_api_still_follows_accept_language(make_client):
    """API, як і раніше, відповідає мовою з Accept-Language (перемикач UA/EN у фронтенді)."""
    from django.utils import translation

    c = make_client()
    with translation.override("uk"):  # LocaleMiddleware leaves "en" active for the next tests otherwise
        assert c.get("/api/nope/", HTTP_ACCEPT_LANGUAGE="en")["Content-Language"] == "en"

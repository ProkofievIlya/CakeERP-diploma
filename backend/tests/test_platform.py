"""Інфраструктура: журнал запитів, кеш з інвалідацією, email-сповіщення, async-лічильники."""

import logging
from datetime import date, timedelta
from decimal import Decimal as D
from smtplib import SMTPException, SMTPRecipientsRefused
from typing import Any
from unittest import mock

import pytest
from celery.exceptions import Retry
from django.core.mail import EmailMessage
from django.test import Client
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from apps.analytics import tasks as analytics_tasks
from apps.catalog.models import Price
from apps.core.cache import cached, invalidate
from apps.core.models import Notification, User
from apps.core.services import notify
from apps.core.tasks import MailServerDown, email_notifications
from apps.recipes.models import Recipe, RecipeVersion

from .factories import IngredientFactory

pytestmark = pytest.mark.django_db


# --- request log -----------------------------------------------------------------------------------------------


def test_request_log_has_id_user_and_duration(make_client: Any, caplog: pytest.LogCaptureFixture) -> None:
    c = make_client("VIEWER")
    with caplog.at_level(logging.INFO, logger="apps.request"):
        r = c.get("/api/me/", HTTP_X_REQUEST_ID="abc-123")
    assert r["X-Request-ID"] == "abc-123"
    line = caplog.records[-1].getMessage()
    assert line.startswith("GET /api/me/ 200 ") and f"user={c.user.pk} id=abc-123" in line


def test_request_log_replaces_unsafe_id_and_skips_health(client: Any, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="apps.request"):
        r = client.get("/api/me/", HTTP_X_REQUEST_ID="evil\nINFO forged line")
        client.get("/api/health/")
    assert r.status_code == 401 and "forged" not in r["X-Request-ID"] and len(r["X-Request-ID"]) == 12
    assert [rec.getMessage().split()[1] for rec in caplog.records if rec.name == "apps.request"] == ["/api/me/"]


def test_slow_and_failed_requests_are_warnings(
    make_client: Any, caplog: pytest.LogCaptureFixture, settings: Any
) -> None:
    settings.SLOW_REQUEST_MS = 0
    with caplog.at_level(logging.INFO, logger="apps.request"):
        make_client().get("/api/me/")
    assert caplog.records[-1].levelno == logging.WARNING


# --- cache -----------------------------------------------------------------------------------------------------


def test_cached_computes_once_until_invalidated() -> None:
    calls: list[int] = []

    def compute() -> int:
        calls.append(1)
        return len(calls)

    assert cached("space", ("a", 1), 60, compute) == 1
    assert cached("space", ("a", 1), 60, compute) == 1  # hit
    assert cached("space", ("a", 2), 60, compute) == 2  # other parameters: other key
    invalidate("space")
    assert cached("space", ("a", 1), 60, compute) == 3
    assert cached("other", ("a", 1), 60, compute) == 4 and len(calls) == 4


def test_cached_does_not_store_a_failure() -> None:
    with pytest.raises(RuntimeError):
        cached("space", ("x",), 60, mock.Mock(side_effect=RuntimeError))
    assert cached("space", ("x",), 60, lambda: "ok") == "ok"


def test_dictionaries_are_cached_per_language(make_client: Any) -> None:
    c = make_client("VIEWER")
    assert c.get("/api/dictionaries/", HTTP_ACCEPT_LANGUAGE="uk").data["allergens"]["EGGS"] == "Яйця"
    assert c.get("/api/dictionaries/", HTTP_ACCEPT_LANGUAGE="en").data["allergens"]["EGGS"] == "Eggs"
    with mock.patch("apps.catalog.views.ALLERGENS", {"EGGS": "змінено"}):
        assert c.get("/api/dictionaries/", HTTP_ACCEPT_LANGUAGE="uk").data["allergens"]["EGGS"] == "Яйця"  # from cache


@pytest.mark.django_db(databases=["default", "analytics"])
def test_reports_are_cached_until_the_exporter_brings_new_data(make_client: Any) -> None:
    c = make_client("HEAD_TECHNOLOGIST")
    rows = [{"date": date(2026, 12, 1), "price": D("10.00"), "min_price": D(10), "max_price": D(10)}]
    with mock.patch("apps.analytics.reports.price_history", return_value=rows) as report:
        report.__name__ = "price_history"
        url = "/api/analytics/price-history/?ingredient=1&days=30"
        assert c.get(url).status_code == 200 and c.get(url).status_code == 200
        assert report.call_count == 1  # the second answer came from the cache
        c.get("/api/analytics/price-history/?ingredient=1&days=60")
        assert report.call_count == 2  # another period is another key
        with mock.patch.object(analytics_tasks, "flush_outbox", return_value=0):
            analytics_tasks.export_analytics()
        c.get(url)
        assert report.call_count == 2  # nothing new was exported: the cache stays
        with mock.patch.object(analytics_tasks, "flush_outbox", return_value=3):
            analytics_tasks.export_analytics()
        c.get(url)
        assert report.call_count == 3  # new events in the analytics database: recomputed


@pytest.mark.django_db(databases=["default", "analytics"])
def test_report_failure_is_not_cached(make_client: Any) -> None:
    c = make_client("HEAD_TECHNOLOGIST")
    with mock.patch("apps.analytics.reports.price_changes", side_effect=ConnectionError) as report:
        report.__name__ = "price_changes"
        assert c.get("/api/analytics/changes/").status_code == 503
    with (
        mock.patch("apps.analytics.reports.price_changes", return_value=[]) as report,
        mock.patch("apps.analytics.reports.cost_changes", return_value=[]) as costs,
    ):
        report.__name__, costs.__name__ = "price_changes", "cost_changes"
        assert c.get("/api/analytics/changes/").status_code == 200


# --- e-mail ----------------------------------------------------------------------------------------------------


def _user(role: str, email: str, **kw: Any) -> User:
    return User.objects.create_user(
        username=email or f"{role}-no-mail", password="pass12345", role=role, email=email, **kw
    )


def test_important_notifications_are_emailed_once_to_the_role(mailoutbox: list[Any], settings: Any) -> None:
    settings.SITE_URL = "https://erp.example.com/"
    _user("TECHNOLOGIST", "a@example.com")
    _user("TECHNOLOGIST", "b@example.com")
    _user("TECHNOLOGIST", "")  # no address: skipped
    _user("TECHNOLOGIST", "fired@example.com", is_active=False)
    _user("ECONOMIST", "sales@example.com")
    notify(["TECHNOLOGIST"], "k1", "Партія спливає", "Молоко, 5 кг", level="WARNING", link="/recipes")
    notify(["TECHNOLOGIST"], "k2", "Довідка", level="INFO")  # informational: stays in the app only
    assert email_notifications() == 2
    assert sorted(m.to[0] for m in mailoutbox) == ["a@example.com", "b@example.com"]
    assert all(len(m.to) == 1 for m in mailoutbox)  # readers do not see each other's addresses
    m = mailoutbox[0]
    assert m.subject == "CakeERP: Партія спливає" and "Молоко, 5 кг" in m.body
    assert "https://erp.example.com/recipes" in m.body
    assert email_notifications() == 0 and len(mailoutbox) == 2  # idempotent
    assert Notification.objects.get(key="k2:TECHNOLOGIST").emailed_at is None


def test_notification_without_readers_is_closed_not_retried(mailoutbox: list[Any]) -> None:
    notify(["HEAD_TECHNOLOGIST"], "k", "Борг прострочено", level="DANGER")
    assert email_notifications() == 0 and not mailoutbox
    assert Notification.objects.get().emailed_at is not None


def test_mail_server_failure_keeps_the_notification_for_a_retry(mailoutbox: list[Any]) -> None:
    _user("HEAD_TECHNOLOGIST", "d@example.com")
    notify(["HEAD_TECHNOLOGIST"], "k", "Борг прострочено", level="DANGER")
    with (
        mock.patch("apps.core.tasks.EmailMessage.send", side_effect=SMTPException("down")),
        pytest.raises((Retry, MailServerDown)),
    ):
        email_notifications()
    assert Notification.objects.get().emailed_at is None
    assert email_notifications() == 1 and len(mailoutbox) == 1


def test_one_refused_address_does_not_block_or_duplicate(mailoutbox: list[Any]) -> None:
    _user("HEAD_TECHNOLOGIST", "bad@example.com")
    _user("HEAD_TECHNOLOGIST", "ok@example.com")
    notify(["HEAD_TECHNOLOGIST"], "k1", "Борг\nпрострочено", level="DANGER")
    notify(["HEAD_TECHNOLOGIST"], "k2", "Каса", level="WARNING")
    real = EmailMessage.send

    def send(self: EmailMessage, fail_silently: bool = False) -> int:
        if self.to == ["bad@example.com"]:
            raise SMTPRecipientsRefused({})
        return real(self, fail_silently)

    with mock.patch("apps.core.tasks.EmailMessage.send", send):
        assert email_notifications() == 2  # both notifications reach the good address
    assert [m.subject for m in mailoutbox] == ["CakeERP: Борг прострочено", "CakeERP: Каса"]
    assert email_notifications() == 0 and len(mailoutbox) == 2  # nothing is sent twice


def test_old_notifications_are_not_emailed(mailoutbox: list[Any]) -> None:
    _user("HEAD_TECHNOLOGIST", "d@example.com")
    notify(["HEAD_TECHNOLOGIST"], "k", "Давній борг", level="DANGER")
    Notification.objects.update(created_at=timezone.now() - timedelta(days=3))
    assert email_notifications() == 0 and not mailoutbox


def test_counters_are_throttled_and_log_the_user(caplog: pytest.LogCaptureFixture) -> None:
    user = _user("TECHNOLOGIST", "s@example.com")
    client = Client()
    client.force_login(user)
    with caplog.at_level("INFO", logger="apps.request"):
        assert client.get("/api/counters/").status_code == 200
    assert f"user={user.pk}" in caplog.text
    with mock.patch("apps.core.async_views.UserThrottle.allow_request", return_value=False):
        assert client.get("/api/counters/").status_code == 429


def test_request_log_escapes_line_breaks_in_the_path(client: Client, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("INFO", logger="apps.request"):
        client.get("/api/x%0AFAKE/")
    line = next(r.getMessage() for r in caplog.records if r.name == "apps.request")
    assert "\n" not in line and "%0AFAKE" in line


# --- async counters --------------------------------------------------------------------------------------------


def _bearer(user: User) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(user)}"}


@pytest.mark.django_db(transaction=True)
def test_counters_for_the_current_user(client: Any) -> None:
    tech = _user("HEAD_TECHNOLOGIST", "t@example.com")
    viewer = _user("VIEWER", "v@example.com")
    notify(["HEAD_TECHNOLOGIST", "VIEWER"], "n1", "Раз")
    notify(["HEAD_TECHNOLOGIST"], "n2", "Два")
    Notification.objects.get(key="n1:HEAD_TECHNOLOGIST").read_by.add(tech)
    IngredientFactory()  # no price, no nutrition
    priced = IngredientFactory(protein=D(1))
    Price.objects.create(ingredient=priced, date=date.today(), price=D(10))
    recipe = Recipe.objects.create(name="Торт", kind="PRODUCT")
    RecipeVersion.objects.create(recipe=recipe, no=1, status="PENDING", yield_g=D("1000"))

    assert client.get("/api/counters/", **_bearer(tech)).json() == {
        "unread": 1, "no_price": 1, "no_nutrition": 1, "pending_versions": 1,
    }  # fmt: skip
    assert client.get("/api/counters/", **_bearer(viewer)).json() == {"unread": 1, "no_price": 1, "no_nutrition": 1}


@pytest.mark.django_db(transaction=True)
def test_counters_require_authentication(client: Any) -> None:
    assert client.get("/api/counters/").status_code == 401
    assert client.get("/api/counters/", HTTP_AUTHORIZATION="Bearer broken").status_code == 401
    inactive = _user("VIEWER", "x@example.com", is_active=False)
    assert client.get("/api/counters/", **_bearer(inactive)).status_code == 401
    assert client.post("/api/counters/", **_bearer(_user("VIEWER", "y@example.com"))).status_code == 405


@pytest.mark.django_db(transaction=True)
def test_superuser_sees_an_event_once_not_a_copy_per_role(client: Any) -> None:
    admin = User.objects.create_superuser(username="root", password="pass12345", role="ADMIN", email="r@example.com")
    tech = _user("HEAD_TECHNOLOGIST", "t2@example.com")
    notify(["ADMIN", "HEAD_TECHNOLOGIST", "ECONOMIST"], "exchange:1", "Обмін з 1С: зауважень — 3")
    notify(["HEAD_TECHNOLOGIST"], "drafts:1", "Нові чернетки")

    titles = [n["title"] for n in client.get("/api/notifications/", **_bearer(admin)).json()["results"]]
    assert sorted(titles) == ["Нові чернетки", "Обмін з 1С: зауважень — 3"]
    assert client.get("/api/counters/", **_bearer(admin)).json()["unread"] == 2
    # a role still sees its own copy, and reading it does not hide the event from the administrator
    assert len(client.get("/api/notifications/", **_bearer(tech)).json()["results"]) == 2
    Notification.objects.get(key="exchange:1:HEAD_TECHNOLOGIST").read_by.add(tech)
    assert client.get("/api/counters/", **_bearer(admin)).json()["unread"] == 2


@pytest.mark.django_db
def test_live_event_reaches_superusers_once_per_notification() -> None:
    with mock.patch("apps.core.services.live.notification") as sent:
        notify(["ADMIN", "HEAD_TECHNOLOGIST", "ECONOMIST"], "exchange:2", "Обмін")
    assert [c.kwargs["superusers"] for c in sent.call_args_list] == [True, False, False]

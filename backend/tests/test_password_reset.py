"""Password reset by e-mail: server-rendered Django forms (templates, validation, a limit, one-time links)."""

import re
from unittest import mock

import pytest
from django.core import mail
from django.test import Client

from apps.core import forms
from apps.core.models import AuditLog

from .factories import UserFactory

pytestmark = pytest.mark.django_db
URL = "/api/account/password-reset/"


@pytest.fixture(autouse=True)
def mail_now():
    """Celery is not running in tests: the letter task runs at once."""
    with mock.patch.object(forms.send_email, "delay", side_effect=lambda *a: forms.send_email(*a)):
        yield


def _link() -> str:
    m = re.search(r"https?://[^/\s]+(/api/account/reset/[^\s]+/)", mail.outbox[-1].body)
    assert m, mail.outbox[-1].body
    return m.group(1)


def test_full_reset_flow(settings):
    settings.SITE_URL = "https://cakeerp.example.com"
    user = UserFactory(username="olena", email="olena@example.com", first_name="Олена")
    c = Client()
    page = c.get(URL)
    assert page.status_code == 200
    assert "Відновлення пароля" in page.content.decode() and "csrfmiddlewaretoken" in page.content.decode()
    res = c.post(URL, {"email": "OLENA@example.com"})
    assert res.status_code == 302 and res.url == "/api/account/password-reset/sent/"
    assert len(mail.outbox) == 1
    letter = mail.outbox[0]
    assert letter.to == ["olena@example.com"] and letter.subject == "CakeERP: відновлення пароля"
    assert "Олена" in letter.body and "https://cakeerp.example.com/api/account/reset/" in letter.body

    form = c.get(_link(), follow=True)
    assert form.status_code == 200 and "olena" in form.content.decode()
    set_url = form.redirect_chain[-1][0]
    # validation: different passwords, then a too simple one
    bad = c.post(set_url, {"new_password1": "Kremovyi-tort-77", "new_password2": "Kremovyi-tort-78"})
    assert bad.status_code == 200 and 'class="errors"' in bad.content.decode()
    weak = c.post(set_url, {"new_password1": "12345678", "new_password2": "12345678"})
    assert weak.status_code == 200 and 'class="errors"' in weak.content.decode()
    ok = c.post(set_url, {"new_password1": "Kremovyi-tort-77", "new_password2": "Kremovyi-tort-77"})
    assert ok.status_code == 302 and ok.url == "/api/account/reset/done/"
    user.refresh_from_db()
    assert user.check_password("Kremovyi-tort-77")
    assert AuditLog.objects.filter(action="password_reset", entity_id=user.pk).exists()
    assert "Пароль змінено" in c.get(ok.url).content.decode()
    # the link works only once
    again = Client().get(_link(), follow=True)
    assert "Посилання недійсне" in again.content.decode()


def test_unknown_email_looks_the_same_and_sends_nothing():
    res = Client().post(URL, {"email": "nobody@example.com"})
    assert res.status_code == 302 and res.url.endswith("/sent/")
    assert mail.outbox == []


def test_invalid_email_and_the_hourly_limit(settings):
    settings.PASSWORD_RESET_PER_HOUR = 2
    UserFactory(email="olena@example.com")
    c = Client()
    bad = c.post(URL, {"email": "not-an-email"})
    assert bad.status_code == 200 and 'class="errors"' in bad.content.decode()
    for _ in range(2):
        assert c.post(URL, {"email": "olena@example.com"}).status_code == 302
    limited = c.post(URL, {"email": "olena@example.com"})
    assert limited.status_code == 200 and "Забагато запитів" in limited.content.decode()
    assert len(mail.outbox) == 2


def test_pages_follow_the_language():
    page = Client().get(URL, HTTP_ACCEPT_LANGUAGE="en")
    assert "Password reset" in page.content.decode()


def test_mail_task_retries_when_the_server_is_down():
    with (
        mock.patch.object(forms.send_email, "retry", side_effect=RuntimeError("retry")) as retry,
        mock.patch("apps.core.tasks.EmailMessage.send", side_effect=OSError("down")),
        pytest.raises(RuntimeError),
    ):
        forms.send_email("s", "b", ["a@example.com"])
    assert retry.called

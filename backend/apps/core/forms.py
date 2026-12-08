"""Django-форми відновлення пароля за листом (серверні сторінки, apps/core/account.py).

Це звичайні форми Django з валідацією на сервері: поле пошти, ліміт запитів, два однакові нові паролі, що
проходять AUTH_PASSWORD_VALIDATORS. Лист іде через Celery (tasks.send_email), а посилання в ньому — на
SITE_URL, бо запит приходить через проксі сайту, і власна адреса API в листі не потрібна.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.core.cache import cache
from django.template import loader
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l

from .audit import log
from .models import User
from .tasks import send_email

HOUR = 60 * 60


def _hit(key: str) -> int:
    """Лічильник спроб за годину в кеші (спільному для всіх процесів, якщо є Redis)."""
    cache.add(key, 0, HOUR)
    try:
        return cache.incr(key)
    except ValueError:  # the key expired between add and incr
        cache.set(key, 1, HOUR)
        return 1


class ResetRequestForm(PasswordResetForm):
    """Крок 1: пошта, на яку прийде посилання. Чи є така пошта в системі, форма не розкриває."""

    email = forms.EmailField(
        label=_l("Пошта"),
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True, "placeholder": "name@example.com"}),
        help_text=_l("Та, що вказана у вашому профілі CakeERP."),
    )

    def __init__(self, *args: Any, client: str = "", **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.client = client

    def clean_email(self) -> str:
        email = str(self.cleaned_data["email"]).strip().lower()
        limit = settings.PASSWORD_RESET_PER_HOUR
        # both the address and the visitor are limited: nobody floods a mailbox or probes many addresses
        if _hit(f"pwreset:email:{email}") > limit or _hit(f"pwreset:client:{self.client}") > limit * 4:
            raise forms.ValidationError(_("Забагато запитів. Спробуйте за годину."), code="throttled")
        return email

    def save(self, *args: Any, **kwargs: Any) -> None:
        site = urlsplit(settings.SITE_URL)
        if site.netloc:
            kwargs["domain_override"] = site.netloc
            kwargs["use_https"] = site.scheme == "https"
        super().save(*args, **kwargs)

    def send_mail(
        self,
        subject_template_name: str,
        email_template_name: str,
        context: dict[str, Any],
        from_email: str | None,
        to_email: str,
        html_email_template_name: str | None = None,
    ) -> None:
        """Лист рендериться зараз (мовою запиту), а надсилається в Celery."""
        subject = "".join(loader.render_to_string(subject_template_name, context).splitlines())
        body = loader.render_to_string(email_template_name, context)
        send_email.delay(subject, body, [to_email])


class NewPasswordForm(SetPasswordForm):
    """Крок 2: новий пароль двічі; перевірки складності — ті самі, що й під час зміни пароля в профілі."""

    new_password1 = forms.CharField(
        label=_l("Новий пароль"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "autofocus": True}),
        help_text=_l("Щонайменше 8 символів, не лише цифри й не схожий на логін."),
    )
    new_password2 = forms.CharField(
        label=_l("Новий пароль ще раз"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def save(self, commit: bool = True) -> User:
        user: User = super().save(commit)
        if commit:
            log(user, user, "password_reset")
        return user

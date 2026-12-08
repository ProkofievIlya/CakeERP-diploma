"""Серверні сторінки відновлення пароля (Django-шаблони й форми, без React): `/api/account/...`.

Шлях лежить під /api/, щоб сторінки відкривались з адреси сайту: Nginx і Caddy
проксіюють на бекенд саме /api/. Потік — вбудовані в'ю Django з нашими формами (apps/core/forms.py)
і шаблонами (templates/account/): запит → лист → посилання з токеном → новий пароль → вхід.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import views as auth
from django.urls import path, reverse_lazy

from .forms import NewPasswordForm, ResetRequestForm
from .throttling import client_ip


class ResetRequestView(auth.PasswordResetView):
    """Крок 1: форма пошти. Лист отримує лише активний користувач із паролем; відповідь та сама для будь-якої пошти."""

    form_class = ResetRequestForm
    template_name = "account/reset_request.html"
    email_template_name = "account/email/reset_body.txt"
    subject_template_name = "account/email/reset_subject.txt"
    success_url = reverse_lazy("password_reset_done")

    def get_form_kwargs(self) -> dict[str, Any]:
        kwargs = super().get_form_kwargs()
        kwargs["client"] = client_ip(self.request)
        return kwargs


class ResetSentView(auth.PasswordResetDoneView):
    template_name = "account/reset_sent.html"


class ResetConfirmView(auth.PasswordResetConfirmView):
    """Крок 2: посилання з листа (діє PASSWORD_RESET_TIMEOUT, типово 3 дні, і лише один раз)."""

    form_class = NewPasswordForm
    template_name = "account/reset_confirm.html"
    success_url = reverse_lazy("password_reset_complete")


class ResetDoneView(auth.PasswordResetCompleteView):
    template_name = "account/reset_done.html"


urlpatterns = [
    path("password-reset/", ResetRequestView.as_view(), name="password_reset"),
    path("password-reset/sent/", ResetSentView.as_view(), name="password_reset_done"),
    path("reset/<uidb64>/<token>/", ResetConfirmView.as_view(), name="password_reset_confirm"),
    path("reset/done/", ResetDoneView.as_view(), name="password_reset_complete"),
]

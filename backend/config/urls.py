"""Кореневі маршрути: API модулів, автентифікація (JWT, Google, відновлення пароля), схема OpenAPI, адмінка,
сторінки цеху на шаблонах, власні сторінки помилок 404/500 та інструменти розробника (лише в DEBUG).

WebSocket-маршрути — у config/asgi.py.
"""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework_simplejwt.views import TokenRefreshView

from apps.core.throttling import throttle_login_form
from apps.core.views import LoginView, auth_options, google_login, logout

# the Django admin sign-in form gets the same attempt limit as the API sign-in
admin.site.login = throttle_login_form(admin.site.login)  # type: ignore[method-assign]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/token/", LoginView.as_view(), name="token"),
    path("api/auth/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("api/auth/google/", google_login, name="google-login"),
    path("api/auth/logout/", logout, name="logout"),
    path("api/auth/options/", auth_options, name="auth-options"),
    # server-rendered Django forms: password reset by e-mail (apps/core/account.py)
    path("api/account/", include("apps.core.account")),
    # server-rendered pages for the production line (class-based views on Django templates)
    path("api/workshop/", include("apps.recipes.workshop")),
    path("api/", include("apps.core.urls")),
    path("api/", include("apps.catalog.urls")),
    path("api/", include("apps.recipes.urls")),
    path("api/", include("apps.trials.urls")),
    path("api/", include("apps.analytics.urls")),
    path("api/", include("apps.integration_1c.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]

if settings.DEV_TOOLS:  # django-debug-toolbar and django-silk, development only (config/settings.py)
    urlpatterns += [
        path("__debug__/", include("debug_toolbar.urls")),
        path("silk/", include("silk.urls", namespace="silk")),
    ]

handler404 = "apps.core.errors.page_not_found"
handler500 = "apps.core.errors.server_error"

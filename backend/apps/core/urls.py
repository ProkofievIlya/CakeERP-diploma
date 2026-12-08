"""Маршрути API ядра."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .async_views import counters
from .monitoring import metrics
from .views import (
    AuditLogViewSet,
    NotificationViewSet,
    UserViewSet,
    avatar_image,
    client_address,
    me,
    me_avatar,
    me_password,
    me_totp_disable,
    me_totp_enable,
    me_totp_setup,
)

router = DefaultRouter()
router.register("audit", AuditLogViewSet)
router.register("notifications", NotificationViewSet)
router.register("users", UserViewSet)
urlpatterns = [
    path("me/", me, name="me"),
    path("me/password/", me_password, name="me-password"),
    path("me/avatar/", me_avatar, name="me-avatar"),
    path("me/totp/setup/", me_totp_setup, name="me-totp-setup"),
    path("me/totp/enable/", me_totp_enable, name="me-totp-enable"),
    path("me/totp/disable/", me_totp_disable, name="me-totp-disable"),
    path("avatars/<str:token>/", avatar_image, name="avatar"),
    path("counters/", counters, name="counters"),
    path("metrics/", metrics, name="metrics"),
    path("client-address/", client_address, name="client-address"),
    *router.urls,
]

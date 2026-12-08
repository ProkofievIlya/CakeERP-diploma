"""API ядра: поточний користувач і профіль, керування користувачами, аватари, сповіщення, журнал аудиту."""

from typing import Any

import segno
from django.conf import settings
from django.db.models import Exists, OuterRef, QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.urls import reverse
from django.utils.translation import gettext as _
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import (
    action,
    api_view,
    authentication_classes,
    parser_classes,
    permission_classes,
    throttle_classes,
)
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView

from apps.core.typing import request_user

from . import avatars, exports, google, services
from .auth import revoke_refresh, token_pair
from .exceptions import DomainError
from .export import ExportMixin
from .models import AuditLog, Notification, User, UserAvatar
from .permissions import perm_required
from .selectors import visible_notifications
from .serializers import (
    AuditLogSerializer,
    AuthOptionsSerializer,
    ClientAddressSerializer,
    GoogleLoginSerializer,
    LogoutSerializer,
    MeSerializer,
    NotificationSerializer,
    PasswordChangeSerializer,
    PasswordSetSerializer,
    TokenPairSerializer,
    TotpCodeSerializer,
    TotpDisableSerializer,
    TotpSetupSerializer,
    UserCreateSerializer,
    UserSerializer,
)
from .throttling import ClientIpMixin, LoginThrottle, client_ip

_AVATAR_UPLOAD = {
    "multipart/form-data": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}
}


def _upload(request: Request) -> bytes:
    f = request.FILES.get("file")
    if f is None:
        raise DomainError(_("Оберіть зображення."), "file")
    data: bytes = f.read(avatars.MAX_BYTES + 1)
    return data


class GoogleLoginThrottle(ClientIpMixin, AnonRateThrottle):
    scope = "google_login"
    rate = "20/min"


class LoginView(TokenObtainPairView):
    """Вхід за логіном і паролем (пара JWT) з окремим лімітом спроб з однієї адреси (`THROTTLE_LOGIN`)."""

    throttle_classes = [LoginThrottle]


@extend_schema(responses=ClientAddressSerializer)
@api_view(["GET"])
@permission_classes([perm_required("admin")])
def client_address(request: Request) -> Response:
    """Адреса клієнта, як її бачить сервер, і сирі заголовки проксі: перевірка TRUSTED_PROXIES після деплою."""
    body = {
        "client_ip": client_ip(request),
        "remote_addr": request.META.get("REMOTE_ADDR", ""),
        "forwarded_for": request.META.get("HTTP_X_FORWARDED_FOR", ""),
        "trusted_proxies": settings.TRUSTED_PROXIES,
    }
    return Response(ClientAddressSerializer(body).data)


@extend_schema(responses=AuthOptionsSerializer, auth=[])
@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([])  # read on every sign-in page load: it must not use up the anonymous budget of sign-ins
def auth_options(request: Request) -> Response:
    """Способи входу: Client ID Google (null — кнопки Google немає) і адреса форми відновлення пароля."""
    body = {
        "google_client_id": settings.GOOGLE_CLIENT_ID or None,
        "password_reset_url": reverse("password_reset"),
    }
    return Response(AuthOptionsSerializer(body).data)


@extend_schema(request=GoogleLoginSerializer, responses=TokenPairSerializer, auth=[])
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([GoogleLoginThrottle])
def google_login(request: Request) -> Response:
    """Вхід через Google: ID-токен Google → пара JWT для наявного користувача з тією самою поштою."""
    ser = GoogleLoginSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    return Response(TokenPairSerializer(google.sign_in(ser.validated_data["credential"])).data)


@extend_schema(request=LogoutSerializer, responses={204: None}, auth=[])
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])  # the refresh token itself is the credential; signing out must work with an old access
def logout(request: Request) -> Response:
    """Вихід: токен оновлення заноситься в чорний список, тож і його копія більше не дасть нового токена доступу.

    Відповідь завжди 204 — навіть для недійсного чи вже відкликаного токена (вихід не може «не вдатися»)."""
    ser = LogoutSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    revoke_refresh(ser.validated_data["refresh"])
    return Response(status=204)


@extend_schema(methods=["GET"], responses=MeSerializer)
@extend_schema(methods=["PATCH"], request=MeSerializer, responses=MeSerializer)
@api_view(["GET", "PATCH"])
@permission_classes([perm_required("view")])  # every role edits the own profile
def me(request: Request) -> Response:
    """Власний профіль: GET — дані й права, PATCH — ПІБ, контакти, посада, мова, тема, сповіщення на email."""
    user = request_user(request)
    if request.method == "PATCH":
        ser = MeSerializer(user, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        user = services.update_profile(user, dict(ser.validated_data))
    return Response(MeSerializer(user).data)


@extend_schema(request=PasswordChangeSerializer, responses=TokenPairSerializer)
@api_view(["POST"])
@permission_classes([perm_required("view")])
def me_password(request: Request) -> Response:
    """Зміна власного пароля (потрібен поточний пароль). Інші сеанси завершуються, а цей отримує нову пару JWT."""
    ser = PasswordChangeSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    user = request_user(request)
    services.change_own_password(user, ser.validated_data["old_password"], ser.validated_data["new_password"])
    return Response(TokenPairSerializer(token_pair(user)).data)


@extend_schema(request=None, responses=TotpSetupSerializer)
@api_view(["POST"])
@permission_classes([perm_required("view")])
def me_totp_setup(request: Request) -> Response:
    """Крок 1 увімкнення двофакторного входу: новий секрет і QR-код для застосунку-автентифікатора."""
    uri = services.totp_setup(request_user(request))
    # a standalone SVG for <img src>: svg_inline() has no xmlns and a browser would not draw it as an image
    qr = segno.make(uri, error="m").svg_data_uri(scale=5, border=2, dark="#1f1915", light="#ffffff")
    return Response(TotpSetupSerializer({"secret": request_user(request).totp_secret, "uri": uri, "qr": qr}).data)


@extend_schema(request=TotpCodeSerializer, responses=MeSerializer)
@api_view(["POST"])
@permission_classes([perm_required("view")])
def me_totp_enable(request: Request) -> Response:
    """Крок 2: перший код із застосунку підтверджує, що телефон налаштовано; відтепер вхід потребує коду."""
    ser = TotpCodeSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    user = request_user(request)
    services.totp_enable(user, ser.validated_data["code"])
    user.refresh_from_db()
    return Response(MeSerializer(user).data)


@extend_schema(request=TotpDisableSerializer, responses=MeSerializer)
@api_view(["POST"])
@permission_classes([perm_required("view")])
def me_totp_disable(request: Request) -> Response:
    """Вимкнути власний двофакторний вхід (потрібен поточний пароль)."""
    ser = TotpDisableSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    user = request_user(request)
    services.totp_disable(user, ser.validated_data["password"])
    user.refresh_from_db()
    return Response(MeSerializer(user).data)


@extend_schema(methods=["POST"], request=_AVATAR_UPLOAD, responses=MeSerializer)
@extend_schema(methods=["DELETE"], responses=MeSerializer)
@api_view(["POST", "DELETE"])
@permission_classes([perm_required("view")])
@parser_classes([MultiPartParser])
def me_avatar(request: Request) -> Response:
    """Власний аватар: POST — завантажити (обрізаний у браузері; сервер ще раз нормалізує), DELETE — прибрати."""
    user = request_user(request)
    if request.method == "DELETE":
        user = services.remove_avatar(user, user)
    else:
        user = services.set_avatar(user, user, _upload(request))
    return Response(MeSerializer(user).data)


def avatar_image(request: HttpRequest, token: str) -> HttpResponse:
    """Картинка аватара за підписаним посиланням. Без JWT, бо `<img>` не надсилає заголовків;
    посилання не вгадати, а з новою версією аватара воно змінюється, тож кешується назавжди."""
    parsed = avatars.unsign(token)
    if parsed is None:
        raise Http404
    uid, version = parsed
    av = UserAvatar.objects.select_related("user").filter(user_id=uid).first()
    if av is None or av.user.avatar_updated_at is None or int(av.user.avatar_updated_at.timestamp()) != version:
        raise Http404
    resp = HttpResponse(bytes(av.data), content_type=av.content_type)
    resp["Cache-Control"] = "private, max-age=31536000, immutable"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


class UserViewSet(
    ExportMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Керування користувачами (лише ADMIN): список, створення, дані й роль, деактивація, пароль, аватар.

    Видалення немає: працівника деактивують, і його ім'я лишається в журналі дій і документах.
    """

    queryset = User.objects.order_by("-is_active", "last_name", "first_name", "username")
    read_perm = "admin"
    write_perm = "admin"
    export_specs = {"list": exports.USERS}
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    filterset_fields = ["role", "is_active"]
    search_fields = ["username", "first_name", "last_name", "patronymic", "email", "phone", "position"]
    ordering_fields = ["username", "last_name", "role", "last_login", "date_joined"]

    def get_serializer_class(self) -> type[BaseSerializer[Any]]:
        return UserCreateSerializer if self.action == "create" else UserSerializer

    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        ser = UserCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        password = data.pop("password")
        user = services.create_user(request_user(request), data, password)
        return Response(UserSerializer(user).data, status=201)

    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        target = self.get_object()
        ser = UserSerializer(target, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        user = services.update_user(request_user(request), target, dict(ser.validated_data))
        return Response(UserSerializer(user).data)

    @extend_schema(request=PasswordSetSerializer, responses={204: None})
    @action(detail=True, methods=["post"])
    def password(self, request: Request, pk: str | None = None) -> Response:
        """Задати користувачу новий пароль."""
        ser = PasswordSetSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.set_user_password(request_user(request), self.get_object(), ser.validated_data["password"])
        return Response(status=204)

    @extend_schema(request=None, responses=UserSerializer)
    @action(detail=True, methods=["post"], url_path="totp-reset")
    def totp_reset(self, request: Request, pk: str | None = None) -> Response:
        """Скинути двофакторний вхід (працівник загубив телефон): далі вхід лише паролем, доки не ввімкне знову."""
        target = self.get_object()
        services.totp_reset(request_user(request), target)
        target.refresh_from_db()
        return Response(UserSerializer(target).data)

    @extend_schema(methods=["POST"], request=_AVATAR_UPLOAD, responses=UserSerializer)
    @extend_schema(methods=["DELETE"], request=None, responses=UserSerializer)
    @action(detail=True, methods=["post", "delete"], parser_classes=[MultiPartParser])
    def avatar(self, request: Request, pk: str | None = None) -> Response:
        """Завантажити чи прибрати аватар користувача."""
        target = self.get_object()
        actor = request_user(request)
        if request.method == "DELETE":
            user = services.remove_avatar(actor, target)
        else:
            user = services.set_avatar(actor, target, _upload(request))
        return Response(UserSerializer(user).data)


class AuditLogViewSet(ExportMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user")
    serializer_class = AuditLogSerializer
    read_perm = "audit.view"
    export_specs = {"list": exports.AUDIT}
    filterset_fields = ["entity", "entity_id", "action", "user"]


class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    """Сповіщення для ролі користувача; ?unread=1 — лише непрочитані."""

    queryset = Notification.objects.all()
    serializer_class = NotificationSerializer
    action_perms = {"read": "view", "read_all": "view"}  # own notifications: any role

    def get_queryset(self) -> QuerySet[Notification]:
        if getattr(self, "swagger_fake_view", False):
            return Notification.objects.none()
        user = request_user(self.request)
        qs = visible_notifications(user).annotate(
            is_read=Exists(Notification.read_by.through.objects.filter(notification=OuterRef("pk"), user=user))
        )
        if self.request.query_params.get("unread"):
            qs = qs.filter(is_read=False)
        return qs

    @action(detail=True, methods=["post"])
    def read(self, request: Request, pk: str | None = None) -> Response:
        self.get_object().read_by.add(request_user(request))
        return Response(status=204)

    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request: Request) -> Response:
        qs: QuerySet[Any] = self.get_queryset()
        for n in qs.filter(is_read=False):
            n.read_by.add(request_user(request))
        return Response(status=204)

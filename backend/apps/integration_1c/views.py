"""API обміну з 1С: імпорт файлу, отримання з HTTP-сервісу, журнал."""

from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    parser_classes,
    permission_classes,
    renderer_classes,
    throttle_classes,
)
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import BaseParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from apps.catalog.models import Ingredient
from apps.core.exceptions import DomainError
from apps.core.export import renderers
from apps.core.pagination import Pagination
from apps.core.permissions import perm_required
from apps.core.throttling import ClientIpMixin
from apps.core.typing import request_user
from apps.recipes.models import Recipe

from . import exports, matching, selectors, services
from .models import ExchangeLog
from .serializers import (
    ExchangeLogSerializer,
    LinkBulkResultSerializer,
    LinkBulkSerializer,
    LinkRecipeSerializer,
    LinkSerializer,
    PushResultSerializer,
    UnmatchedSerializer,
    WorkbookCompareSerializer,
)

IMPORT_PARAMS = [OpenApiParameter("dry_run", bool)]


def _options(request: Request) -> dict:
    return {"dry_run": request.query_params.get("dry_run") in ("1", "true")}


@extend_schema(
    parameters=IMPORT_PARAMS,
    request={"multipart/form-data": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}},
    responses=ExchangeLogSerializer,
)
@api_view(["POST"])
@permission_classes([perm_required("integration")])
def import_file(request: Request) -> Response:
    """Завантаження JSON-файлу cakeerp-1c/1 з 1С. `dry_run=1` перевіряє й нічого не змінює."""
    f = request.FILES.get("file")
    if f is None:
        raise DomainError(_("Оберіть файл вивантаження з 1С."), "file")
    if f.size and f.size > services.MAX_BYTES:
        raise DomainError(_("Файл завеликий."), "file")
    data = services.parse(f.read(services.MAX_BYTES + 1))
    entry = services.run_import(data, request_user(request), filename=f.name or "", **_options(request))
    return Response(ExchangeLogSerializer(entry).data, status=201)


@extend_schema(parameters=IMPORT_PARAMS, request=None, responses=ExchangeLogSerializer)
@api_view(["POST"])
@permission_classes([perm_required("integration")])
def pull(request: Request) -> Response:
    """Отримати дані з HTTP-сервісу 1С зараз (ONEC_URL) та імпортувати їх."""
    raw, label = services.fetch()
    entry = services.run_import(
        services.parse(raw), request_user(request), source="HTTP", filename=label, **_options(request)
    )
    return Response(ExchangeLogSerializer(entry).data, status=201)


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
@permission_classes([perm_required("integration")])
def status(request: Request) -> Response:
    """Чи налаштовано обмін (самі адреса й токен не показуються) і коли 1С востаннє надсилала пакет."""
    last = ExchangeLog.objects.filter(source="PUSH").order_by("-started_at").first()
    return Response(
        {
            "http_configured": bool(settings.ONEC_URL),
            "push_configured": bool(settings.ONEC_PUSH_TOKEN),
            "last_push": ExchangeLogSerializer(last).data if last else None,
            "unmatched": Ingredient.objects.filter(external_id="").count(),
            "format": services.FORMAT,
        }
    )


class RawJSONParser(BaseParser):
    """Тіло пакета з 1С читається як байти: розбір і перевірку формату робить services.parse."""

    media_type = "application/json"

    def parse(self, stream, media_type=None, parser_context=None):  # type: ignore[no-untyped-def]
        return stream.read(services.MAX_BYTES + 1) if stream is not None else b""


class PushThrottle(ClientIpMixin, AnonRateThrottle):
    scope = "onec_push"
    rate = "120/min"


@extend_schema(
    request={"application/json": OpenApiTypes.OBJECT},
    responses=PushResultSerializer,
    auth=[],
    description="Пакет cakeerp-1c/1, який надсилає обробка 1С. Заголовок `Authorization: Bearer <ONEC_PUSH_TOKEN>`.",
)
@api_view(["POST"])
@authentication_classes([])
@parser_classes([RawJSONParser])
@permission_classes([AllowAny])
@throttle_classes([PushThrottle])
def push(request: Request) -> Response:
    """Прийом пакета від 1С (1С — ініціатор). Повтор того самого package_id не імпортується вдруге."""
    services.check_push_token(request.headers.get("Authorization", ""))
    raw = request.data if isinstance(request.data, bytes) else b""
    entry, duplicate = services.receive_push(raw)
    body = {
        "log_id": entry.pk,
        "status": entry.status,
        "duplicate": duplicate,
        "error_count": len(entry.errors),
        "stats": entry.stats,
    }
    return Response(PushResultSerializer(body).data, status=200 if duplicate else 201)


@extend_schema(
    parameters=IMPORT_PARAMS,
    request={"multipart/form-data": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}},
    responses=ExchangeLogSerializer,
)
@api_view(["POST"])
@permission_classes([perm_required("import")])
def import_workbook(request: Request) -> Response:
    """Імпорт файлу технолога (xlsx, xls; робочий файл або калькуляції «на підпис»): рецептури — чернетками,
    складові — сировиною для зіставлення."""
    f = request.FILES.get("file")
    if f is None:
        raise DomainError(_("Оберіть файл xlsx або xls."), "file")
    if f.size and f.size > services.XLSX_MAX_BYTES:
        raise DomainError(_("Файл завеликий."), "file")
    entry = services.import_workbook(
        f.read(services.XLSX_MAX_BYTES + 1), request_user(request), filename=f.name or "", **_options(request)
    )
    return Response(ExchangeLogSerializer(entry).data, status=201)


@extend_schema(
    request={"multipart/form-data": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}},
    responses=WorkbookCompareSerializer,
)
@api_view(["POST"])
@permission_classes([perm_required("import")])
def compare_workbook(request: Request) -> Response:
    """Що у файлі технолога (xlsx, xls) інакше, ніж у програмі: нові рецептури й зміни складу проти чинних версій.
    Нічого не зберігає."""
    f = request.FILES.get("file")
    if f is None:
        raise DomainError(_("Оберіть файл xlsx або xls."), "file")
    if f.size and f.size > services.XLSX_MAX_BYTES:
        raise DomainError(_("Файл завеликий."), "file")
    result = services.compare_workbook(f.read(services.XLSX_MAX_BYTES + 1), request_user(request))
    return Response(WorkbookCompareSerializer(result).data)


@extend_schema(
    parameters=[
        OpenApiParameter("search", str),
        OpenApiParameter("page", int),
        OpenApiParameter("type", str, description="ingredient (за замовчуванням) або recipe"),
    ],
    responses=UnmatchedSerializer(many=True),
)
@api_view(["GET"])
@renderer_classes(renderers(exports.UNMATCHED))
@permission_classes([perm_required("ingredient.edit")])
def unmatched(request: Request) -> Response:
    """Сировина (або `type=recipe` — рецептури з файлу технолога) без GUID 1С з підказками (посторінково)."""
    search = request.query_params.get("search", "").strip()
    paginator = Pagination()
    paginator.page_size = 25  # fuzzy suggestions are computed per row: smaller pages
    paginator.file_limit = 500  # …and the file stops at 500 rows for the same reason
    if request.query_params.get("type") == "recipe":
        recipes = paginator.paginate_queryset(selectors.unmatched_recipes(search), request) or []
        rows = selectors.recipes_with_candidates(recipes)
    else:
        page = paginator.paginate_queryset(selectors.unmatched(search), request) or []
        rows = selectors.with_candidates(page)
    return paginator.get_paginated_response(UnmatchedSerializer(rows, many=True).data)


@extend_schema(request=LinkSerializer, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@permission_classes([perm_required("ingredient.edit")])
def link(request: Request) -> Response:
    """Прив'язати запис з файлу технолога до запису з 1С: рецептури, ціни й синоніми переходять на запис 1С."""
    s = LinkSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    source = get_object_or_404(Ingredient, pk=s.validated_data["ingredient"])
    target = get_object_or_404(Ingredient, pk=s.validated_data["target"])
    result = matching.link(source, target, request_user(request))
    return Response({"id": result.pk, "name": result.name})


@extend_schema(request=LinkRecipeSerializer, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@permission_classes([perm_required("recipe.edit")])
def link_recipe(request: Request) -> Response:
    """Прив'язати рецептуру з файлу технолога до рецептури з 1С: посилання на НФ і синоніми переходять на неї."""
    s = LinkRecipeSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    source = get_object_or_404(Recipe, pk=s.validated_data["recipe"])
    target = get_object_or_404(Recipe, pk=s.validated_data["target"])
    result = matching.link_recipe(source, target, request_user(request))
    return Response({"id": result.pk, "name": result.name})


@extend_schema(request=LinkBulkSerializer, responses=LinkBulkResultSerializer)
@api_view(["POST"])
@permission_classes([perm_required("ingredient.edit")])
def link_bulk(request: Request) -> Response:
    """Прив'язати кілька пар одразу (технолог переглянув підказки й підтвердив їх однією кнопкою).

    Кожна пара — окрема транзакція: помилка однієї не скасовує решту.
    """
    s = LinkBulkSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    user = request_user(request)
    is_recipe = s.validated_data["entity"] == "recipe"
    if is_recipe and not user.has_role_perm("recipe.edit"):
        raise PermissionDenied()
    linked, errors = 0, []
    for pair in s.validated_data["pairs"]:
        try:
            if is_recipe:
                matching.link_recipe(
                    get_object_or_404(Recipe, pk=pair["record"]), get_object_or_404(Recipe, pk=pair["target"]), user
                )
            else:
                matching.link(
                    get_object_or_404(Ingredient, pk=pair["record"]),
                    get_object_or_404(Ingredient, pk=pair["target"]),
                    user,
                )
            linked += 1
        except DomainError as e:
            errors.append(e.message)
        except Http404:
            errors.append(_("Запис {id} не знайдено.").format(id=pair["record"]))
    return Response(LinkBulkResultSerializer({"linked": linked, "remarks": errors}).data)


class LogList(generics.ListAPIView):
    queryset = ExchangeLog.objects.select_related("user")
    serializer_class = ExchangeLogSerializer
    permission_classes = [perm_required("integration")]
    renderer_classes = renderers(exports.EXCHANGE_LOG)
    filterset_fields = ["direction", "status"]

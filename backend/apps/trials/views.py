"""API проробок «що-якщо» й актів списання сировини на проробку."""

import json
from typing import Any

from django.conf import settings
from django.db.models import QuerySet
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import translation
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer

from apps.catalog.models import Ingredient
from apps.catalog.serializers import SupplierComparisonSerializer
from apps.core.audit import log
from apps.core.documents import DocumentViewSet
from apps.core.export import XLSX, ExportMixin, file_response, fmt_param
from apps.core.typing import request_user
from apps.recipes.selectors import recipes_for
from apps.recipes.views import FILE_PARAM

from . import exports, pdf, services
from .models import Scenario, WriteOff
from .serializers import (
    CompareSerializer,
    CreateScenarioSerializer,
    CreateWriteOffSerializer,
    ScenarioSerializer,
    SetSupplierSerializer,
    WriteOffSerializer,
)


class ScenarioViewSet(ExportMixin, viewsets.ModelViewSet):
    """Сценарії «що-якщо»: створення з рецептури, зміна норм і цін, порівняння з чинною версією."""

    serializer_class = ScenarioSerializer
    read_perm = "view.lab"
    write_perm = "trial.edit"
    export_specs = {"list": exports.SCENARIOS, "compare": exports.COMPARE}
    filterset_fields = ["recipe", "status"]
    search_fields = ["name", "recipe__name"]

    def get_queryset(self) -> QuerySet[Scenario]:
        return Scenario.objects.select_related("recipe").prefetch_related(
            "lines__ingredient", "lines__semi", "suppliers__ingredient"
        )

    @extend_schema(request=CreateScenarioSerializer, responses=ScenarioSerializer)
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        s = CreateScenarioSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        recipe = get_object_or_404(recipes_for(request_user(request)), pk=d["recipe"])
        supplier = None
        if d.get("supplier_ingredient"):
            supplier = (get_object_or_404(Ingredient, pk=d["supplier_ingredient"]), d["supplier"])
        scenario = services.create_scenario(recipe, request_user(request), d.get("name", ""), s.resize(), supplier)
        return Response(self.get_serializer(self.get_queryset().get(pk=scenario.pk)).data, status=201)

    def perform_update(self, serializer: BaseSerializer[Any]) -> None:
        lines = serializer.validated_data.pop("lines", None)
        scenario = serializer.save()
        if lines is not None:
            services.save_lines(scenario, lines, request_user(self.request))
        else:
            log(self.request.user, scenario, "update")

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        scenario = self.get_object()
        scenario.soft_delete()
        log(request.user, scenario, "delete")
        return Response(status=204)

    @extend_schema(responses=SupplierComparisonSerializer(many=True))
    @action(detail=True, methods=["get"], url_path="supplier-options")
    def supplier_options(self, request: Request, pk: str | None = None) -> Response:
        """Сировина проробки з цінами постачальників: з кого можна брати замість ціни собівартості."""
        return Response(SupplierComparisonSerializer(services.supplier_options(self.get_object()), many=True).data)

    @extend_schema(request=SetSupplierSerializer, responses=ScenarioSerializer)
    @action(detail=True, methods=["post"])
    def supplier(self, request: Request, pk: str | None = None) -> Response:
        """Сировину в проробці брати в іншого постачальника (за його останньою ціною); порожньо — як у собівартості."""
        scenario = self.get_object()
        s = SetSupplierSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        ingredient = get_object_or_404(Ingredient, pk=s.validated_data["ingredient"])
        services.set_supplier(scenario, ingredient, s.validated_data.get("supplier") or None, request_user(request))
        return Response(self.get_serializer(self.get_queryset().get(pk=scenario.pk)).data)

    @extend_schema(responses=CompareSerializer)
    @action(detail=True, methods=["get"])
    def compare(self, request: Request, pk: str | None = None) -> Response:
        """Чинна рецептура й сценарій поруч: собівартість, харчова цінність, СР і рядки «було / стало»."""
        data = services.compare(self.get_object())
        if not request_user(request).has_role_perm("view.prices"):
            data["pricing"] = None
        return Response(CompareSerializer(data).data)


class WriteOffViewSet(ExportMixin, DocumentViewSet):
    """Акти списання на проробку: чернетка рахується автоматично, технолог проводить; файл для 1С і PDF."""

    serializer_class = WriteOffSerializer
    read_perm = "view.lab"
    write_perm = "trial.edit"
    post_perm = "trial.edit"
    export_specs = {"list": exports.WRITEOFFS}
    action_perms = {"export_1c": "view.lab", "act": "view.lab"}

    def get_queryset(self) -> QuerySet[WriteOff]:
        return WriteOff.objects.select_related("recipe").prefetch_related("lines__ingredient")

    @extend_schema(request=CreateWriteOffSerializer, responses=WriteOffSerializer)
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        s = CreateWriteOffSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        user = request_user(request)
        scenario = get_object_or_404(Scenario, pk=d["scenario"]) if d.get("scenario") else None
        recipe = scenario.recipe if scenario else get_object_or_404(recipes_for(user), pk=d["recipe"])
        doc = services.create_writeoff(recipe, d["batch_g"], user, scenario, d.get("purpose", ""))
        return Response(self.get_serializer(self.get_queryset().get(pk=doc.pk)).data, status=201)

    def post_service(self, doc: WriteOff, user: Any) -> WriteOff:
        return services.post_writeoff(doc, user)

    def cancel_service(self, doc: WriteOff, user: Any) -> WriteOff:
        return services.cancel_writeoff(doc, user)

    @extend_schema(responses={(200, "application/json"): OpenApiResponse(OpenApiTypes.OBJECT)})
    @action(detail=True, methods=["get"], url_path="export-1c")
    def export_1c(self, request: Request, pk: str | None = None) -> HttpResponse:
        """Файл акта для завантаження в 1С (cakeerp-writeoff/1)."""
        doc = self.get_object()
        body = json.dumps(services.export_1c(doc), ensure_ascii=False, indent=2)
        resp = HttpResponse(body, content_type="application/json; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="writeoff-{doc.pk}.json"'
        return resp

    @extend_schema(
        parameters=[FILE_PARAM],
        responses={
            (200, "application/pdf"): OpenApiResponse(OpenApiTypes.BINARY),
            (200, XLSX): OpenApiResponse(OpenApiTypes.BINARY),
        },
    )
    @action(detail=True, methods=["get"])
    def act(self, request: Request, pk: str | None = None) -> HttpResponse:
        """Акт списання PDF або (`?file=xlsx`) Excel; ціни — лише з правом view.prices."""
        doc = self.get_object()
        if fmt_param(request) == "xlsx":
            return file_response(exports.act_report(doc, request_user(request).has_role_perm("view.prices")), "xlsx")
        with translation.override(settings.LANGUAGE_CODE):
            body = pdf.writeoff_act(doc, request_user(request).has_role_perm("view.prices"))
        resp = HttpResponse(body, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="akt-spysannia-{doc.pk}.pdf"'
        return resp

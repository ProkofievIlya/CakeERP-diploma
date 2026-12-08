"""Основа документів технолога (акти списання на проробку та інші документи з проведенням).

Документ створюється як DRAFT (чернетка), вільно редагується, потім стає POSTED (проведено) або CANCELLED.
Проведення ідемпотентне: повторне проведення вже проведеного документа нічого не змінює й повертає його як є.
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer

from .audit import log
from .exceptions import DomainError
from .models import BaseModel, User
from .typing import request_user

DOC_STATUS = {"DRAFT": _l("Чернетка"), "POSTED": _l("Проведено"), "CANCELLED": _l("Скасовано")}
DOC_STATUS_CHOICES = list(DOC_STATUS.items())


class Document(BaseModel):
    PREFIX: ClassVar[str] = "DOC"

    number = models.CharField(_l("номер"), max_length=32, blank=True, db_index=True)
    date = models.DateField(_l("дата"), default=timezone.localdate)
    status = models.CharField(_l("статус"), max_length=10, choices=DOC_STATUS_CHOICES, default="DRAFT", db_index=True)
    comment = models.TextField(_l("коментар"), blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_l("автор"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    posted_at = models.DateTimeField(_l("проведено"), null=True, blank=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_l("провів"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        abstract = True
        ordering = ["-date", "-id"]

    def __str__(self) -> str:
        return self.number or _("{PREFIX} (чернетка #{pk})").format(PREFIX=self.PREFIX, pk=self.pk)

    @property
    def doc_type(self) -> str:
        return self._meta.label_lower


def lock_draft[DocT: Document](doc: DocT) -> DocT | None:
    """Блокує рядок документа. Повертає None, якщо його вже проведено (ідемпотентний повтор); помилка, якщо
    скасовано."""
    locked: DocT = type(doc).all_objects.select_for_update().get(pk=doc.pk)
    if locked.deleted_at is not None:
        raise DomainError(_("Документ видалено."))
    if locked.status == "POSTED":
        return None
    if locked.status == "CANCELLED":
        raise DomainError(_("Документ скасовано, провести його не можна."))
    return locked


def mark_posted(doc: Document, user: User) -> None:
    from .services import next_number

    if not doc.number:
        doc.number = next_number(doc.PREFIX, doc.date)
    doc.status, doc.posted_at, doc.posted_by = "POSTED", timezone.now(), user
    doc.save(update_fields=["number", "status", "posted_at", "posted_by", "updated_at"])
    log(user, doc, "post", after={"number": doc.number})


class LinesSerializer(serializers.ModelSerializer):
    """Серіалізатор документа із вкладеними рядками `lines`, які можна записувати (замінюються цілком, поки документ
    — чернетка)."""

    lines_field = "lines"

    def prepare_lines(self, doc: Any, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Хук для полів рядків, що обчислюються на сервері."""
        return lines

    def _save_lines(self, doc: Any, lines: list[dict[str, Any]] | None) -> None:
        if lines is None:
            return
        from .services import replace_lines

        req = self.context.get("request")
        replace_lines(doc, self.lines_field, self.prepare_lines(doc, lines), getattr(req, "user", None))

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        if self.instance is not None and self.instance.status != "DRAFT":
            raise serializers.ValidationError(_("Проведений або скасований документ змінювати не можна."))
        return data

    @transaction.atomic
    def create(self, validated: dict[str, Any]) -> Any:
        lines = validated.pop(self.lines_field, [])
        doc = super().create(validated)
        self._save_lines(doc, lines)
        return doc

    @transaction.atomic
    def update(self, instance: Any, validated: dict[str, Any]) -> Any:
        lines = validated.pop(self.lines_field, None)
        doc = super().update(instance, validated)
        self._save_lines(doc, lines)
        return doc


class DocumentViewSet(viewsets.ModelViewSet):
    """CRUD для чернеток + дії `post` / `cancel`; підкласи надають `post_service` і `cancel_service`."""

    post_perm = "admin"
    action_perms: ClassVar[dict[str, str]] = {}
    filterset_fields: ClassVar[list[str]] = ["status"]
    ordering_fields: ClassVar[list[str]] = ["date", "number"]
    search_fields: ClassVar[list[str]] = ["number", "comment"]

    def get_permissions(self) -> Any:
        # per-instance copy: post/cancel need the document-specific permission
        self.action_perms = {  # type: ignore[misc]
            "post_doc": self.post_perm,
            "cancel": self.post_perm,
            **type(self).action_perms,
        }
        return super().get_permissions()

    def perform_create(self, serializer: BaseSerializer[Any]) -> None:
        doc = serializer.save(created_by=self.request.user)
        log(self.request.user, doc, "create")

    def perform_update(self, serializer: BaseSerializer[Any]) -> None:
        log(self.request.user, serializer.save(), "update")

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        doc = self.get_object()
        if doc.status != "DRAFT":
            raise DomainError(_("Видалити можна лише чернетку; проведений документ — скасувати."))
        doc.soft_delete()
        log(request.user, doc, "delete")
        return Response(status=204)

    def post_service(self, doc: Any, user: User) -> Any:  # pragma: no cover - abstract
        raise NotImplementedError

    def cancel_service(self, doc: Any, user: User) -> Any:  # pragma: no cover - abstract
        raise NotImplementedError

    @action(detail=True, methods=["post"], url_path="post")
    def post_doc(self, request: Request, pk: str | None = None) -> Response:
        doc = self.post_service(self.get_object(), request_user(request))
        return Response(self.get_serializer(self.get_queryset().get(pk=doc.pk)).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        doc = self.cancel_service(self.get_object(), request_user(request))
        return Response(self.get_serializer(self.get_queryset().get(pk=doc.pk)).data)

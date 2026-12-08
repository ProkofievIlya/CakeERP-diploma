"""Журнал аудиту: хто, коли й що змінив (до/після) для кожного запису."""

from typing import Any

from django.forms.models import model_to_dict
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer

from .models import AuditLog
from .typing import Actor


def snapshot(obj: Any) -> dict[str, str | None]:
    """Значення полів запису текстом — «до» й «після» в журналі аудиту."""
    return {k: (str(v) if v is not None else None) for k, v in model_to_dict(obj).items()}


def log(user: Actor, obj: Any, action: str, before: Any = None, after: Any = None) -> None:
    AuditLog.objects.create(
        user=user if user and user.is_authenticated else None,
        entity=obj._meta.label_lower,
        entity_id=obj.pk,
        action=action,
        before=before,
        after=after,
    )


class AuditedModelMixin(GenericAPIView):
    """Домішка для ModelViewSet: журнал аудиту створення/зміни та м'яке видалення замість справжнього."""

    def perform_create(self, serializer: BaseSerializer[Any]) -> None:
        obj = serializer.save()
        log(self.request.user, obj, "create", after=snapshot(obj))

    def perform_update(self, serializer: BaseSerializer[Any]) -> None:
        before = snapshot(serializer.instance)
        obj = serializer.save()
        log(self.request.user, obj, "update", before=before, after=snapshot(obj))

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        obj = self.get_object()
        if hasattr(obj, "soft_delete"):
            obj.soft_delete()
            log(request.user, obj, "delete")
        else:
            log(request.user, obj, "delete", before=snapshot(obj))
            obj.delete()
        return Response(status=204)

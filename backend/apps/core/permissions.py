"""Дозволи DRF на основі матриці ролей (apps.core.rbac)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rest_framework.permissions import SAFE_METHODS, BasePermission

if TYPE_CHECKING:  # runtime import would be circular: DRF settings load this module while importing views
    from rest_framework.request import Request
    from rest_framework.views import APIView


class RolePermission(BasePermission):
    """Перевіряє матрицю ролей. View оголошує `read_perm`, `write_perm` і необов'язкові `action_perms`."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        perm = getattr(view, "action_perms", {}).get(getattr(view, "action", None))
        if perm is None:
            perm = (
                getattr(view, "read_perm", "view")
                if request.method in SAFE_METHODS
                else getattr(view, "write_perm", "admin")
            )
        return bool(user.has_role_perm(str(perm)))


def perm_required(perm: str) -> type[BasePermission]:
    """Клас дозволу для функцій-view: `@permission_classes([perm_required("reports")])`."""

    class _Required(BasePermission):
        def has_permission(self, request: Request, view: APIView) -> bool:
            user = request.user
            return bool(user and user.is_authenticated and user.has_role_perm(perm))

    _Required.__name__ = f"Requires_{perm.replace('.', '_')}"
    return _Required

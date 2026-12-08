"""Адмінка Django: спільні домішки (м'яке видалення, журнал аудиту), користувачі й журнал дій.

Правила проєкту діють і тут: нічого не видаляється фізично (замість «Видалити» — дія «М'яко видалити»
з можливістю відновити), кожна зміна з адмінки пишеться в AuditLog.
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db.models import Model, QuerySet
from django.forms import ModelForm
from django.http import HttpRequest
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l

from .audit import log, snapshot
from .exceptions import DomainError
from .models import AuditLog, User
from .services import update_user, user_snapshot

try:  # the app is listed before apps.core in INSTALLED_APPS, so its admin is already registered here
    from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
except ImportError:  # pragma: no cover
    BlacklistedToken = OutstandingToken = None  # type: ignore[assignment,misc]

admin.site.site_header = _l("CakeERP — адміністрування")
admin.site.site_title = _l("CakeERP")
admin.site.index_title = _l("Довідники, рецептури й користувачі")

# Службове прибираємо з адмінки (самі функції працюють як і раніше):
# - групи Django: права в CakeERP тримаються на ролі користувача (User.role + RolePermission), групи не вживаються;
# - токени JWT (token_blacklist): технічні таблиці виходу з системи, їх веде simplejwt сам.
for _model in (Group, OutstandingToken, BlacklistedToken):
    if _model is not None and admin.site.is_registered(_model):
        admin.site.unregister(_model)


class DeletedFilter(admin.SimpleListFilter):
    """Фільтр «Стан»: чинні (типово), видалені або всі записи моделі з м'яким видаленням."""

    title = _l("стан")
    parameter_name = "deleted"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, Any]]:
        return [("yes", _l("Видалені")), ("all", _l("Усі"))]

    def choices(self, changelist: Any) -> Any:
        # without a value the list shows alive records, so the first choice is "Чинні", not Django's "All"
        yield {
            "selected": self.value() is None,
            "query_string": changelist.get_query_string(remove=[self.parameter_name]),
            "display": _("Чинні"),
        }
        for lookup, title in self.lookup_choices:
            yield {
                "selected": self.value() == lookup,
                "query_string": changelist.get_query_string({self.parameter_name: lookup}),
                "display": title,
            }

    def queryset(self, request: HttpRequest, queryset: QuerySet[Any]) -> QuerySet[Any]:
        if self.value() == "yes":
            return queryset.filter(deleted_at__isnull=False)
        if self.value() == "all":
            return queryset
        return queryset.filter(deleted_at__isnull=True)


class AuditedAdmin(admin.ModelAdmin):
    """Кожне створення й зміна з адмінки — запис у журналі аудиту (до/після), як і в API."""

    def save_model(self, request: HttpRequest, obj: Any, form: ModelForm[Any], change: bool) -> None:
        before = snapshot(type(obj)._base_manager.get(pk=obj.pk)) if change and obj.pk else None
        super().save_model(request, obj, form, change)
        log(request.user, obj, "update" if change else "create", before=before, after=snapshot(obj))


class SoftDeleteAdmin(AuditedAdmin):
    """Моделі з м'яким видаленням: кнопки «Видалити» немає, є дії «М'яко видалити» й «Відновити»."""

    actions = ["soft_delete_selected", "restore_selected"]

    def get_list_filter(self, request: HttpRequest) -> list[Any]:
        return [*super().get_list_filter(request), DeletedFilter]

    def get_queryset(self, request: HttpRequest) -> QuerySet[Any]:
        model: Any = self.model
        qs: QuerySet[Any] = model.all_objects.all()
        ordering = self.get_ordering(request)
        return qs.order_by(*ordering) if ordering else qs

    def has_delete_permission(self, request: HttpRequest, obj: Model | None = None) -> bool:
        return False

    @admin.action(description=_l("М'яко видалити вибрані"))
    def soft_delete_selected(self, request: HttpRequest, queryset: QuerySet[Any]) -> None:
        done = 0
        for obj in queryset.filter(deleted_at__isnull=True):
            obj.soft_delete()
            log(request.user, obj, "delete")
            done += 1
        self.message_user(request, _("Видалено записів: %(n)d.") % {"n": done})

    @admin.action(description=_l("Відновити вибрані"))
    def restore_selected(self, request: HttpRequest, queryset: QuerySet[Any]) -> None:
        done = 0
        for obj in queryset.filter(deleted_at__isnull=False):
            obj.restore()
            log(request.user, obj, "restore")
            done += 1
        self.message_user(request, _("Відновлено записів: %(n)d.") % {"n": done})


@admin.register(User)
class CakeUserAdmin(UserAdmin):
    """Користувачі: роль і профіль; видалення немає — лише деактивація (історія дій лишається за людиною)."""

    # without Django groups and per-user permissions: access in CakeERP is the role (apps/core/rbac.py)
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        (_l("Особисті дані"), {"fields": ("last_name", "first_name", "email")}),
        (_l("Доступ"), {"fields": ("role", "is_active", "is_staff", "is_superuser")}),
        (_l("Важливі дати"), {"fields": ("last_login", "date_joined")}),
        (
            _l("Профіль"),
            {"fields": ("patronymic", "phone", "position", "language", "theme", "email_notifications")},
        ),
    )
    list_display = ("username", "last_name", "first_name", "email", "role", "position", "is_active", "last_login")
    list_filter = ("role", "is_active", "is_staff", "language")
    readonly_fields = ("last_login", "date_joined")
    search_fields = ("username", "first_name", "last_name", "email", "position")
    ordering = ("username",)
    actions = ["deactivate", "activate"]

    def has_delete_permission(self, request: HttpRequest, obj: Model | None = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Any, form: ModelForm[Any], change: bool) -> None:
        before = user_snapshot(User.objects.get(pk=obj.pk)) if change and obj.pk else None
        super().save_model(request, obj, form, change)
        log(request.user, obj, "update" if change else "create", before=before, after=user_snapshot(obj))

    def get_form(self, request: HttpRequest, obj: Any = None, change: bool = False, **kwargs: Any) -> Any:
        form = super().get_form(request, obj, change=change, **kwargs)
        actor = request.user

        class GuardedForm(form):  # type: ignore[valid-type,misc]
            """Ті самі правила, що й у розділі «Користувачі»: себе не деактивувати, хоч один активний адміністратор."""

            def clean(self) -> dict[str, Any]:
                data: dict[str, Any] = super().clean()
                target = self.instance
                if target.pk and target.role == "ADMIN" and target.is_active:
                    losing = data.get("role", "ADMIN") != "ADMIN" or data.get("is_active", True) is False
                    if losing and target.pk == actor.pk:
                        raise ValidationError(_("Не можна деактивувати себе чи зняти з себе роль адміністратора."))
                    if losing and not User.objects.filter(role="ADMIN", is_active=True).exclude(pk=target.pk).exists():
                        raise ValidationError(_("У системі має лишитися хоча б один активний адміністратор."))
                return data

        return GuardedForm

    def _set_active(self, request: HttpRequest, queryset: QuerySet[Any], active: bool) -> int:
        """Через сервіс update_user: його правила й запис у журналі дій (activate / deactivate)."""
        done = 0
        actor: Any = request.user
        for user in queryset.exclude(is_active=active):
            try:
                update_user(actor, user, {"is_active": active})
            except DomainError as exc:
                self.message_user(request, f"{user.username}: {exc.message}", messages.WARNING)
                continue
            done += 1
        return done

    @admin.action(description=_l("Деактивувати вибраних"))
    def deactivate(self, request: HttpRequest, queryset: QuerySet[Any]) -> None:
        done = self._set_active(request, queryset, False)
        self.message_user(request, _("Деактивовано користувачів: %(n)d.") % {"n": done})

    @admin.action(description=_l("Активувати вибраних"))
    def activate(self, request: HttpRequest, queryset: QuerySet[Any]) -> None:
        done = self._set_active(request, queryset, True)
        self.message_user(request, _("Активовано користувачів: %(n)d.") % {"n": done})


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Журнал дій лише для читання: його не можна ні змінити, ні видалити."""

    list_display = ("at", "user", "entity", "entity_id", "action")
    list_filter = ("action", "entity")
    search_fields = ("entity", "user__username")
    date_hierarchy = "at"
    list_select_related = ("user",)
    readonly_fields = ("at", "user", "entity", "entity_id", "action", "before", "after")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Model | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Model | None = None) -> bool:
        return False

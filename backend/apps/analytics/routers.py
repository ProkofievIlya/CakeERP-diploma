"""Маршрутизатор баз даних: аналітичні таблиці — у SQLite (`analytics`), усе інше — у PostgreSQL (`default`)."""

from typing import Any

from django.db.models import Model

DB = "analytics"
#: models of apps.analytics stored in the analytics database (Outbox stays in PostgreSQL with the prices)
MODELS = {"priceevent", "recipecostsnapshot"}


def is_analytics(app_label: str, model_name: str | None) -> bool:
    return app_label == "analytics" and model_name in MODELS


class AnalyticsRouter:
    """Читання й запис аналітичних моделей — у БД 2; міграції кожної моделі — лише у «своїй» базі."""

    def db_for_read(self, model: type[Model], **hints: Any) -> str | None:
        return DB if is_analytics(model._meta.app_label, model._meta.model_name) else None

    def db_for_write(self, model: type[Model], **hints: Any) -> str | None:
        return self.db_for_read(model, **hints)

    def allow_relation(self, obj1: Model, obj2: Model, **hints: Any) -> bool | None:
        return None

    def allow_migrate(self, db: str, app_label: str, model_name: str | None = None, **hints: Any) -> bool:
        return (db == DB) == is_analytics(app_label, model_name)

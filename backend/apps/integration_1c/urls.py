"""Маршрути API обміну з 1С."""

from django.urls import path

from . import views

urlpatterns = [
    path("integration/1c/import/", views.import_file, name="1c-import"),
    path("integration/1c/pull/", views.pull, name="1c-pull"),
    path("integration/1c/status/", views.status, name="1c-status"),
    path("integration/1c/push/", views.push, name="1c-push"),
    path("integration/1c/workbook/", views.import_workbook, name="1c-workbook"),
    path("integration/1c/workbook/compare/", views.compare_workbook, name="1c-workbook-compare"),
    path("integration/1c/unmatched/", views.unmatched, name="1c-unmatched"),
    path("integration/1c/link/", views.link, name="1c-link"),
    path("integration/1c/link-recipe/", views.link_recipe, name="1c-link-recipe"),
    path("integration/1c/link-bulk/", views.link_bulk, name="1c-link-bulk"),
    path("integration/1c/log/", views.LogList.as_view(), name="1c-log"),
]

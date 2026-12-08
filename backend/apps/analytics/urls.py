"""Маршрути API аналітики."""

from django.urls import path

from . import views

urlpatterns = [
    path("health/", views.health, name="health"),
    path("analytics/changes/", views.changes, name="analytics-changes"),
    path("analytics/price-history/", views.price_history, name="analytics-price-history"),
    path("analytics/cost-history/", views.cost_history, name="analytics-cost-history"),
    path("analytics/cost-explain/", views.cost_explain, name="analytics-cost-explain"),
    path("analytics/suppliers/", views.suppliers, name="analytics-suppliers"),
    path("analytics/supplier-history/", views.supplier_history, name="analytics-supplier-history"),
]

"""Маршрути API довідника сировини."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import CategoryViewSet, IngredientViewSet, PriceViewSet, dictionaries

router = DefaultRouter()
router.register("categories", CategoryViewSet)
router.register("ingredients", IngredientViewSet)
router.register("prices", PriceViewSet)
urlpatterns = [path("dictionaries/", dictionaries, name="dictionaries"), *router.urls]

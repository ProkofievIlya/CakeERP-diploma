"""Маршрути API рецептур."""

from rest_framework.routers import DefaultRouter

from .views import RecipeVersionViewSet, RecipeViewSet, TrialBakeViewSet

router = DefaultRouter()
router.register("recipes", RecipeViewSet, basename="recipe")
router.register("recipe-versions", RecipeVersionViewSet, basename="recipe-version")
router.register("trial-bakes", TrialBakeViewSet)
urlpatterns = router.urls

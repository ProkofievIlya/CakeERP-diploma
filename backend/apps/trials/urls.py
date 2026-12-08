"""Маршрути API проробок."""

from rest_framework.routers import DefaultRouter

from .views import ScenarioViewSet, WriteOffViewSet

router = DefaultRouter()
router.register("scenarios", ScenarioViewSet, basename="scenario")
router.register("writeoffs", WriteOffViewSet, basename="writeoff")
urlpatterns = router.urls

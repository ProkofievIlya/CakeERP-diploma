"""Застосунок Celery: брокер Redis, розклад задач — CELERY_BEAT_SCHEDULE у settings.py."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
app = Celery("cakeerp")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

import itertools

import pytest
from rest_framework.test import APIClient

from apps.core.models import User


@pytest.fixture
def make_client(db):
    seq = itertools.count(1)

    def make(role="ADMIN", username=None):
        user = User.objects.create_user(
            username=username or f"{role.lower()}{next(seq)}", password="pass12345", role=role
        )
        c = APIClient()
        c.force_authenticate(user)
        c.user = user
        return c

    return make


@pytest.fixture(autouse=True)
def _clean_cache():
    """The in-memory cache outlives a test: without this one test would read another's cached report."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()

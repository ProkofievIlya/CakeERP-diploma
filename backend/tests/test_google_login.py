"""Sign-in with Google: the ID token is checked (signature, audience, issuer, expiry, verified e-mail); only an
existing active user with the same e-mail gets CakeERP tokens."""

import time
from unittest import mock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from rest_framework.test import APIClient

from apps.core import google
from apps.core.models import AuditLog

from .factories import UserFactory

pytestmark = pytest.mark.django_db
CLIENT_ID = "1234-test.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
REAL_KEYS = google._keys
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def id_token(key=KEY, **claims):
    now = int(time.time())
    body = {
        "iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "1077", "iat": now, "exp": now + 600,
        "email": "olena@example.com", "email_verified": True, **claims,
    }  # fmt: skip
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": "k1"})


@pytest.fixture(autouse=True)
def google_keys(settings):
    settings.GOOGLE_CLIENT_ID = CLIENT_ID
    keys = mock.Mock()
    keys.get_signing_key_from_jwt.return_value = mock.Mock(key=KEY.public_key())
    with mock.patch.object(google, "_keys", return_value=keys):
        yield keys


def post(credential):
    return APIClient().post("/api/auth/google/", {"credential": credential}, format="json")


def test_an_existing_user_signs_in_by_email():
    user = UserFactory(email="Olena@Example.com", role="TECHNOLOGIST")
    res = post(id_token())
    assert res.status_code == 200, res.data
    me = APIClient()
    me.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")
    assert me.get("/api/me/").data["username"] == user.username
    assert res.data["refresh"]
    user.refresh_from_db()
    assert user.last_login is not None
    assert AuditLog.objects.filter(action="google_login", entity_id=user.pk).exists()


@pytest.mark.parametrize(
    ("token", "status"),
    [
        (lambda: id_token(email="nobody@example.com"), 403),
        (lambda: id_token(email_verified=False), 401),
        (lambda: id_token(aud="someone-else"), 401),
        (lambda: id_token(iss="https://evil.example.org"), 401),
        (lambda: id_token(exp=int(time.time()) - 3600), 401),
        (lambda: id_token(key=OTHER_KEY), 401),
        (lambda: "not-a-token", 401),
    ],
)
def test_bad_or_foreign_tokens_are_refused(token, status):
    UserFactory(email="olena@example.com")
    res = post(token())
    assert res.status_code == status
    assert "access" not in res.data


def test_no_sign_in_for_inactive_or_ambiguous_users():
    UserFactory(email="olena@example.com", is_active=False)
    assert post(id_token()).status_code == 403
    UserFactory(email="olena@example.com")
    UserFactory(email="OLENA@example.com")
    res = post(id_token())
    assert res.status_code == 403 and "кількох" in res.data["detail"]


def test_not_configured_and_google_unreachable(settings, google_keys):
    google_keys.get_signing_key_from_jwt.side_effect = jwt.PyJWKClientConnectionError("timeout")
    assert post(id_token()).status_code == 503
    settings.GOOGLE_CLIENT_ID = ""
    assert post(id_token()).status_code == 503
    assert post("").status_code == 400


def test_sign_in_options(settings):
    res = APIClient().get("/api/auth/options/")
    assert res.data == {"google_client_id": CLIENT_ID, "password_reset_url": "/api/account/password-reset/"}
    settings.GOOGLE_CLIENT_ID = ""
    assert APIClient().get("/api/auth/options/").data["google_client_id"] is None


def test_the_keys_client_is_created_once():
    with mock.patch.object(google, "_jwks", None):
        first = REAL_KEYS()
        assert isinstance(first, jwt.PyJWKClient) and REAL_KEYS() is first


def test_sign_in_options_do_not_use_up_the_anonymous_limit(settings):
    from django.core.cache import cache

    cache.clear()
    client = APIClient()
    for _ in range(40):  # more than THROTTLE_ANON (30/min)
        assert client.get("/api/auth/options/").status_code == 200


# --- the Google account photo becomes the avatar once ---


def _png() -> bytes:
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (96, 96), (200, 80, 40)).save(out, "PNG")
    return out.getvalue()


PICTURE = "https://lh3.googleusercontent.com/a/ACg8oc-photo=s96-c"


@pytest.fixture
def eager(settings):
    settings.CELERY_TASK_ALWAYS_EAGER = True
    from config.celery import app

    app.conf.task_always_eager = True
    yield
    app.conf.task_always_eager = False


def test_google_photo_becomes_the_avatar_when_there_is_none(eager, django_capture_on_commit_callbacks):
    user = UserFactory(email="olena@example.com")
    with (
        mock.patch.object(google, "download_picture", return_value=_png()) as dl,
        django_capture_on_commit_callbacks(execute=True),
    ):
        assert post(id_token(picture=PICTURE)).status_code == 200
    dl.assert_called_once_with(PICTURE)
    user.refresh_from_db()
    assert user.avatar_updated_at is not None
    assert user.avatar.data[:4] == b"RIFF"  # WebP
    # the next sign-in does not download it again
    with (
        mock.patch.object(google, "download_picture") as dl,
        django_capture_on_commit_callbacks(execute=True),
    ):
        post(id_token(picture=PICTURE))
    dl.assert_not_called()


def test_own_or_removed_avatar_is_not_replaced(eager, django_capture_on_commit_callbacks):
    from apps.core import services

    user = UserFactory(email="olena@example.com")
    services.set_avatar(user, user, _png())
    services.remove_avatar(user, user)  # the user removed the photo on purpose
    with (
        mock.patch.object(google, "download_picture") as dl,
        django_capture_on_commit_callbacks(execute=True),
    ):
        assert post(id_token(picture=PICTURE)).status_code == 200
    dl.assert_not_called()
    user.refresh_from_db()
    assert user.avatar_updated_at is None


def test_failed_download_or_bad_picture_keeps_initials(eager, django_capture_on_commit_callbacks):
    user = UserFactory(email="olena@example.com")
    for raw in (None, b"not an image"):
        with (
            mock.patch.object(google, "download_picture", return_value=raw),
            django_capture_on_commit_callbacks(execute=True),
        ):
            assert post(id_token(picture=PICTURE)).status_code == 200
        user.refresh_from_db()
        assert user.avatar_updated_at is None


def test_queue_outage_does_not_break_sign_in(django_capture_on_commit_callbacks):
    from apps.core import tasks

    UserFactory(email="olena@example.com")
    with (
        mock.patch.object(tasks.google_avatar, "delay", side_effect=ConnectionError("redis down")),
        django_capture_on_commit_callbacks(execute=True),
    ):
        assert post(id_token(picture=PICTURE)).status_code == 200


@pytest.mark.parametrize(
    ("picture", "expected"),
    [
        (PICTURE, "https://lh3.googleusercontent.com/a/ACg8oc-photo=s256-c"),
        ("https://lh3.googleusercontent.com/a/x", "https://lh3.googleusercontent.com/a/x=s256-c"),
        ("http://lh3.googleusercontent.com/a/x", None),
        ("https://evil.example.com/a.png", None),
        ("https://googleusercontent.com.evil.com/a", None),
        ("https://lh3.googleusercontent.com:8443/a", None),
        ("file:///etc/passwd", None),
    ],
)
def test_only_google_photo_urls_are_fetched(picture, expected):
    assert google.picture_url(picture) == expected


def test_download_picture_reads_the_google_photo():
    response = mock.MagicMock(status=200)
    response.__enter__.return_value = response
    response.read.return_value = b"img"
    opener = mock.Mock()
    opener.open.return_value = response
    with mock.patch("urllib.request.build_opener", return_value=opener):
        assert google.download_picture(PICTURE) == b"img"
        opener.open.side_effect = OSError("timeout")
        assert google.download_picture(PICTURE) is None
    assert google.download_picture("https://evil.example.com/a.png") is None

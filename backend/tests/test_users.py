"""Профіль користувача, аватари й керування користувачами."""

from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from apps.core import avatars
from apps.core.models import AuditLog, User, UserAvatar

pytestmark = pytest.mark.django_db

STRONG = "Ky1vTort-2026"


def _png(w: int = 600, h: int = 400, mode: str = "RGB") -> bytes:
    out = BytesIO()
    Image.new(mode, (w, h), (200, 80, 40, 128) if mode == "RGBA" else (200, 80, 40)).save(out, "PNG")
    return out.getvalue()


def _file(data: bytes, name: str = "a.png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, data, content_type="image/png")


def test_me_profile_read_and_update(make_client):
    c = make_client("PRODUCTION")
    r = c.get("/api/me/")
    assert r.status_code == 200 and r.data["avatar_url"] is None and r.data["theme"] == "system"
    r = c.patch(
        "/api/me/",
        {
            "last_name": " Шевченко ",
            "first_name": "Олена",
            "patronymic": "Петрівна",
            "email": "Olena@Example.com",
            "phone": "+380 (67) 123-45-67",
            "position": "Майстер цеху",
            "language": "en",
            "theme": "dark",
            "role": "ADMIN",  # read-only: ignored
            "username": "hacker",  # read-only: ignored
        },
        format="json",
    )
    assert r.status_code == 200, r.data
    assert r.data["full_name"] == "Шевченко Олена Петрівна"
    assert r.data["email"] == "olena@example.com" and r.data["role"] == "PRODUCTION"
    assert r.data["username"] == c.user.username and r.data["language"] == "en"
    entry = AuditLog.objects.get(action="profile")
    assert entry.after["position"] == "Майстер цеху" and "password" not in entry.after


def test_profile_validation(make_client):
    c = make_client("VIEWER")
    other = make_client("VIEWER")
    other.patch("/api/me/", {"email": "taken@example.com"}, format="json")
    r = c.patch("/api/me/", {"email": "TAKEN@example.com"}, format="json")
    assert r.status_code == 400 and "email" in r.data
    assert c.patch("/api/me/", {"phone": "дзвоніть"}, format="json").status_code == 400
    assert c.patch("/api/me/", {"theme": "pink"}, format="json").status_code == 400


def test_change_own_password(make_client):
    c = make_client("TECHNOLOGIST")
    bad = c.post("/api/me/password/", {"old_password": "wrong", "new_password": STRONG}, format="json")
    assert bad.status_code == 400 and "old_password" in bad.data
    weak = c.post("/api/me/password/", {"old_password": "pass12345", "new_password": "12345678"}, format="json")
    assert weak.status_code == 400 and "new_password" in weak.data
    ok = c.post("/api/me/password/", {"old_password": "pass12345", "new_password": STRONG}, format="json")
    assert ok.status_code == 200 and ok.data["access"] and ok.data["refresh"]
    c.user.refresh_from_db()
    assert c.user.check_password(STRONG)
    assert AuditLog.objects.filter(action="password", entity_id=c.user.pk).exists()


def test_avatar_upload_is_normalized_and_served_by_signed_url(make_client, client):
    c = make_client("ECONOMIST")
    r = c.post("/api/me/avatar/", {"file": _file(_png(mode="RGBA"))}, format="multipart")
    assert r.status_code == 200, r.data
    url = r.data["avatar_url"]
    assert url.startswith("/api/avatars/")
    stored = UserAvatar.objects.get(user=c.user)
    with Image.open(BytesIO(bytes(stored.data))) as img:
        assert img.format == "WEBP" and img.size == (256, 256)
    # an <img> sends no JWT: the signed URL works without authentication and is cached
    pic = client.get(url)
    assert pic.status_code == 200 and pic["Content-Type"] == "image/webp"
    assert "immutable" in pic["Cache-Control"]
    # a forged token or another user's id is refused
    assert client.get("/api/avatars/forged/").status_code == 404
    # removing it invalidates the old link
    r = c.delete("/api/me/avatar/")
    assert r.status_code == 200 and r.data["avatar_url"] is None
    assert client.get(url).status_code == 404


def test_avatar_rejects_non_images_and_bombs(make_client, monkeypatch):
    c = make_client("VIEWER")
    r = c.post("/api/me/avatar/", {"file": _file(b"<svg onload=alert(1)>", "x.svg")}, format="multipart")
    assert r.status_code == 400 and "file" in r.data
    assert c.post("/api/me/avatar/", {}, format="multipart").status_code == 400
    monkeypatch.setattr(avatars, "MAX_PIXELS", 100)
    assert c.post("/api/me/avatar/", {"file": _file(_png())}, format="multipart").status_code == 400
    monkeypatch.setattr(avatars, "MAX_BYTES", 10)
    assert c.post("/api/me/avatar/", {"file": _file(_png())}, format="multipart").status_code == 400


def test_users_admin_only(make_client):
    for role in ("HEAD_TECHNOLOGIST", "TECHNOLOGIST", "ECONOMIST", "PRODUCTION", "VIEWER"):
        c = make_client(role)
        assert c.get("/api/users/").status_code == 403
        assert c.post("/api/users/", {"username": "x", "password": STRONG}, format="json").status_code == 403


def test_admin_creates_edits_and_deactivates_user(make_client):
    admin = make_client("ADMIN")
    r = admin.post(
        "/api/users/",
        {
            "username": "olena",
            "password": STRONG,
            "last_name": "Коваль",
            "first_name": "Олена",
            "email": "olena@cake.ua",
            "role": "TECHNOLOGIST",
            "position": "Технолог",
        },
        format="json",
    )
    assert r.status_code == 201, r.data
    assert "password" not in r.data and r.data["role_name"] == "Технолог"
    uid = r.data["id"]
    assert User.objects.get(pk=uid).check_password(STRONG)
    dup = admin.post("/api/users/", {"username": "OLENA", "password": STRONG}, format="json")
    assert dup.status_code == 400 and "username" in dup.data
    weak = admin.post("/api/users/", {"username": "ivan", "password": "ivan"}, format="json")
    assert weak.status_code == 400 and "password" in weak.data

    r = admin.patch(f"/api/users/{uid}/", {"role": "HEAD_TECHNOLOGIST", "phone": "+380671234567"}, format="json")
    assert r.status_code == 200 and r.data["role"] == "HEAD_TECHNOLOGIST"
    r = admin.patch(f"/api/users/{uid}/", {"is_active": False}, format="json")
    assert r.status_code == 200 and r.data["is_active"] is False
    actions = list(AuditLog.objects.filter(entity="core.user", entity_id=uid).values_list("action", flat=True))
    assert sorted(actions) == ["create", "deactivate", "update"]

    assert admin.post(f"/api/users/{uid}/password/", {"password": "Nove-Tisto-77"}, format="json").status_code == 204
    assert User.objects.get(pk=uid).check_password("Nove-Tisto-77")

    r = admin.post(f"/api/users/{uid}/avatar/", {"file": _file(_png())}, format="multipart")
    assert r.status_code == 200 and r.data["avatar_url"]
    # no physical delete: the employee stays in the audit log and documents
    assert admin.delete(f"/api/users/{uid}/").status_code == 405

    found = admin.get("/api/users/", {"search": "Коваль"}).data
    assert found["count"] == 1 and found["results"][0]["username"] == "olena"
    assert admin.get("/api/users/", {"is_active": "false"}).data["count"] == 1


def test_admin_cannot_lock_everybody_out(make_client):
    admin = make_client("ADMIN")
    me = admin.user.pk
    r = admin.patch(f"/api/users/{me}/", {"is_active": False}, format="json")
    assert r.status_code == 400
    r = admin.patch(f"/api/users/{me}/", {"role": "VIEWER"}, format="json")
    assert r.status_code == 400
    other = make_client("ADMIN")
    # the other admin may demote this one, but not the last remaining active admin
    assert other.patch(f"/api/users/{me}/", {"role": "VIEWER"}, format="json").status_code == 200
    assert User.objects.get(pk=me).role == "VIEWER"
    third = User.objects.create_user(username="boss", password="x", role="ADMIN", is_active=False)
    c = APIClient()
    c.force_authenticate(third)
    assert c.patch(f"/api/users/{other.user.pk}/", {"is_active": False}, format="json").status_code == 400


def test_email_notifications_respect_the_profile_switch(make_client, settings, mailoutbox):
    from apps.core.models import Notification
    from apps.core.tasks import email_notifications

    on = make_client("ECONOMIST")
    off = make_client("ECONOMIST")
    on.patch("/api/me/", {"email": "on@cake.ua"}, format="json")
    off.patch("/api/me/", {"email": "off@cake.ua", "email_notifications": False}, format="json")
    Notification.objects.create(role="ECONOMIST", level="DANGER", title="Ціна зросла", key="t:1")
    email_notifications()
    assert [m.to for m in mailoutbox] == [["on@cake.ua"]]


def test_login_updates_last_login_and_deactivated_user_is_locked_out(client):
    from rest_framework.test import APIClient as Api

    u = User.objects.create_user(username="cook", password=STRONG, role="PRODUCTION")
    r = client.post("/api/auth/token/", {"username": "cook", "password": STRONG})
    assert r.status_code == 200
    u.refresh_from_db()
    assert u.last_login is not None
    api = Api()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
    assert api.get("/api/me/").status_code == 200
    u.is_active = False
    u.save()
    assert api.get("/api/me/").status_code == 401  # a token issued before deactivation stops working
    assert client.post("/api/auth/refresh/", {"refresh": r.data["refresh"]}).status_code == 401
    assert client.post("/api/auth/token/", {"username": "cook", "password": STRONG}).status_code == 401


def test_new_password_ends_other_sessions(client):
    """Токени, видані до зміни пароля, більше не діють: ні доступу, ні оновлення. Нова пара з відповіді — діє."""
    User.objects.create_user(username="tok", password="pass12345", role="TECHNOLOGIST")
    old = client.post("/api/auth/token/", {"username": "tok", "password": "pass12345"}).json()
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {old['access']}")
    assert api.get("/api/me/").status_code == 200
    assert client.post("/api/auth/refresh/", {"refresh": old["refresh"]}).status_code == 200

    r = api.post("/api/me/password/", {"old_password": "pass12345", "new_password": STRONG}, format="json")
    assert r.status_code == 200
    assert api.get("/api/me/").status_code == 401
    assert client.post("/api/auth/refresh/", {"refresh": old["refresh"]}).status_code == 401

    api.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
    assert api.get("/api/me/").status_code == 200
    assert client.post("/api/auth/refresh/", {"refresh": r.data["refresh"]}).status_code == 200


def test_admin_password_reset_ends_user_sessions(make_client, client):
    admin = make_client("ADMIN")
    user = User.objects.create_user(username="victim", password="pass12345", role="VIEWER")
    old = client.post("/api/auth/token/", {"username": "victim", "password": "pass12345"}).json()
    assert admin.post(f"/api/users/{user.pk}/password/", {"password": STRONG}, format="json").status_code in (200, 204)
    assert client.post("/api/auth/refresh/", {"refresh": old["refresh"]}).status_code == 401


def test_refresh_rotates_and_old_token_is_single_use(client):
    """Оновлення видає новий токен оновлення; старий одразу потрапляє в чорний список."""
    User.objects.create_user(username="rot", password="pass12345", role="TECHNOLOGIST")
    pair = client.post("/api/auth/token/", {"username": "rot", "password": "pass12345"}).json()
    r = client.post("/api/auth/refresh/", {"refresh": pair["refresh"]})
    assert r.status_code == 200
    assert r.json()["refresh"] != pair["refresh"]
    assert client.post("/api/auth/refresh/", {"refresh": pair["refresh"]}).status_code == 401
    assert client.post("/api/auth/refresh/", {"refresh": r.json()["refresh"]}).status_code == 200


def test_logout_blacklists_refresh(client):
    """«Вийти» відкликає токен оновлення на сервері; повторний чи зіпсований токен — теж 204."""
    User.objects.create_user(username="out", password="pass12345", role="VIEWER")
    pair = client.post("/api/auth/token/", {"username": "out", "password": "pass12345"}).json()
    assert client.post("/api/auth/logout/", {"refresh": pair["refresh"]}).status_code == 204
    assert client.post("/api/auth/refresh/", {"refresh": pair["refresh"]}).status_code == 401
    assert client.post("/api/auth/logout/", {"refresh": pair["refresh"]}).status_code == 204
    assert client.post("/api/auth/logout/", {"refresh": "garbage"}).status_code == 204

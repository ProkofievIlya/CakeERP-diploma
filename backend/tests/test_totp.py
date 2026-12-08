"""Двофакторний вхід (TOTP): коди за RFC 6238, увімкнення з профілю, вхід з кодом, скидання адміністратором."""

import pytest

from apps.core import totp
from apps.core.models import User

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890", RFC 6238 appendix B


@pytest.mark.parametrize(
    ("now", "code"),
    [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")],
)
def test_codes_match_rfc_6238(now, code):
    assert totp.code_at(RFC_SECRET, totp.current_step(now)) == code


def test_verify_window_and_replay():
    now = 1_000_000_000.0
    step = totp.current_step(now)
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step - 1), None, now) == step - 1  # clock drift
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step - 2), None, now) is None
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, step), step, now) is None  # already used
    assert totp.verify(RFC_SECRET, "12 34", None, now) is None
    uri = totp.provisioning_uri(RFC_SECRET, "admin")
    assert uri.startswith("otpauth://totp/CakeERP%3Aadmin?") and f"secret={RFC_SECRET}" in uri


def _now_code(user: User) -> str:
    user.refresh_from_db()
    return totp.code_at(user.totp_secret, totp.current_step())


@pytest.mark.django_db
def test_enable_then_sign_in_needs_code(client, make_client):
    api = make_client("ADMIN")
    user = api.user  # type: ignore[attr-defined]
    user.set_password("pass12345")
    user.save()
    setup = api.post("/api/me/totp/setup/").json()
    assert setup["uri"].startswith("otpauth://")
    # the browser draws an SVG in <img> only as a standalone document with the SVG namespace
    from urllib.parse import unquote

    assert setup["qr"].startswith("data:image/svg+xml") and "xmlns='http://www.w3.org/2000/svg'" in unquote(setup["qr"])
    assert api.post("/api/me/totp/enable/", {"code": "000000"}).status_code == 400
    r = api.post("/api/me/totp/enable/", {"code": _now_code(user)})
    assert r.status_code == 200 and r.json()["totp_enabled"] is True
    assert api.post("/api/me/totp/setup/").status_code == 400  # turn off first to change the phone

    creds = {"username": user.username, "password": "pass12345"}
    no_code = client.post("/api/auth/token/", creds)
    assert no_code.status_code == 400 and "otp" in no_code.json()
    assert client.post("/api/auth/token/", {**creds, "otp": "000000"}).status_code == 400
    user.refresh_from_db()
    user.totp_last_step = None  # the enabling code was this step: let this test sign in within the same 30 s
    user.save()
    ok = client.post("/api/auth/token/", {**creds, "otp": _now_code(user)})
    assert ok.status_code == 200 and "access" in ok.json()
    again = client.post("/api/auth/token/", {**creds, "otp": _now_code(user)})
    assert again.status_code == 400  # one code, one sign-in
    assert (
        client.post("/api/auth/token/", {"username": user.username, "password": "wrong", "otp": "1"}).status_code == 401
    )


@pytest.mark.django_db
def test_disable_needs_password_and_admin_can_reset(make_client):
    admin = make_client("ADMIN")
    tech = make_client("TECHNOLOGIST")
    me = tech.user  # type: ignore[attr-defined]
    me.set_password("pass12345")
    me.save()
    tech.post("/api/me/totp/setup/")
    tech.post("/api/me/totp/enable/", {"code": _now_code(me)})
    assert tech.post("/api/me/totp/disable/", {"password": "wrong"}).status_code == 400
    assert tech.post("/api/me/totp/disable/", {"password": "pass12345"}).json()["totp_enabled"] is False
    me.refresh_from_db()
    assert me.totp_secret == "" and me.totp_last_step is None

    tech.post("/api/me/totp/setup/")
    tech.post("/api/me/totp/enable/", {"code": _now_code(me)})
    assert tech.post(f"/api/users/{me.pk}/totp-reset/").status_code == 403  # admins only
    r = admin.post(f"/api/users/{me.pk}/totp-reset/")
    assert r.status_code == 200 and r.json()["totp_enabled"] is False


@pytest.mark.django_db
def test_google_sign_in_refused_with_two_factor(monkeypatch, client):
    from apps.core import google

    u = User.objects.create_user(username="g", password="pass12345", email="g@example.com", role="VIEWER")
    u.totp_enabled, u.totp_secret = True, RFC_SECRET
    u.save()
    monkeypatch.setattr(google, "verify", lambda credential: {"email": "g@example.com"})
    r = client.post("/api/auth/google/", {"credential": "x"}, content_type="application/json")
    assert r.status_code == 403 and "двофакторний" in r.json()["detail"]

"""Ліміт спроб входу: адреса клієнта за проксі (TRUSTED_PROXIES) і неможливість обійти ліміт підміною X-Forwarded-For."""

from typing import Any

import pytest
from django.test import Client, RequestFactory
from rest_framework.test import APIClient

from apps.core.models import User
from apps.core.throttling import client_ip

LIMIT = 10  # THROTTLE_LOGIN by default
WRONG = {"username": "nobody", "password": "wrong-password"}


@pytest.fixture
def behind_one_proxy(settings: Any) -> None:
    """Як за Nginx із Compose: проксі в приватній мережі дописує адресу клієнта в кінець X-Forwarded-For."""
    settings.TRUSTED_PROXIES = "private"


def _ip(xff: str | None, remote: str = "10.0.0.2") -> str:
    meta = {"REMOTE_ADDR": remote}
    if xff is not None:
        meta["HTTP_X_FORWARDED_FOR"] = xff
    return client_ip(RequestFactory().get("/", **meta))


def test_without_a_proxy_the_header_is_ignored() -> None:
    # the TCP peer is not one of our proxies: whatever it wrote into the header is its own
    assert _ip("1.2.3.4", remote="203.0.113.7") == "203.0.113.7"


def test_client_is_the_first_address_that_is_not_our_proxy(behind_one_proxy: None) -> None:
    assert _ip("198.51.100.9") == "198.51.100.9"
    # the client wrote the left part itself: only the right end, appended by the proxy, counts
    assert _ip("1.1.1.1, 2.2.2.2, 198.51.100.9") == "198.51.100.9"
    assert _ip(" 1.1.1.1 ,198.51.100.9 ") == "198.51.100.9"
    assert _ip(None) == "10.0.0.2"
    assert _ip("not-an-ip, 198.51.100.9") == "198.51.100.9"
    assert _ip("10.1.1.1, 10.0.0.3") == "10.1.1.1"  # the whole chain is ours: the leftmost one


def test_render_chains_through_the_site_and_directly(settings: Any) -> None:
    """Ланцюги, як на колишньому Render (07.12.2026): через сайт — Cloudflare двічі й два внутрішні проксі, напряму — менше."""
    settings.TRUSTED_PROXIES = "private,cloudflare"
    via_site = "77.239.161.57, 162.158.41.62, 162.158.41.62, 10.198.224.133, 10.193.141.150"
    assert _ip(via_site, remote="10.193.141.150") == "77.239.161.57"
    assert _ip("6.6.6.6," + via_site, remote="10.193.141.150") == "77.239.161.57"
    direct = "6.6.6.6, 7.7.7.7, 77.239.161.57, 172.70.1.2, 10.198.224.133"
    assert _ip(direct, remote="10.193.141.150") == "77.239.161.57"
    assert _ip("2a01:db8::5, 2606:4700::1", remote="10.0.0.9") == "2a01:db8::5"
    # without the cloudflare group the Cloudflare address would be taken for the client
    settings.TRUSTED_PROXIES = "private"
    assert _ip(via_site, remote="10.193.141.150") == "162.158.41.62"


def test_custom_networks(settings: Any) -> None:
    settings.TRUSTED_PROXIES = "203.0.113.0/24"
    assert _ip("1.1.1.1, 198.51.100.9", remote="203.0.113.10") == "198.51.100.9"
    assert _ip("1.1.1.1", remote="10.0.0.2") == "10.0.0.2"  # 10/8 is not trusted here


@pytest.mark.django_db
def test_login_is_limited_per_client(behind_one_proxy: None) -> None:
    client = APIClient()
    for _ in range(LIMIT):
        r = client.post("/api/auth/token/", WRONG, format="json", HTTP_X_FORWARDED_FOR="198.51.100.9")
        assert r.status_code == 401
    r = client.post("/api/auth/token/", WRONG, format="json", HTTP_X_FORWARDED_FOR="198.51.100.9")
    assert r.status_code == 429
    # another client is not affected
    r = client.post("/api/auth/token/", WRONG, format="json", HTTP_X_FORWARDED_FOR="198.51.100.10")
    assert r.status_code == 401


@pytest.mark.django_db
def test_forged_forwarded_for_does_not_bypass_the_limit(behind_one_proxy: None) -> None:
    """Атака: кожна спроба з новою вигаданою адресою зліва; проксі все одно дописує справжню справа."""
    User.objects.create_user(username="tech", password="right-pass-123", role="TECHNOLOGIST")
    client = APIClient()
    codes = []
    for i in range(LIMIT + 5):
        forged = f"10.66.{i}.{i}, 172.16.0.{i}"
        r = client.post(
            "/api/auth/token/",
            {"username": "tech", "password": f"guess-{i}"},
            format="json",
            HTTP_X_FORWARDED_FOR=f"{forged}, 198.51.100.9",
        )
        codes.append(r.status_code)
    assert codes[:LIMIT] == [401] * LIMIT
    assert set(codes[LIMIT:]) == {429}
    # even the right password is refused until the window passes: brute force gains nothing
    r = client.post(
        "/api/auth/token/",
        {"username": "tech", "password": "right-pass-123"},
        format="json",
        HTTP_X_FORWARDED_FOR="9.9.9.9, 198.51.100.9",
    )
    assert r.status_code == 429


@pytest.mark.django_db
def test_without_proxies_forged_header_does_not_bypass_either(settings: Any) -> None:
    settings.TRUSTED_PROXIES = ""
    client = APIClient()
    codes = [
        client.post("/api/auth/token/", WRONG, format="json", HTTP_X_FORWARDED_FOR=f"10.0.0.{i}").status_code
        for i in range(LIMIT + 1)
    ]
    assert codes[-1] == 429


@pytest.mark.django_db
def test_workshop_and_admin_forms_share_the_limit(behind_one_proxy: None) -> None:
    web = Client(HTTP_X_FORWARDED_FOR="203.0.113.5")
    for _ in range(LIMIT // 2):
        assert web.post("/api/workshop/login/", WRONG).status_code == 200  # the form with an error
        assert web.post("/admin/login/", WRONG).status_code == 200
    r = web.post("/api/workshop/login/", WRONG)
    assert r.status_code == 429
    assert "Забагато спроб входу" in r.content.decode()
    assert web.post("/admin/login/", WRONG).status_code == 429
    assert web.get("/admin/login/").status_code == 200  # opening the form is not an attempt
    assert (
        APIClient()
        .post("/api/auth/token/", WRONG, format="json", HTTP_X_FORWARDED_FOR="1.1.1.1, 203.0.113.5")
        .status_code
        == 429
    )


@pytest.mark.django_db
def test_client_address_check_is_for_admins_only(make_client: Any, behind_one_proxy: None) -> None:
    admin = make_client("ADMIN")
    r = admin.get("/api/client-address/", HTTP_X_FORWARDED_FOR="6.6.6.6, 198.51.100.9", REMOTE_ADDR="10.0.0.2")
    assert r.status_code == 200
    assert r.json() == {
        "client_ip": "198.51.100.9",
        "remote_addr": "10.0.0.2",
        "forwarded_for": "6.6.6.6, 198.51.100.9",
        "trusted_proxies": "private",
    }
    assert make_client("TECHNOLOGIST").get("/api/client-address/").status_code == 403

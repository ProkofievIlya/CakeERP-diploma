"""Адреса клієнта за проксі й обмеження частоти спроб входу.

Запит до API проходить через проксі (Caddy і Nginx, або Cloudflare і балансувальники хостингу), і кожен проксі
дописує в кінець заголовка X-Forwarded-For адресу, від якої отримав запит. Усе, що лівіше, клієнт може надіслати
сам: якщо брати адресу з лівого краю чи весь заголовок цілком, підміною заголовка обходиться будь-яке обмеження.

Тому ланцюг читається справа наліво (X-Forwarded-For, потім адреса TCP-з'єднання) і пропускаються адреси довірених
проксі — мереж із `TRUSTED_PROXIES`. Перша недовірена адреса і є клієнтом: її дописав наш проксі, а не клієнт.
Кількість проксі при цьому неважлива. На колишньому Render вона була різна: запит через сайт (rewrite /api)
проходив Cloudflare двічі й два внутрішні проксі, а запит прямо на адресу API — менше. Правило діє для всіх
обмежень частоти DRF, входу через Google, форм входу цеху й адмінки і ліміту листів відновлення пароля.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Iterable
from functools import cache, wraps
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils.translation import gettext as _
from rest_framework.request import Request
from rest_framework.throttling import AnonRateThrottle, BaseThrottle, SimpleRateThrottle, UserRateThrottle

if TYPE_CHECKING:  # rest_framework.views imports the throttle classes from the settings: no import cycle at run time
    from rest_framework.views import APIView

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

#: службові й приватні мережі: Docker/Nginx/Caddy, внутрішні проксі хостингу, localhost
PRIVATE = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "::1/128",
    "fc00::/7",
    "fe80::/10",
)
#: адреси Cloudflare (https://www.cloudflare.com/ips/), якщо сайт за Cloudflare
CLOUDFLARE = (
    "173.245.48.0/20",
    "103.21.244.0/22",
    "103.22.200.0/22",
    "103.31.4.0/22",
    "141.101.64.0/18",
    "108.162.192.0/18",
    "190.93.240.0/20",
    "188.114.96.0/20",
    "197.234.240.0/22",
    "198.41.128.0/17",
    "162.158.0.0/15",
    "104.16.0.0/13",
    "104.24.0.0/14",
    "172.64.0.0/13",
    "131.0.72.0/22",
    "2400:cb00::/32",
    "2606:4700::/32",
    "2803:f800::/32",
    "2405:b500::/32",
    "2405:8100::/32",
    "2a06:98c0::/29",
    "2c0f:f248::/32",
)
_GROUPS = {"private": PRIVATE, "cloudflare": CLOUDFLARE}


@cache
def trusted_networks(spec: str) -> tuple[Network, ...]:
    """Мережі довірених проксі з рядка `TRUSTED_PROXIES`: через кому CIDR-и та групи `private`, `cloudflare`."""
    out: list[Network] = []
    for item in (x.strip() for x in spec.split(",")):
        if not item:
            continue
        out.extend(ipaddress.ip_network(cidr, strict=False) for cidr in _GROUPS.get(item.lower(), (item,)))
    return tuple(out)


def _is_trusted(addr: str, nets: Iterable[Network]) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False  # not an address at all: written by the client, so not a proxy of ours
    return any(ip in net for net in nets)


def client_ip(request: HttpRequest | Request) -> str:
    """Адреса клієнта: перша справа адреса ланцюга, що не належить довіреним проксі (див. docstring модуля)."""
    meta = request.META
    remote = str(meta.get("REMOTE_ADDR", ""))
    nets = trusted_networks(settings.TRUSTED_PROXIES)
    if not _is_trusted(remote, nets):
        return remote  # no proxy in front: the header, if any, was written by the client itself
    hops = [h.strip() for h in str(meta.get("HTTP_X_FORWARDED_FOR", "")).split(",") if h.strip()]
    for hop in reversed(hops):
        if not _is_trusted(hop, nets):
            return hop
    return hops[0] if hops else remote  # the whole chain is our proxies: the leftmost one is the closest to the client


class ClientIpMixin(BaseThrottle):
    """Обмеження рахує спроби за `client_ip`, а не за сирим X-Forwarded-For (типова поведінка DRF)."""

    def get_ident(self, request: Request) -> str:
        return client_ip(request)


class AnonThrottle(ClientIpMixin, AnonRateThrottle):
    """Загальний ліміт анонімних запитів (`THROTTLE_ANON`) за адресою клієнта."""


class UserThrottle(ClientIpMixin, UserRateThrottle):
    """Загальний ліміт запитів користувача (`THROTTLE_USER`); анонімні рахуються за адресою клієнта."""


class LoginThrottle(ClientIpMixin, SimpleRateThrottle):
    """Спроби входу з однієї адреси: `THROTTLE_LOGIN` (типово 10/хв) — окремо від загального ліміту анонімних запитів.

    Рахуються всі спроби, вдалі й ні: інакше перебір паролів просто чергував би їх зі вдалим входом.
    """

    scope = "login"

    def get_cache_key(self, request: Request, view: APIView) -> str:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


def throttle_login_form(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Той самий ліміт для POST серверних форм входу (адмінка Django); понад ліміт — 429 без перевірки пароля."""

    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if request.method == "POST" and not login_allowed(request):
            return HttpResponse(_("Забагато спроб входу. Спробуйте за хвилину."), status=429)
        return view(request, *args, **kwargs)

    return wrapped


def login_allowed(request: HttpRequest) -> bool:
    """Чи не вичерпано ліміт спроб входу з адреси клієнта (кожен виклик — одна спроба)."""
    return LoginThrottle().allow_request(request, None)  # type: ignore[arg-type]

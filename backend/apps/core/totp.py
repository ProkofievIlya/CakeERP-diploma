"""Одноразові коди для двофакторного входу (TOTP, RFC 6238): 6 цифр, крок 30 с, HMAC-SHA1 — як у Google
Authenticator, Microsoft Authenticator, 1Password тощо. Чисті функції без бази: стан (секрет і останній крок)
зберігає `User`, перевірку робить `services`."""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

DIGITS = 6
STEP = 30
ISSUER = "CakeERP"


def new_secret() -> str:
    """Новий секрет: 160 біт у Base32 без «=» (так його приймають застосунки-автентифікатори)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def code_at(secret: str, step: int) -> str:
    """Код для кроку часу `step` (HOTP від лічильника, RFC 4226)."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def current_step(now: float | None = None) -> int:
    """Номер 30-секундного кроку для моменту `now` (типово — зараз)."""
    return int((time.time() if now is None else now) // STEP)


def verify(secret: str, code: str, last_step: int | None, now: float | None = None) -> int | None:
    """Крок, якому відповідає код (допуск ±1 крок на розбіжність годинників), або None.

    Код кроку, не новішого за `last_step`, не приймається: той самий код не можна використати двічі."""
    code = "".join(code.split())
    if len(code) != DIGITS or not code.isdigit():
        return None
    now_step = current_step(now)
    for step in (now_step - 1, now_step, now_step + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def provisioning_uri(secret: str, account: str) -> str:
    """Адреса otpauth:// для QR-коду: застосунок покаже «CakeERP (логін)»."""
    label = quote(f"{ISSUER}:{account}")
    query = urlencode({"secret": secret, "issuer": ISSUER, "digits": DIGITS, "period": STEP})
    return f"otpauth://totp/{label}?{query}"

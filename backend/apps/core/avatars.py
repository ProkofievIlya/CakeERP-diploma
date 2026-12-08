"""Аватари користувачів: нормалізація картинки й підписані посилання.

Картинка зберігається в PostgreSQL (UserAvatar), а не на диску: диск контейнера ефемерний.
Будь-яке завантаження перекодовується в квадратний WebP 256×256 — так зникають EXIF (геомітки),
анімація і зайві мегабайти, а розмір у базі стає передбачуваним.
"""

from io import BytesIO

from django.core import signing
from django.utils.translation import gettext as _
from PIL import Image, ImageOps, UnidentifiedImageError

from .exceptions import DomainError
from .models import User

MAX_BYTES = 5 * 1024 * 1024  # what a user may upload; the stored picture is ~10-30 KB
MAX_PIXELS = 40_000_000  # decompression bombs: refuse before decoding
SIZE = 256
FORMATS = {"JPEG", "PNG", "WEBP", "GIF"}
_SALT = "cakeerp.avatar"


def normalize(raw: bytes) -> bytes:
    """Перевіряє завантажену картинку й повертає квадратний WebP SIZE×SIZE (центр, без EXIF)."""
    if len(raw) > MAX_BYTES:
        raise DomainError(_("Файл завеликий: до 5 МБ."), "file")
    try:
        with Image.open(BytesIO(raw)) as img:
            if img.format not in FORMATS:
                raise DomainError(_("Підходять лише JPEG, PNG, WebP або GIF."), "file")
            if img.width * img.height > MAX_PIXELS:
                raise DomainError(_("Зображення завелике за розміром у пікселях."), "file")
            img.seek(0)  # first frame of an animation
            pic = ImageOps.exif_transpose(img)
            if pic.mode in ("RGBA", "LA", "P"):
                pic = pic.convert("RGBA")
                bg = Image.new("RGB", pic.size, (255, 255, 255))
                bg.paste(pic, mask=pic.getchannel("A"))
                pic = bg
            else:
                pic = pic.convert("RGB")
            pic = ImageOps.fit(pic, (SIZE, SIZE), Image.Resampling.LANCZOS)
            out = BytesIO()
            pic.save(out, "WEBP", quality=85, method=6)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise DomainError(_("Не вдалося прочитати зображення."), "file") from exc


def token(user: User) -> str | None:
    """Підпис «користувач + версія аватара»: посилання не вгадати, а нова картинка отримує нове посилання."""
    if user.avatar_updated_at is None:
        return None
    return signing.dumps([user.pk, int(user.avatar_updated_at.timestamp())], salt=_SALT, compress=True)


def url(user: User) -> str | None:
    """Шлях до аватара для `<img src>` (картинка не потребує JWT-заголовка) або None, якщо аватара немає."""
    t = token(user)
    return f"/api/avatars/{t}/" if t else None


def unsign(value: str) -> tuple[int, int] | None:
    """Користувач і версія з підпису; None — підпис підроблено або пошкоджено."""
    try:
        uid, version = signing.loads(value, salt=_SALT)
        return int(uid), int(version)
    except (signing.BadSignature, TypeError, ValueError):
        return None

"""Спільні сервіси: нумерація документів, сповіщення, заміна рядків чернетки, профіль і керування користувачами."""

import re
from datetime import date
from typing import Any

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from . import avatars, live, totp
from .audit import log
from .exceptions import DomainError
from .models import DocumentCounter, Notification, User, UserAvatar
from .typing import Actor


@transaction.atomic
def next_number(prefix: str, on: date | None = None) -> str:
    """Наступний номер документа; рядок лічильника блокується, тож паралельні проведення ніколи не отримають
    однаковий номер."""
    year = (on or date.today()).year
    counter, _ = DocumentCounter.objects.select_for_update().get_or_create(prefix=prefix, year=year)
    counter.last += 1
    counter.save(update_fields=["last"])
    return f"{prefix}-{year}-{counter.last:05d}"


def notify(roles: list[str], key: str, title: str, body: str = "", level: str = "INFO", link: str = "") -> int:
    """Створює по одному сповіщенню на роль; наявний ключ пропускається (ідемпотентно). Повертає кількість створених.

    Суперкористувач бачить подію один раз (selectors.visible_notifications), тож і живу подію отримує один раз.
    """
    created = 0
    for role in roles:
        n, new = Notification.objects.get_or_create(
            key=f"{key}:{role}", defaults={"role": role, "title": title, "body": body, "level": level, "link": link}
        )
        if new:
            # the bell and a toast update at once (WebSocket), not at the next poll
            live.notification(n, superusers=not created)
        created += int(new)
    return created


@transaction.atomic
def replace_lines(doc: Any, lines_field: str, lines: list[dict[str, Any]], user: Actor) -> None:
    """Замінює рядки чернетки документа цілком. Рядки чернетки не мають власної історії,
    тож попередній набір іде в журнал аудиту перед заміною."""
    manager = getattr(doc, lines_field)
    model = manager.model
    fk = manager.field.name
    before = [
        {k: (str(v) if v is not None else None) for k, v in row.items()}
        for row in manager.values(*[f.attname for f in model._meta.concrete_fields if f.name not in ("id", fk)])
    ]
    manager.all().delete()
    model.objects.bulk_create(model(**{fk: doc, **ln}) for ln in lines)
    if before:
        log(user, doc, "lines", before={"lines": before}, after={"count": len(lines)})


# --- users: own profile and administration -------------------------------------------------------------------

#: what the user edits in the own profile; role, login and the active flag belong to the administrator
PROFILE_FIELDS = (
    "last_name",
    "first_name",
    "patronymic",
    "email",
    "phone",
    "position",
    "language",
    "theme",
    "email_notifications",
)
ADMIN_FIELDS = (*PROFILE_FIELDS, "username", "role", "is_active")
_PHONE = re.compile(r"^\+?[0-9 ()\-]{7,20}$")


def user_snapshot(u: User) -> dict[str, str | None]:
    """Стан користувача для журналу дій: без хешу пароля й байтів аватара."""
    snap = {f: getattr(u, f) for f in ADMIN_FIELDS}
    snap["avatar"] = u.avatar_updated_at.isoformat() if u.avatar_updated_at else None
    return {k: (str(v) if v is not None else None) for k, v in snap.items()}


def _clean(target: User | None, data: dict[str, Any]) -> dict[str, Any]:
    """Нормалізує й перевіряє поля профілю: email унікальний без урахування регістру, телефон — цифри."""
    out = {k: (v.strip() if isinstance(v, str) else v) for k, v in data.items()}
    email = out.get("email")
    if email:
        out["email"] = email = email.lower()
        others = User.objects.filter(email__iexact=email)
        if target is not None:
            others = others.exclude(pk=target.pk)
        if others.exists():
            raise DomainError(_("Цей email уже має інший користувач."), "email")
    phone = out.get("phone")
    if phone and not _PHONE.match(phone):
        raise DomainError(_("Телефон: цифри, пробіли, дужки, дефіс і «+» на початку, 7–20 символів."), "phone")
    username = out.get("username")
    if username:
        others = User.objects.filter(username__iexact=username)
        if target is not None:
            others = others.exclude(pk=target.pk)
        if others.exists():
            raise DomainError(_("Такий логін уже зайнятий."), "username")
    return out


def _check_password(password: str, user: User | None) -> None:
    try:
        validate_password(password, user)
    except DjangoValidationError as exc:
        raise DomainError(" ".join(exc.messages), "password", details=list(exc.messages)) from exc


def _active_admins_without(target: User) -> int:
    return User.objects.filter(role="ADMIN", is_active=True).exclude(pk=target.pk).count()


@transaction.atomic
def update_profile(user: User, data: dict[str, Any]) -> User:
    """Користувач змінює власний профіль (лише PROFILE_FIELDS); зміна йде в журнал дій."""
    clean = _clean(user, {k: v for k, v in data.items() if k in PROFILE_FIELDS})
    before = user_snapshot(user)
    for k, v in clean.items():
        setattr(user, k, v)
    if clean:
        user.save(update_fields=list(clean))
    after = user_snapshot(user)
    if before != after:
        log(user, user, "profile", before=before, after=after)
    return user


@transaction.atomic
def change_own_password(user: User, old: str, new: str) -> None:
    """Зміна власного пароля: потрібен чинний пароль, новий проходить валідатори Django."""
    if not user.check_password(old):
        raise DomainError(_("Поточний пароль введено неправильно."), "old_password")
    if old == new:
        raise DomainError(_("Новий пароль має відрізнятися від поточного."), "new_password")
    try:
        _check_password(new, user)
    except DomainError as exc:
        exc.field = "new_password"
        raise
    user.set_password(new)
    user.save(update_fields=["password"])
    log(user, user, "password")


@transaction.atomic
def create_user(actor: User, data: dict[str, Any], password: str) -> User:
    """Адміністратор створює користувача з роллю й початковим паролем."""
    clean = _clean(None, {k: v for k, v in data.items() if k in ADMIN_FIELDS})
    if not clean.get("username"):
        raise DomainError(_("Вкажіть логін."), "username")
    user = User(**clean)
    _check_password(password, user)
    user.set_password(password)
    user.save()
    log(actor, user, "create", after=user_snapshot(user))
    return user


@transaction.atomic
def update_user(actor: User, target: User, data: dict[str, Any]) -> User:
    """Адміністратор змінює дані, роль чи активність користувача.

    Себе не можна деактивувати чи позбавити ролі ADMIN, і в системі завжди лишається хоч один активний
    адміністратор — інакше керувати користувачами стане нікому.
    """
    target = User.objects.select_for_update().get(pk=target.pk)
    clean = _clean(target, {k: v for k, v in data.items() if k in ADMIN_FIELDS})
    if "username" in clean and not clean["username"]:
        raise DomainError(_("Вкажіть логін."), "username")
    losing_admin = (
        target.role == "ADMIN"
        and target.is_active
        and (clean.get("role", "ADMIN") != "ADMIN" or clean.get("is_active", True) is False)
    )
    if losing_admin:
        if target.pk == actor.pk:
            raise DomainError(_("Не можна деактивувати себе чи зняти з себе роль адміністратора."), "role")
        if not _active_admins_without(target):
            raise DomainError(_("У системі має лишитися хоча б один активний адміністратор."), "role")
    if clean.get("is_active") is False and target.pk == actor.pk:
        raise DomainError(_("Не можна деактивувати себе."), "is_active")
    before = user_snapshot(target)
    for k, v in clean.items():
        setattr(target, k, v)
    target.save()
    after = user_snapshot(target)
    if before != after:
        action = "update"
        if before["is_active"] != after["is_active"]:
            action = "activate" if target.is_active else "deactivate"
        log(actor, target, action, before=before, after=after)
    return target


@transaction.atomic
def set_user_password(actor: User, target: User, password: str) -> None:
    """Адміністратор задає новий пароль (наприклад, працівник забув свій)."""
    _check_password(password, target)
    target.set_password(password)
    target.save(update_fields=["password"])
    log(actor, target, "password")


@transaction.atomic
def set_avatar(actor: User, target: User, raw: bytes) -> User:
    """Зберігає аватар (перекодований у WebP 256×256) і нову версію для посилання."""
    data = avatars.normalize(raw)
    UserAvatar.objects.update_or_create(user=target, defaults={"data": data, "content_type": "image/webp"})
    before = user_snapshot(target)
    target.avatar_updated_at = timezone.now()
    target.save(update_fields=["avatar_updated_at"])
    log(actor, target, "avatar", before=before, after=user_snapshot(target))
    return target


@transaction.atomic
def remove_avatar(actor: User, target: User) -> User:
    """Прибирає аватар: у шапці знову показуються ініціали."""
    if target.avatar_updated_at is None:
        return target
    before = user_snapshot(target)
    UserAvatar.objects.filter(user=target).delete()
    target.avatar_updated_at = None
    target.save(update_fields=["avatar_updated_at"])
    log(actor, target, "avatar", before=before, after=user_snapshot(target))
    return target


# ---- two-factor sign-in (TOTP) --------------------------------------------------------------------------------


def totp_setup(user: User) -> str:
    """Початок увімкнення 2FA: новий секрет (поки не підтверджено кодом, вхід без змін). Повертає otpauth-адресу."""
    if user.totp_enabled:
        raise DomainError(_("Двофакторний вхід уже ввімкнено. Щоб змінити телефон, спершу вимкніть його."))
    user.totp_secret = totp.new_secret()
    user.save(update_fields=["totp_secret"])
    return totp.provisioning_uri(user.totp_secret, user.username)


@transaction.atomic
def totp_enable(user: User, code: str) -> None:
    """Підтвердження 2FA першим кодом із застосунку: відтепер вхід паролем потребує ще й коду."""
    u = User.objects.select_for_update().get(pk=user.pk)
    if u.totp_enabled:
        return
    if not u.totp_secret:
        raise DomainError(_("Спершу відскануйте QR-код у застосунку-автентифікаторі."))
    step = totp.verify(u.totp_secret, code, None)
    if step is None:
        raise DomainError(_("Код не підходить. Перевірте час на телефоні й введіть свіжий код."), "code")
    u.totp_enabled, u.totp_last_step = True, step
    u.save(update_fields=["totp_enabled", "totp_last_step"])
    log(u, u, "totp_on")


def _totp_off(actor: User, target: User) -> None:
    target.totp_enabled, target.totp_secret, target.totp_last_step = False, "", None
    target.save(update_fields=["totp_enabled", "totp_secret", "totp_last_step"])
    log(actor, target, "totp_off")


@transaction.atomic
def totp_disable(user: User, password: str) -> None:
    """Вимкнення 2FA власником: потрібен чинний пароль (украдений сеанс без пароля 2FA не зніме)."""
    if not user.check_password(password):
        raise DomainError(_("Поточний пароль введено неправильно."), "password")
    _totp_off(user, User.objects.select_for_update().get(pk=user.pk))


@transaction.atomic
def totp_reset(actor: User, target: User) -> None:
    """Адміністратор скидає 2FA працівника, який загубив телефон: далі вхід лише паролем, доки той не ввімкне знову."""
    _totp_off(actor, User.objects.select_for_update().get(pk=target.pk))


@transaction.atomic
def totp_check(user: User, code: str) -> bool:
    """Код під час входу: правильний і ще не використаний (крок новіший за останній) — запам'ятовує крок."""
    u = User.objects.select_for_update().get(pk=user.pk)
    step = totp.verify(u.totp_secret, code, u.totp_last_step)
    if step is None:
        return False
    u.totp_last_step = step
    u.save(update_fields=["totp_last_step"])
    return True

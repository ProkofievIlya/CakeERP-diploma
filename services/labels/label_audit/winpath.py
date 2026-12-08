"""Шляхи без кирилиці для Tesseract.

Tesseract на Windows відкриває файли «вузькими» функціями C, тому не бачить шляхів із кирилицею:
папка користувача «C:\\Users\\Іра», програма в «D:\\Робота\\Labels», тимчасові файли в профілі.
Тут — ASCII-двійник такої папки: коротке ім'я Windows (8.3) або, якщо їх вимкнено, копія даних
у C:\\ProgramData\\LabelAudit. Для ASCII-шляхів нічого не змінюється.
"""

from __future__ import annotations

import functools
import hashlib
import logging
import os
import shutil
import tempfile

log = logging.getLogger(__name__)


def _short(path: str) -> str:
    if os.name != "nt":
        return path
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(path, buffer, len(buffer)):
            return buffer.value
    except Exception:  # noqa: BLE001
        pass
    return path


def _ascii_roots() -> list[str]:
    roots = [os.environ.get("ProgramData", r"C:\ProgramData"), os.environ.get("PUBLIC", r"C:\Users\Public"), r"C:\Temp"]
    return [root for root in roots if root and root.isascii()]


def _same_tree(source: str, target: str) -> bool:
    for folder, _dirs, files in os.walk(source):
        rel = os.path.relpath(folder, source)
        for name in files:
            other = os.path.join(target, rel, name)
            if not os.path.isfile(other) or os.path.getsize(other) != os.path.getsize(os.path.join(folder, name)):
                return False
    return True


@functools.lru_cache(maxsize=16)
def ascii_dir(path: str) -> str:
    """Папка, яку Tesseract відкриє: сама path, її коротке ім'я або ASCII-копія."""
    if path.isascii() or os.name != "nt" or not os.path.isdir(path):
        return path
    short = _short(path)
    if short.isascii() and os.path.isdir(short):
        return short
    tag = hashlib.md5(os.path.abspath(path).encode("utf-8"), usedforsecurity=False).hexdigest()[:10]
    for root in _ascii_roots():
        target = os.path.join(root, "LabelAudit", f"{os.path.basename(path) if os.path.basename(path).isascii() else 'data'}_{tag}")
        try:
            if not _same_tree(path, target):
                shutil.copytree(path, target, dirs_exist_ok=True)
            log.info("Дані Tesseract у шляху з кирилицею — використовую копію %s", target)
            return target
        except OSError as exc:
            log.warning("Не вдалося скопіювати %s у %s: %s", path, target, exc)
    return path


@functools.lru_cache(maxsize=1)
def ascii_temp_dir() -> str | None:
    """Папка для тимчасових картинок, які читає tesseract.exe (None — звичайна тимчасова папка)."""
    temp = tempfile.gettempdir()
    if temp.isascii() or os.name != "nt":
        return None
    short = _short(temp)
    if short.isascii():
        return short
    for root in _ascii_roots():
        target = os.path.join(root, "LabelAudit", "tmp")
        try:
            os.makedirs(target, exist_ok=True)
            return target
        except OSError:
            continue
    return None

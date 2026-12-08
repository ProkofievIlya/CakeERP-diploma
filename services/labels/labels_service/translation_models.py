"""Офлайн-моделі перекладу на власному сервері: самі завантажуються з каталогу Argos Translate.

Без ключа DeepL і без картки: моделі OPUS-MT / Argos (CTranslate2) лежать у томі сервісу й перекладають
на тому ж процесорі. На старті сервісу фоновий потік докачує те, чого бракує, для мов зі змінної
LABELS_TRANSLATION_DOWNLOAD (наприклад «de,pl,en»): «мова → en» і «en → uk». Уже завантажене не качається
вдруге. Поки моделі качаються, переклад для цих мов ще недоступний, а сторінка показує, що їх готують.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("labels_service.translation")

INDEX_URL = "https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json"
# argos-net.com відповідає 403 на підпис бібліотеки: звичайний браузерний
_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) CakeERP-labels"}
_MIRRORS = ("https://argos-net.com/v1/", "https://data.argosopentech.com/argospm/v1/")
TARGET = "uk"

_state: dict[str, Any] = {"running": False, "done": [], "failed": [], "total": 0}
_MISSING = "такої моделі в каталозі Argos немає"
# Повтори після мережевих збоїв (секунди очікування перед кожним наступним колом)
RETRY_DELAYS = (120, 600, 1800)
_lock = threading.Lock()


def models_dir() -> Path | None:
    """Папка моделей сервісу (LABELS_TRANSLATION_MODELS) або None, якщо на цьому сервері моделей немає."""
    value = os.environ.get("LABELS_TRANSLATION_MODELS", "").strip()
    return Path(value) if value else None


def wanted_languages() -> list[str]:
    """Мови, моделі яких сервер має завантажити сам (LABELS_TRANSLATION_DOWNLOAD)."""
    raw = os.environ.get("LABELS_TRANSLATION_DOWNLOAD", "")
    return [code.strip() for code in raw.split(",") if code.strip() and code.strip() != TARGET]


def status() -> dict[str, Any]:
    """Чи качаються зараз моделі: для сторінки «Переклад»."""
    with _lock:
        return {
            "preparing": bool(_state["running"]),
            "done": len(_state["done"]),
            "total": int(_state["total"]),
            "failed": list(_state["failed"]),
        }


def needed_pairs(languages: list[str], index: dict[tuple[str, str], dict[str, Any]]) -> list[tuple[str, str]]:
    """Пари моделей для «мова → українська»: пряма, якщо є в каталозі, інакше через англійську."""
    pairs: list[tuple[str, str]] = []
    for code in languages:
        if (code, TARGET) in index:
            pairs.append((code, TARGET))
            continue
        if code != "en":
            pairs.append((code, "en"))
        pairs.append(("en", TARGET))
    return list(dict.fromkeys(pairs))


def mirrors(url: str) -> list[str]:
    """Посилання з каталогу і те саме ім'я файлу на дзеркалах."""
    name = url.rsplit("/", 1)[-1]
    found = [url]
    for base in _MIRRORS:
        if base + name not in found:
            found.append(base + name)
    return found


def _installed(folder: Path) -> set[tuple[str, str]]:
    from label_audit.translator import installed_packages

    return {(p.from_code, p.to_code) for p in installed_packages() if Path(p.path).parent == folder}


def provision(languages: list[str], folder: Path, client: httpx.Client | None = None) -> tuple[list[str], list[str]]:
    """Докачує моделі для мов у folder. Повертає (готові, помилки) — пари на кшталт «de→en»."""
    from label_audit.translator import unpack_argosmodel

    folder.mkdir(parents=True, exist_ok=True)
    own = client or httpx.Client(headers=_HEADERS, timeout=httpx.Timeout(60, read=300), follow_redirects=True)
    done: list[str] = []
    failed: list[str] = []
    try:
        entries = own.get(INDEX_URL).raise_for_status().json()
        index = {(str(e.get("from_code")), str(e.get("to_code"))): e for e in entries}
        pairs = needed_pairs(languages, index)
        have = _installed(folder)
        with _lock:
            _state["total"] = len(pairs)
        for pair in pairs:
            name = f"{pair[0]}→{pair[1]}"
            if pair in have:
                done.append(name)
            elif pair not in index:
                failed.append(f"{name}: {_MISSING}")
            else:
                error = _fetch_pair(own, index[pair], folder, unpack_argosmodel)
                (failed.append(f"{name}: {error}") if error else done.append(name))
            with _lock:
                _state["done"] = list(done)
                _state["failed"] = list(failed)
    finally:
        if client is None:
            own.close()
    return done, failed


def _fetch_pair(client: httpx.Client, entry: dict[str, Any], folder: Path, unpack: Any) -> str:
    links = [link for raw in entry.get("links", []) if str(raw).startswith("http") for link in mirrors(str(raw))]
    errors: list[str] = []
    for link in dict.fromkeys(links):
        fd, archive = tempfile.mkstemp(suffix=".argosmodel", dir=folder)
        os.close(fd)
        try:
            with client.stream("GET", link) as response:
                response.raise_for_status()
                with open(archive, "wb") as handle:
                    for chunk in response.iter_bytes(1 << 20):
                        handle.write(chunk)
            unpack(archive, str(folder))
            log.info("Модель перекладу %s встановлено", link.rsplit("/", 1)[-1])
            return ""
        except Exception as exc:  # мережа, дзеркало недоступне, пошкоджений архів — пробуємо наступне
            log.warning("Модель з %s не завантажено: %s", link, exc)
            errors.append(str(exc))
        finally:
            Path(archive).unlink(missing_ok=True)
    return errors[-1] if errors else "немає посилання"


def start_background() -> None:
    """На старті сервісу: докачати моделі у фоні, якщо сервер налаштовано на це (LABELS_TRANSLATION_DOWNLOAD)."""
    folder = models_dir()
    languages = wanted_languages()
    if folder is None or not languages:
        return

    def run() -> None:
        try:
            for delay in (0, *RETRY_DELAYS):
                time.sleep(delay)
                try:
                    done, failed = provision(languages, folder)
                except Exception as exc:  # без мережі сервіс працює далі, переклад — з тим, що вже є
                    log.warning("Каталог моделей перекладу недоступний: %s", exc)
                    with _lock:
                        _state["failed"] = [f"каталог Argos: {exc}"]
                    continue
                log.info("Моделі перекладу: готово %s, помилки %s", done, failed)
                if all(item.endswith(_MISSING) for item in failed):
                    return
        finally:
            with _lock:
                _state["running"] = False

    with _lock:
        if _state["running"]:
            return
        _state["running"] = True
    threading.Thread(target=run, name="translation-models", daemon=True).start()

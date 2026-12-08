"""Налаштування перевіряльника: ім'я в протоколі й шлях до Tesseract. Без вікна Qt."""

from __future__ import annotations

import getpass
import json
import os
from pathlib import Path


def app_home() -> Path:
    override = os.environ.get("LABEL_AUDIT_HOME", "").strip()
    if override:
        folder = Path(override)
    else:
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        folder = Path(root) / "LabelAudit"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _prefs_path() -> Path:
    return app_home() / "prefs.json"


def load_prefs() -> dict:
    path = _prefs_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_prefs(**updates: str) -> None:
    data = load_prefs()
    data.update(updates)
    _prefs_path().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def tesseract_override() -> str:
    path = str(load_prefs().get("tesseract", "") or "").strip().strip('"')
    return path if path and os.path.isfile(path) else ""


def checker_name() -> str:
    stored = str(load_prefs().get("checker", "") or "").strip()
    if stored:
        return stored
    try:
        return getpass.getuser()
    except Exception:
        return ""

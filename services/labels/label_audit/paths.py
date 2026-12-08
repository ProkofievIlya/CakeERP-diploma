"""Файли програми: у вихідному коді і в зібраній папці з exe."""

from __future__ import annotations

import os
import sys


def package_file(*parts: str) -> str:
    """Шлях до файлу, який їде разом із програмою.

    Спочатку шукає поруч із цим модулем, потім у папці, яку збирає PyInstaller.
    """
    roots = [os.path.dirname(os.path.abspath(__file__))]
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        roots.append(os.path.join(meipass, "label_audit"))
        roots.append(meipass)
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        roots.append(os.path.join(exe_dir, "_internal", "label_audit"))
        roots.append(exe_dir)
    for root in roots:
        path = os.path.join(root, *parts)
        if os.path.exists(path):
            return path
    return os.path.join(roots[0], *parts)

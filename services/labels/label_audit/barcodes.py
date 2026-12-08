"""Штрихкоди EAN-13 і EAN-8 на макеті: читання за ширинами штрихів і контрольна цифра.

Без сторонніх бібліотек: рядок пікселів перетворюється на смуги, смуги — на
модулі. Код приймається, лише якщо зійшлися захисні смуги, таблиця парності
і контрольна цифра. Читаються рядки й стовпці, в обох напрямках, тож код
боком чи догори ногами теж знаходиться.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

_L = {"0001101": 0, "0011001": 1, "0010011": 2, "0111101": 3, "0100011": 4,
      "0110001": 5, "0101111": 6, "0111011": 7, "0110111": 8, "0001011": 9}
_R = {"".join("1" if c == "0" else "0" for c in key): value for key, value in _L.items()}
_G = {key[::-1]: value for key, value in _R.items()}
_PARITY = {"LLLLLL": 0, "LLGLGG": 1, "LLGGLG": 2, "LLGGGL": 3, "LGLLGG": 4,
           "LGGLLG": 5, "LGGGLL": 6, "LGLGLG": 7, "LGLGGL": 8, "LGGLGL": 9}


@dataclass(frozen=True)
class Barcode:
    code: str
    kind: str  # EAN-13 або EAN-8
    valid: bool  # контрольна цифра зійшлася
    position: tuple[int, int]  # x, y у пікселях (приблизно)


def check_digit_ok(code: str) -> bool:
    digits = [int(c) for c in code]
    if len(digits) == 13:
        total = sum(d * (3 if i % 2 else 1) for i, d in enumerate(digits[:12]))
    elif len(digits) == 8:
        total = sum(d * (1 if i % 2 else 3) for i, d in enumerate(digits[:7]))
    else:
        return False
    return (10 - total % 10) % 10 == digits[-1]


def _runs(bits: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Смуги від першої темної до останньої темної: довжини і початки. Парні — темні."""
    changes = np.nonzero(np.diff(np.r_[0, bits.astype(np.int8), 0]))[0]
    return np.diff(changes), changes[:-1]


def _modules(runs: np.ndarray, total: int) -> str | None:
    width = runs.sum() / total
    if width < 1.0:
        return None
    mods = np.clip(np.round(runs / width).astype(int), 1, 4)
    if int(mods.sum()) != total:
        # Друк чи згладжування з’їли піксель: підправляємо смугу з найбільшою похибкою.
        error = runs / width - mods
        diff = total - int(mods.sum())
        if abs(diff) > 2:
            return None
        order = np.argsort(-error if diff > 0 else error)
        for idx in order[: abs(diff)]:
            mods[idx] += 1 if diff > 0 else -1
        if mods.min() < 1 or int(mods.sum()) != total:
            return None
    return "".join(("1" if i % 2 == 0 else "0") * n for i, n in enumerate(mods))


def _decode13(bits: str) -> str | None:
    if bits[:3] != "101" or bits[45:50] != "01010" or bits[92:] != "101":
        return None
    parity = ""
    digits: list[int] = []
    for i in range(6):
        chunk = bits[3 + 7 * i: 10 + 7 * i]
        if chunk in _L:
            parity += "L"
            digits.append(_L[chunk])
        elif chunk in _G:
            parity += "G"
            digits.append(_G[chunk])
        else:
            return None
    for i in range(6):
        chunk = bits[50 + 7 * i: 57 + 7 * i]
        if chunk not in _R:
            return None
        digits.append(_R[chunk])
    if parity not in _PARITY:
        return None
    return str(_PARITY[parity]) + "".join(map(str, digits))


def _decode8(bits: str) -> str | None:
    if bits[:3] != "101" or bits[31:36] != "01010" or bits[64:] != "101":
        return None
    digits: list[int] = []
    for i in range(4):
        chunk = bits[3 + 7 * i: 10 + 7 * i]
        if chunk not in _L:
            return None
        digits.append(_L[chunk])
    for i in range(4):
        chunk = bits[36 + 7 * i: 43 + 7 * i]
        if chunk not in _R:
            return None
        digits.append(_R[chunk])
    return "".join(map(str, digits))


def _scan_line(dark: np.ndarray) -> list[tuple[str, str, int]]:
    """Коди в одному рядку пікселів: (код, тип, зсув початку)."""
    found: list[tuple[str, str, int]] = []
    if dark.sum() < 30:
        return found
    runs, starts = _runs(dark)
    for elements, total, decoder, kind in ((59, 95, _decode13, "EAN-13"), (43, 67, _decode8, "EAN-8")):
        for start in range(0, len(runs) - elements + 1, 2):
            window = runs[start: start + elements]
            narrow = window.min()
            if window.max() > narrow * 6:
                continue
            # Тиха зона: перед кодом і після нього світла смуга щонайменше 3 модулі.
            module = window.sum() / total
            before = runs[start - 1] if start > 0 else 99
            after = runs[start + elements] if start + elements < len(runs) else 99
            if before < module * 3 or after < module * 3:
                continue
            bits = _modules(window, total)
            if bits is None:
                continue
            code = decoder(bits)
            if code is None:
                code = decoder(bits[::-1])
            if code:
                found.append((code, kind, int(starts[start])))
    return found


def find_barcodes(image: np.ndarray, step: int = 6) -> list[Barcode]:
    """Усі EAN-коди на зображенні (BGR або сіре). Один код — один запис."""
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape[:2]
    hits: dict[str, list[tuple[int, int, str]]] = {}
    for axis in (0, 1):
        lines = range(0, height, step) if axis == 0 else range(0, width, step)
        for index in lines:
            line = gray[index, :] if axis == 0 else gray[:, index]
            # Поріг посередині між найсвітлішим і найтемнішим пікселем рядка.
            low, high = int(line.min()), int(line.max())
            if high - low < 80:
                continue
            dark = line < (low + high) / 2
            for code, kind, offset in _scan_line(dark):
                point = (offset, index) if axis == 0 else (index, offset)
                hits.setdefault(code, []).append((point[0], point[1], kind))
    codes: list[Barcode] = []
    for code, points in hits.items():
        # Справжній код читається багатьма рядками поспіль; одиничний збіг — шум.
        if len(points) < 3:
            continue
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        codes.append(Barcode(code, points[0][2], check_digit_ok(code), (int(np.median(xs)), int(np.median(ys)))))
    codes.sort(key=lambda item: (item.position[1], item.position[0]))
    return codes

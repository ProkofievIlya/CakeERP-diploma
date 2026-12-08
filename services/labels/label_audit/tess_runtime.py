"""Tesseract у тому самому процесі.

Командний рядок щоразу заново читає українську, російську й англійську
моделі. Тут моделі завантажуються один раз, а картинка та сама: сірий текст,
той самий режим сторінки, ті самі слова й рамки.
"""

from __future__ import annotations

import atexit
import contextlib
import ctypes
import ctypes.util
import logging
import os
import threading
from ctypes import POINTER, c_char_p, c_float, c_int, c_ubyte, c_void_p

import cv2
import numpy as np

log = logging.getLogger("label_audit.ocr")

_RIL_TEXTLINE = 2
_RIL_WORD = 3
_LOCK = threading.Lock()
_LIBS: dict[str, ctypes.CDLL] = {}
_ENGINES: dict[tuple[str, str, str], c_void_p] = {}
_FAILED: set[tuple[str, str, str]] = set()
_BROKEN = False


def _shutdown() -> None:
    lib = next(iter(_LIBS.values()), None)
    if lib is None:
        return
    for handle in list(_ENGINES.values()):
        lib.TessBaseAPIDelete(handle)
    _ENGINES.clear()


atexit.register(_shutdown)


def read_tsv(image: np.ndarray, languages: str, data_dir: str, psm: int) -> list[dict] | None:
    """Слова з рамками. None — бібліотека недоступна, тоді читає командний рядок."""
    engine = _engine(languages, "", data_dir)
    if engine is None:
        return None
    with _LOCK:
        return _words(engine, image, psm)


def read_text(image: np.ndarray, languages: str, data_dir: str, psm: int, whitelist: str = "") -> str | None:
    engine = _engine(languages, whitelist, data_dir)
    if engine is None:
        return None
    lib = _library()
    if lib is None:
        return None
    with _LOCK:
        gray = _gray(image)
        if gray is None:
            return ""
        height, width = gray.shape[:2]
        lib.TessBaseAPISetPageSegMode(engine, psm)
        lib.TessBaseAPISetImage(engine, gray.ctypes.data_as(POINTER(c_ubyte)), width, height, 1, width)
        with _quiet_log():
            failed = lib.TessBaseAPIRecognize(engine, None) != 0
        if failed:
            lib.TessBaseAPIClear(engine)
            return ""
        pointer = lib.TessBaseAPIGetUTF8Text(engine)
        text = ""
        if pointer:
            raw = ctypes.cast(pointer, c_char_p).value or b""
            text = raw.decode("utf-8", "replace")
            lib.TessDeleteText(pointer)
        lib.TessBaseAPIClear(engine)
        return " ".join(text.split())


@contextlib.contextmanager
def _quiet_log():
    """Повідомлення «порожня сторінка» лишаються всередині бібліотеки й не сиплються в журнал."""
    saved = os.dup(2)
    sink = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(sink, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(sink)


def _words(engine: c_void_p, image: np.ndarray, psm: int) -> list[dict] | None:
    lib = _library()
    assert lib is not None
    gray = _gray(image)
    if gray is None:
        return []
    height, width = gray.shape[:2]
    lib.TessBaseAPISetPageSegMode(engine, psm)
    lib.TessBaseAPISetImage(engine, gray.ctypes.data_as(POINTER(c_ubyte)), width, height, 1, width)
    with _quiet_log():
        failed = lib.TessBaseAPIRecognize(engine, None) != 0
    if failed:
        # Збій бібліотеки — не «порожня картинка». None: прочитає командний рядок, а збій там порахується.
        lib.TessBaseAPIClear(engine)
        log.warning("Бібліотека Tesseract не розпізнала фрагмент, читаю через командний рядок")
        return None
    iterator = lib.TessBaseAPIGetIterator(engine)
    rows: list[dict] = []
    if iterator:
        page = lib.TessResultIteratorGetPageIterator(iterator)
        while True:
            pointer = lib.TessResultIteratorGetUTF8Text(iterator, _RIL_WORD)
            text = ""
            if pointer:
                raw = ctypes.cast(pointer, c_char_p).value or b""
                text = raw.decode("utf-8", "replace").strip()
                lib.TessDeleteText(pointer)
            confidence = float(lib.TessResultIteratorConfidence(iterator, _RIL_WORD))
            left, top, right, bottom = c_int(), c_int(), c_int(), c_int()
            lib.TessPageIteratorBoundingBox(
                page, _RIL_WORD, ctypes.byref(left), ctypes.byref(top), ctypes.byref(right), ctypes.byref(bottom)
            )
            line_left, line_top = c_int(), c_int()
            line_right, line_bottom = c_int(), c_int()
            lib.TessPageIteratorBoundingBox(
                page,
                _RIL_TEXTLINE,
                ctypes.byref(line_left),
                ctypes.byref(line_top),
                ctypes.byref(line_right),
                ctypes.byref(line_bottom),
            )
            if text and confidence >= 0:
                rows.append(
                    {
                        "text": text,
                        "conf": confidence,
                        "box": (left.value, top.value, max(1, right.value - left.value), max(1, bottom.value - top.value)),
                        "line": f"{line_top.value}-{line_left.value}-{line_bottom.value}",
                    }
                )
            if not lib.TessResultIteratorNext(iterator, _RIL_WORD):
                break
        lib.TessResultIteratorDelete(iterator)
    lib.TessBaseAPIClear(engine)
    return rows


def _gray(image: np.ndarray) -> np.ndarray | None:
    if image.size == 0:
        return None
    if image.ndim == 2:
        gray = image
    elif image.shape[2] == 4:
        gray = cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
    else:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return np.ascontiguousarray(gray)


def _engine(languages: str, whitelist: str, data_dir: str) -> c_void_p | None:
    global _BROKEN
    if _BROKEN:
        return None
    key = (languages, whitelist, os.path.abspath(data_dir))
    if key in _FAILED:
        return None
    cached = _ENGINES.get(key)
    if cached is not None:
        return cached
    lib = _library()
    if lib is None:
        return None
    with _LOCK:
        cached = _ENGINES.get(key)
        if cached is not None:
            return cached
        handle = lib.TessBaseAPICreate()
        if not handle:
            _BROKEN = True
            return None
        code = lib.TessBaseAPIInit3(handle, key[2].encode("utf-8"), languages.encode("utf-8"))
        if code != 0:
            lib.TessBaseAPIDelete(handle)
            log.warning("Tesseract у процесі не відкрив мови %s", languages)
            _FAILED.add(key)
            return None
        lib.TessBaseAPISetVariable(handle, b"preserve_interword_spaces", b"1")
        lib.TessBaseAPISetVariable(handle, b"debug_file", os.devnull.encode("ascii"))
        if hasattr(lib, "TessBaseAPISetSourceResolution"):
            lib.TessBaseAPISetSourceResolution(handle, 300)
        if whitelist:
            lib.TessBaseAPISetVariable(handle, b"tessedit_char_whitelist", whitelist.encode("utf-8"))
        _ENGINES[key] = handle
        return handle


def _linux_library() -> ctypes.CDLL | None:
    """Linux (контейнер сервісу): системна libtesseract.so.5 з пакета tesseract-ocr."""
    global _BROKEN
    name = os.environ.get("LABELS_LIBTESSERACT", "").strip() or ctypes.util.find_library("tesseract") or "libtesseract.so.5"
    cached = _LIBS.get(name)
    if cached is not None:
        return cached
    try:
        lib = ctypes.CDLL(name)
        _bind(lib)
    except (OSError, AttributeError) as exc:
        log.warning("Бібліотека Tesseract не відкрилась: %s", exc)
        _BROKEN = True
        return None
    _LIBS[name] = lib
    return lib


def _library() -> ctypes.CDLL | None:
    global _BROKEN
    if _BROKEN and not _LIBS:
        return None
    if os.name != "nt":
        return _linux_library()
    from label_audit.ocr_engine import find_tesseract

    try:
        folder = os.path.dirname(find_tesseract())
    except Exception:
        _BROKEN = True
        return None
    cached = _LIBS.get(folder)
    if cached is not None:
        return cached
    dll = os.path.join(folder, "libtesseract-5.dll")
    if not os.path.isfile(dll):
        _BROKEN = True
        return None
    try:
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(folder)
        lib = ctypes.WinDLL(dll)  # type: ignore[attr-defined,unused-ignore]
        _bind(lib)
    except OSError as exc:
        log.warning("Бібліотека Tesseract не відкрилась: %s", exc)
        _BROKEN = True
        return None
    _LIBS[folder] = lib
    return lib


def _bind(lib: ctypes.CDLL) -> None:
    lib.TessBaseAPICreate.restype = c_void_p
    lib.TessBaseAPIDelete.argtypes = [c_void_p]
    lib.TessBaseAPIInit3.argtypes = [c_void_p, c_char_p, c_char_p]
    lib.TessBaseAPIInit3.restype = c_int
    lib.TessBaseAPISetVariable.argtypes = [c_void_p, c_char_p, c_char_p]
    lib.TessBaseAPISetVariable.restype = c_int
    if hasattr(lib, "TessBaseAPISetSourceResolution"):
        lib.TessBaseAPISetSourceResolution.argtypes = [c_void_p, c_int]
    lib.TessBaseAPISetPageSegMode.argtypes = [c_void_p, c_int]
    lib.TessBaseAPISetImage.argtypes = [c_void_p, POINTER(c_ubyte), c_int, c_int, c_int, c_int]
    lib.TessBaseAPIRecognize.argtypes = [c_void_p, c_void_p]
    lib.TessBaseAPIRecognize.restype = c_int
    lib.TessBaseAPIGetUTF8Text.argtypes = [c_void_p]
    lib.TessBaseAPIGetUTF8Text.restype = c_void_p
    lib.TessBaseAPIGetIterator.argtypes = [c_void_p]
    lib.TessBaseAPIGetIterator.restype = c_void_p
    lib.TessBaseAPIClear.argtypes = [c_void_p]
    lib.TessResultIteratorGetPageIterator.argtypes = [c_void_p]
    lib.TessResultIteratorGetPageIterator.restype = c_void_p
    lib.TessResultIteratorGetUTF8Text.argtypes = [c_void_p, c_int]
    lib.TessResultIteratorGetUTF8Text.restype = c_void_p
    lib.TessResultIteratorConfidence.argtypes = [c_void_p, c_int]
    lib.TessResultIteratorConfidence.restype = c_float
    lib.TessResultIteratorNext.argtypes = [c_void_p, c_int]
    lib.TessResultIteratorNext.restype = c_int
    lib.TessResultIteratorDelete.argtypes = [c_void_p]
    lib.TessPageIteratorBoundingBox.argtypes = [
        c_void_p,
        c_int,
        POINTER(c_int),
        POINTER(c_int),
        POINTER(c_int),
        POINTER(c_int),
    ]
    lib.TessPageIteratorBoundingBox.restype = c_int
    lib.TessDeleteText.argtypes = [c_void_p]

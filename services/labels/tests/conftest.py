"""Спільні фікстури тестів сервісу етикеток.

База — SQLite у тимчасовій папці, задачі виконуються одразу в запиті (LABELS_INLINE_JOBS=1).
API Django (/me/, етикетка рецептури) підмінено: тест сам задає роль і права користувача.
Тестові макети й еталони створюються в коді (PIL, python-docx, reportlab) — реальних етикеток немає.
"""

from __future__ import annotations

import io
import os
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="labels-tests-"))
os.environ.update(
    {
        "LABELS_DATABASE_URL": f"sqlite:///{_TMP / 'test.sqlite3'}",
        "LABELS_JWT_SECRET": "test-secret-key-that-is-long-enough-0123456789",
        "LABELS_INLINE_JOBS": "1",
        "LABELS_DATA_DIR": str(_TMP / "data"),
        "LABELS_DJANGO_API": "http://django.test/api",
        "LABEL_AUDIT_HOME": str(_TMP / "engine"),
    }
)
_SYSTEM_TESSDATA = "/usr/share/tesseract-ocr/5/tessdata"
if not os.environ.get("LABELS_TESSDATA_DIR") and os.path.isfile(os.path.join(_SYSTEM_TESSDATA, "ukr.traineddata")):
    os.environ["LABELS_TESSDATA_DIR"] = _SYSTEM_TESSDATA

import httpx  # noqa: E402
import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from labels_service import auth  # noqa: E402
from labels_service.db import Base, get_engine  # noqa: E402
from labels_service.main import create_app  # noqa: E402

SECRET = os.environ["LABELS_JWT_SECRET"]
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

ROLE_PERMS = {
    "ADMIN": ["view", "label.audit"],
    "HEAD_TECHNOLOGIST": ["view", "label.audit"],
    "TECHNOLOGIST": ["view", "label.audit"],
    "VIEWER": ["view"],
}


def engine_ready() -> bool:
    """Є Tesseract і українська модель: тести з розпізнаванням можна запускати."""
    from labels_service.checks import readiness

    return shutil.which("tesseract") is not None and not readiness()


needs_ocr = pytest.mark.skipif(not engine_ready(), reason="немає Tesseract з українською моделлю")


def make_token(user_id: int = 1, *, token_type: str = "access", ttl: int = 600, secret: str = SECRET) -> str:
    return jwt.encode(
        {"token_type": token_type, "user_id": str(user_id), "exp": int(time.time()) + ttl}, secret, algorithm="HS256"
    )


class FakeDjango:
    """Підміна API Django: профілі користувачів і етикетки рецептур."""

    def __init__(self) -> None:
        self.users: dict[int, dict[str, Any]] = {}
        self.labels: dict[int, dict[str, Any]] = {}
        self.down = False
        self.calls = 0

    def add_user(self, user_id: int, role: str, name: str = "") -> None:
        self.users[user_id] = {
            "id": user_id,
            "username": f"user{user_id}",
            "full_name": name or f"Користувач {user_id}",
            "role": role,
            "permissions": ROLE_PERMS[role],
        }

    def get(self, url: str, headers: dict[str, str] | None = None, timeout: float = 0) -> httpx.Response:
        self.calls += 1
        request = httpx.Request("GET", url)
        if self.down:
            raise httpx.ConnectError("down", request=request)
        token = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
        user_id = int(jwt.decode(token, SECRET, algorithms=["HS256"])["user_id"])
        if url.endswith("/me/"):
            if user_id not in self.users:
                return httpx.Response(401, json={"detail": "no"}, request=request)
            return httpx.Response(200, json=self.users[user_id], request=request)
        if "/recipes/" in url and url.endswith("/label/"):
            recipe_id = int(url.rstrip("/").split("/")[-2])
            if recipe_id not in self.labels:
                return httpx.Response(404, json={"detail": "Не знайдено."}, request=request)
            return httpx.Response(200, json=self.labels[recipe_id], request=request)
        return httpx.Response(404, request=request)


@pytest.fixture
def django(monkeypatch: pytest.MonkeyPatch) -> FakeDjango:
    fake = FakeDjango()
    fake.add_user(1, "TECHNOLOGIST", "Олена Технолог")
    fake.add_user(2, "VIEWER", "Петро Перегляд")
    fake.add_user(3, "HEAD_TECHNOLOGIST", "Ірина Головна")
    fake.add_user(4, "TECHNOLOGIST", "Інший Технолог")
    monkeypatch.setattr("labels_service.auth.httpx.get", fake.get)
    monkeypatch.setattr("labels_service.recipe_reference.httpx.get", fake.get)
    auth.clear_cache()
    return fake


@pytest.fixture(autouse=True)
def _database() -> Iterator[None]:
    engine = get_engine()
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def client(django: FakeDjango) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def as_user() -> Callable[[int], dict[str, str]]:
    def headers(user_id: int = 1) -> dict[str, str]:
        return {"Authorization": f"Bearer {make_token(user_id)}"}

    return headers


# ------------------------------------------------------------------------------- тестові файли


def label_png(
    lines: list[list[tuple[str, bool]]],
    size: int = 40,
    width: int = 1100,
    background: str = "white",
    ink: str = "black",
) -> bytes:
    """Макет етикетки: абзаци зі слів (текст, жирний?) чорним на білому, з переносом за шириною поля."""
    from PIL import Image, ImageDraw, ImageFont

    regular = ImageFont.truetype(FONT, size)
    bold = ImageFont.truetype(FONT_BOLD, size)
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    rows: list[list[tuple[str, bool]]] = []
    for paragraph in lines:
        row: list[tuple[str, bool]] = []
        used = 0
        for word, is_bold in paragraph:
            step = int(measure.textlength(word + " ", font=bold if is_bold else regular))
            if row and used + step > width - 120:
                rows.append(row)
                row, used = [], 0
            row.append((word, is_bold))
            used += step
        rows.append(row)
    line_height = int(size * 1.6)
    image = Image.new("RGB", (width, 120 + len(rows) * line_height), background)
    draw = ImageDraw.Draw(image)
    y = 60
    for row in rows:
        x = 60
        for word, is_bold in row:
            font = bold if is_bold else regular
            draw.text((x, y), word, fill=ink, font=font)
            x += int(draw.textlength(word + " ", font=font))
        y += line_height
    out = io.BytesIO()
    image.save(out, format="PNG", dpi=(300, 300))
    return out.getvalue()


def reference_docx(lines: list[list[tuple[str, bool]]]) -> bytes:
    """Еталон у Word: ті самі рядки, жирні слова — жирним."""
    import docx

    document = docx.Document()
    for line in lines:
        paragraph = document.add_paragraph()
        for index, (word, is_bold) in enumerate(line):
            run = paragraph.add_run(("" if index == 0 else " ") + word)
            run.bold = is_bold
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def layout_pdf(lines: list[str], *, shift_word: tuple[str, str] | None = None) -> bytes:
    """Векторний макет PDF (текст шрифтом), як від дизайнера; shift_word міняє одне слово."""
    from reportlab.lib.pagesizes import A6
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    if "TestSans" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("TestSans", FONT))
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=A6)
    pdf.setFont("TestSans", 11)
    y = A6[1] - 40
    for line in lines:
        if shift_word:
            line = line.replace(*shift_word)
        pdf.drawString(24, y, line)
        y -= 18
    pdf.rect(12, 12, A6[0] - 24, A6[1] - 24)
    pdf.showPage()
    pdf.save()
    return out.getvalue()


LABEL_LINES: list[list[tuple[str, bool]]] = [
    [("Торт", False), ("«Тестовий»", False)],
    [
        ("Склад:", False),
        ("борошно", False),
        ("пшеничне,", True),
        ("цукор,", False),
        ("молоко", True),
        ("сухе,", False),
        ("яйця", True),
        ("курячі.", False),
    ],
    [
        ("Енергетична", False),
        ("цінність", False),
        ("у", False),
        ("100", False),
        ("г:", False),
        ("1450", False),
        ("кДж.", False),
    ],
    [("Маса", False), ("нетто:", False), ("500", False), ("г.", False)],
]


def with_word(lines: list[list[tuple[str, bool]]], old: str, new: str) -> list[list[tuple[str, bool]]]:
    """Копія рядків, де одне слово замінено (закладена помилка друку)."""
    return [[(new if word == old else word, bold) for word, bold in line] for line in lines]

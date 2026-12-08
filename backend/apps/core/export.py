"""Вивантаження будь-якого списку чи звіту API у PDF і Excel (xlsx) одним механізмом.

Як це працює: список API, що оголосив `Spec`, приймає `?format=pdf` або `?format=xlsx` (стандартна підміна формату
DRF). Тоді ті самі дані, що бачить користувач (той самий серіалізатор, фільтри й права ролі), віддаються файлом:
без поділу на сторінки, але не більше `MAX_ROWS` рядків. Документи, що не є списком (техкарта тощо), будують
`Report` самі й віддають його через `file_response`.

Числа в Excel — числовими клітинками (суми й фільтри працюють), відсутнє значення — порожня клітинка, а не нуль.
Заголовки — мовою інтерфейсу користувача (Accept-Language), як і решта відповіді API.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import TYPE_CHECKING, Any, ClassVar, Literal
from urllib.parse import quote
from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.utils import timezone
from django.utils.functional import Promise
from django.utils.translation import gettext as _
from rest_framework.renderers import BaseRenderer, BrowsableAPIRenderer, JSONRenderer

if TYPE_CHECKING:
    from rest_framework.request import Request

MAX_ROWS = 5000
PDF = "application/pdf"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMATS = ("pdf", "xlsx")

Kind = Literal["text", "int", "num", "money", "pct", "date", "datetime", "bool"]
Text = str | Promise
Row = Mapping[str, Any]
Meta = list[tuple[Text, Text]]


@dataclass(frozen=True)
class Col:
    """Колонка: звідки брати значення (ключ, `a.b` для вкладеного, або функція рядка), заголовок, тип і ширина."""

    key: str | Callable[[Row], Any]
    title: Text
    kind: Kind = "text"
    width: int = 14
    #: код → підпис (вид, статус…): у файлі людська назва замість коду
    choices: Mapping[str, Text] | None = None

    def value(self, row: Row) -> Any:
        if callable(self.key):
            return self.key(row)
        v: Any = row
        for part in self.key.split("."):
            v = v.get(part) if isinstance(v, Mapping) else None
        if self.choices is not None and v is not None:
            return self.choices.get(str(v), v)
        return v


@dataclass(frozen=True)
class Part:
    """Таблиця звіту. `path` — де в даних відповіді лежать рядки (None — сам список або `results`)."""

    cols: tuple[Col, ...]
    title: Text | None = None
    path: str | None = None
    #: рядок, який треба помітити (неповна собівартість тощо): жовта заливка
    warn: Callable[[Row], bool] | None = None
    #: рядки з даних відповіді, якщо їх треба скласти (а не взяти за `path`)
    extract: Callable[[Any], Sequence[Row]] | None = None


@dataclass(frozen=True)
class Spec:
    """Опис вивантаження списку: назва файлу, заголовок, таблиці й підписи фільтрів (параметр → підпис)."""

    title: Text
    filename: str
    parts: tuple[Part, ...]
    #: параметр запиту → підпис або (підпис, код → назва): «Вид: Виріб», а не «kind: PRODUCT»
    filters: Mapping[str, Text | tuple[Text, Mapping[str, Text]]] = field(default_factory=dict)
    landscape: bool | None = None
    #: додаткові рядки під заголовком з запиту й даних (назва сировини замість її id тощо)
    meta: Callable[[Request, Any], Meta] | None = None


@dataclass
class Section:
    """Готова таблиця звіту: колонки й рядки (рядок — словник для `Col.value`)."""

    cols: Sequence[Col]
    rows: Sequence[Row]
    title: Text | None = None
    warn: Callable[[Row], bool] | None = None


@dataclass
class Report:
    """Звіт або документ до вивантаження: заголовок, рядки «підпис: значення» під ним і таблиці."""

    title: Text
    filename: str
    sections: list[Section]
    meta: Meta = field(default_factory=list)
    notes: list[Text] = field(default_factory=list)
    landscape: bool | None = None
    #: офіційний документ — державною мовою незалежно від мови інтерфейсу
    language: str | None = None


# ---- values ---------------------------------------------------------------------------------------------------------


def _decimal(v: Any) -> Decimal | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def _date(v: Any) -> date | datetime | None:
    if isinstance(v, date):
        return v
    if not isinstance(v, str) or not v:
        return None
    try:
        return datetime.fromisoformat(v) if "T" in v else date.fromisoformat(v)
    except ValueError:
        return None


def cell(v: Any, kind: Kind) -> Any:
    """Значення для клітинки Excel: числа — числами, дати — датами, невідоме — порожньо."""
    if v is None:
        return ""
    if kind in ("int", "num", "money", "pct"):
        d = _decimal(v)
        if d is None:
            return str(v)
        return int(d) if kind == "int" and d == d.to_integral_value() else float(d)
    if kind in ("date", "datetime"):
        d2 = _date(v)
        if isinstance(d2, datetime) and timezone.is_aware(d2):
            d2 = timezone.localtime(d2).replace(tzinfo=None)
        return d2 if d2 is not None else str(v)
    if kind == "bool":
        return _("Так") if v else _("Ні")
    if isinstance(v, list | tuple):
        return ", ".join(str(x) for x in v)
    return str(v)


def text(v: Any, kind: Kind) -> str:
    """Значення для PDF: числа з комою й пробілами між тисячами, дати ДД.ММ.РРРР."""
    c = cell(v, kind)
    if isinstance(c, datetime):
        return c.strftime("%d.%m.%Y %H:%M")
    if isinstance(c, date):
        return c.strftime("%d.%m.%Y")
    if isinstance(c, int | float) and not isinstance(c, bool):
        d = _decimal(v)
        assert d is not None
        places = 2 if kind == "money" else 1 if kind == "pct" else None
        s = f"{d:,.{places}f}" if places is not None else f"{d:,}"
        return s.replace(",", " ").replace(".", ",")
    return str(c)


# ---- writers --------------------------------------------------------------------------------------------------------

_NUMBER_FORMAT = {"money": "#,##0.00", "pct": "0.0", "date": "DD.MM.YYYY", "datetime": "DD.MM.YYYY HH:MM"}


def _sheet_title(title: str) -> str:
    return re.sub(r"[\[\]:*?/\\]", " ", title)[:31] or "Report"


def to_xlsx(report: Report) -> bytes:
    """Книга xlsx: один лист, зверху заголовок і підписи, далі таблиці одна під одною (фільтр і закріплена шапка —
    коли таблиця одна)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = _sheet_title(str(report.title))
    ws.append([str(report.title)])
    ws.cell(row=1, column=1).font = Font(bold=True, size=14)
    for label, value in report.meta:
        ws.append([str(label), str(value)])
        ws.cell(row=ws.max_row, column=1).font = Font(color="555555")
    head_fill = PatternFill("solid", fgColor="F1E7DC")
    warn_fill = PatternFill("solid", fgColor="FFF2B3")
    widths: dict[int, int] = {}
    single = len(report.sections) == 1
    for sec in report.sections:
        ws.append([])
        if sec.title:
            ws.append([str(sec.title)])
            ws.cell(row=ws.max_row, column=1).font = Font(bold=True, size=12)
        ws.append([str(c.title) for c in sec.cols])
        head_row = ws.max_row
        for i, c in enumerate(sec.cols, 1):
            hc = ws.cell(row=head_row, column=i)
            hc.font = Font(bold=True)
            hc.fill = head_fill
            hc.alignment = Alignment(wrap_text=True, vertical="top")
            widths[i] = max(widths.get(i, 0), c.width)
        for row in sec.rows[:MAX_ROWS]:
            ws.append([cell(c.value(row), c.kind) for c in sec.cols])
            r = ws.max_row
            for i, c in enumerate(sec.cols, 1):
                if fmt := _NUMBER_FORMAT.get(c.kind):
                    ws.cell(row=r, column=i).number_format = fmt
            if sec.warn and sec.warn(row):
                for i in range(1, len(sec.cols) + 1):
                    ws.cell(row=r, column=i).fill = warn_fill
        if single and sec.cols:
            ws.freeze_panes = f"A{head_row + 1}"
            last = get_column_letter(len(sec.cols))
            ws.auto_filter.ref = f"A{head_row}:{last}{max(ws.max_row, head_row)}"
    for note in report.notes:
        ws.append([])
        ws.append([str(note)])
    for i, w in widths.items():
        ws.column_dimensions[get_column_letter(i)].width = w
    if report.meta:  # labels of the header lines are longer than the first column usually is
        ws.column_dimensions["A"].width = max(widths.get(1, 0), 24)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(report: Report) -> bytes:
    """PDF A4: заголовок, підписи, таблиці з шапкою на кожній сторінці; широкі таблиці — альбомною сторінкою."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .fonts import register_fonts

    register_fonts()
    base = ParagraphStyle("base", fontName="DejaVu", fontSize=8, leading=10)
    num = ParagraphStyle("num", parent=base, alignment=TA_RIGHT)
    head = ParagraphStyle("head", parent=base, fontName="DejaVu-Bold")
    title = ParagraphStyle("title", parent=base, fontName="DejaVu-Bold", fontSize=14, leading=18, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=base, fontName="DejaVu-Bold", fontSize=10, leading=14, spaceBefore=8)
    small = ParagraphStyle("small", parent=base, textColor=colors.HexColor("#555555"))

    wide = report.landscape
    if wide is None:
        wide = any(sum(c.width for c in s.cols) > 110 for s in report.sections)
    page = landscape(A4) if wide else A4
    usable = page[0] - 24 * mm

    story: list[Any] = [Paragraph(escape(str(report.title)), title)]
    for label, value in report.meta:
        story.append(Paragraph(f"{escape(str(label))}: {escape(str(value))}", small))
    for sec in report.sections:
        if sec.title:
            story.append(Paragraph(escape(str(sec.title)), h2))
        else:
            story.append(Spacer(1, 4))
        if not sec.cols:
            continue
        widths = _pdf_widths(sec.cols, usable)
        rows: list[list[Any]] = [[Paragraph(escape(str(c.title)), head) for c in sec.cols]]
        warn_rows = []
        for row in sec.rows[:MAX_ROWS]:
            rows.append(
                [Paragraph(escape(text(c.value(row), c.kind)), num if c.kind in _NUMERIC else base) for c in sec.cols]
            )
            if sec.warn and sec.warn(row):
                warn_rows.append(len(rows) - 1)
        if len(rows) == 1:
            rows.append([Paragraph(escape(_("Немає даних")), small)] + [""] * (len(sec.cols) - 1))
        t = Table(rows, colWidths=widths, repeatRows=1)
        style: list[tuple[Any, ...]] = [
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BBBBBB")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1E7DC")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]
        style += [("BACKGROUND", (0, i), (-1, i), colors.HexColor("#FFF2B3")) for i in warn_rows]
        t.setStyle(TableStyle(style))
        story.append(t)
    for note in report.notes:
        story.append(Spacer(1, 4))
        story.append(Paragraph(escape(str(note)), small))
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=page,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=str(report.title),
    )

    def footer(canvas: Any, d: Any) -> None:
        canvas.setFont("DejaVu", 7)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawRightString(page[0] - 12 * mm, 7 * mm, f"{report.title} · {d.page}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


_NUMERIC = ("int", "num", "money", "pct")


def _pdf_widths(cols: Sequence[Col], usable: float) -> list[float]:
    """Ширини колонок PDF: пропорційно `Col.width`, але не вужче за найдовше слово заголовка (слова не рвуться)."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    total = sum(c.width for c in cols)
    least = [max(stringWidth(w, "DejaVu-Bold", 8) for w in (str(c.title).split() or [""])) + 14 for c in cols]
    widths = [max(usable * c.width / total, m) for c, m in zip(cols, least, strict=True)]
    extra = sum(widths) - usable
    if extra > 0:  # take the excess from the columns that have room above their minimum
        room = [w - m for w, m in zip(widths, least, strict=True)]
        spare = sum(room)
        if spare > 0:
            widths = [w - extra * r / spare for w, r in zip(widths, room, strict=True)]
    return widths


def render(report: Report, fmt: str) -> bytes:
    """Звіт у байти потрібного формату (`pdf` або `xlsx`)."""
    if report.language:
        from django.utils import translation

        with translation.override(report.language):
            return to_pdf(report) if fmt == "pdf" else to_xlsx(report)
    return to_pdf(report) if fmt == "pdf" else to_xlsx(report)


def disposition(filename: str) -> str:
    """Content-Disposition з ASCII-іменем і UTF-8 копією (кирилиця в назві не ламає завантаження)."""
    ascii_name = filename.encode("ascii", "ignore").decode() or "report"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


def stamped(base: str, fmt: str) -> str:
    """Ім'я файлу з датою: `kalkuliatsii-20261208.xlsx`."""
    return f"{base}-{timezone.localdate():%Y%m%d}.{fmt}"


def file_response(report: Report, fmt: str) -> HttpResponse:
    """HTTP-відповідь із файлом звіту."""
    resp = HttpResponse(render(report, fmt), content_type=PDF if fmt == "pdf" else XLSX)
    resp["Content-Disposition"] = disposition(stamped(report.filename, fmt))
    return resp


def fmt_param(request: Request, default: str = "pdf") -> str:
    """Формат файлу з `?file=pdf|xlsx` для документів, що мають власну адресу; інше — помилка 400."""
    from rest_framework.exceptions import ValidationError

    value = request.query_params.get("file", default)
    if value not in FORMATS:
        raise ValidationError({"file": _("Очікується pdf або xlsx.")})
    return value


# ---- DRF: `?format=pdf|xlsx` on any list ----------------------------------------------------------------------------


def is_file(request: Request | None) -> bool:
    """Чи просять файл (а не JSON): тоді список віддається без поділу на сторінки."""
    renderer = getattr(request, "accepted_renderer", None)
    return isinstance(renderer, FileRenderer)


def rows_of(data: Any, path: str | None) -> list[Row]:
    """Рядки таблиці з даних відповіді: за шляхом `a.b` («.» — сам об'єкт), або сам список, або `results`."""
    if path == ".":
        return [data] if isinstance(data, Mapping) else []
    if path:
        for p in path.split("."):
            data = data.get(p) if isinstance(data, Mapping) else None
    if isinstance(data, Mapping) and "results" in data:
        data = data["results"]
    return [r for r in data if isinstance(r, Mapping)] if isinstance(data, Iterable) else []


def report_from(spec: Spec, data: Any, request: Request | None) -> Report:
    """Звіт зі специфікації й даних відповіді: фільтри запиту — рядками під заголовком."""
    meta: Meta = [(_("Сформовано"), timezone.localtime().strftime("%d.%m.%Y %H:%M"))]
    if request is not None:
        if spec.meta is not None:
            meta += spec.meta(request, data)
        for param, f in spec.filters.items():
            label, choices = f if isinstance(f, tuple) else (f, {})
            if value := request.query_params.get(param, "").strip():
                meta.append((label, choices.get(value, value)))
    sections = [
        Section(p.cols, p.extract(data) if p.extract else rows_of(data, p.path), p.title, p.warn) for p in spec.parts
    ]
    return Report(spec.title, spec.filename, sections, meta, landscape=spec.landscape)


class FileRenderer(BaseRenderer):
    """Рендерер файлу за специфікацією: помилки (4xx/5xx) лишаються JSON, щоб клієнт показав їх текст."""

    spec: ClassVar[Spec]
    charset = None

    def render(
        self, data: Any, accepted_media_type: str | None = None, renderer_context: Mapping[str, Any] | None = None
    ) -> bytes:
        ctx = renderer_context or {}
        response = ctx.get("response")
        if response is not None and response.status_code >= 400:
            response["Content-Type"] = "application/json"
            return json.dumps(data, ensure_ascii=False, default=str).encode()
        report = report_from(self.spec, data, ctx.get("request"))
        if response is not None:
            response["Content-Disposition"] = disposition(stamped(self.spec.filename, self.format))
        return render(report, self.format)


class PdfRenderer(FileRenderer):
    media_type = PDF
    format = "pdf"


class XlsxRenderer(FileRenderer):
    media_type = XLSX
    format = "xlsx"


def renderers(spec: Spec) -> list[type[BaseRenderer]]:
    """Рендерери для view: JSON як завжди плюс PDF і Excel за цією специфікацією."""
    pdf = type("PdfRenderer", (PdfRenderer,), {"spec": spec})
    xlsx = type("XlsxRenderer", (XlsxRenderer,), {"spec": spec})
    return [JSONRenderer, BrowsableAPIRenderer, pdf, xlsx]


class ExportMixin:
    """Для ViewSet: `export_specs = {"list": Spec(...)}` — ці дії приймають `?format=pdf|xlsx`."""

    export_specs: ClassVar[Mapping[str, Spec]] = {}

    def get_renderers(self) -> list[BaseRenderer]:
        spec = self.export_specs.get(getattr(self, "action", None) or "")
        if spec is None:
            return super().get_renderers()  # type: ignore[misc, no-any-return]
        return [r() for r in renderers(spec)]

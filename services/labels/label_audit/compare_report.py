"""PDF-протокол звірки «макет у макет»: одна пара або зведення по папці.

Кожен висновок — окремим рядком: текст, зображення, відтінок фону, колір
елементів, лінії висічки, штрихкод, розмір сторінки. Нижче — обидва макети з
рамками, збільшені місця розбіжностей і фото «було / стало».
"""

from __future__ import annotations

import io
import logging
import os
import re
from datetime import datetime

import cv2
import numpy as np

from label_audit.layout_compare import LayoutComparison, summary_lines

log = logging.getLogger("label_audit.compare_report")

# BGR для OpenCV.
_BOX_COLORS = {
    "text": (40, 20, 220),
    "color": (0, 190, 240),
    "line": (0, 120, 255),
    "line_color": (0, 120, 255),
    "image": (200, 60, 160),
    "other": (220, 120, 0),
    "hidden": (150, 150, 150),
}
_STATE = {
    "ok": ("ОК", "#1d7a3a", "#e6f4ea"),
    "bad": ("ПОМИЛКА", "#9f1239", "#fde8e8"),
    "warn": ("УВАГА", "#9a3412", "#fff4e5"),
    "info": ("ІНФО", "#3d4b5c", "#eef2f6"),
}
_FONT_CANDIDATES = (
    (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
    (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ("/Library/Fonts/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"),
)


def _register_fonts() -> tuple[str, str]:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "LA-Regular" in pdfmetrics.getRegisteredFontNames():
        return "LA-Regular", "LA-Bold"
    for regular, bold in _FONT_CANDIDATES:
        if os.path.isfile(regular):
            pdfmetrics.registerFont(TTFont("LA-Regular", regular))
            pdfmetrics.registerFont(TTFont("LA-Bold", bold if os.path.isfile(bold) else regular))
            return "LA-Regular", "LA-Bold"
    raise RuntimeError("Не знайдено шрифт з кирилицею (Arial чи DejaVu) для PDF-протоколу.")


def _styles():
    from reportlab.lib.styles import ParagraphStyle

    regular, bold = _register_fonts()
    return {
        "title": ParagraphStyle("t", fontName=bold, fontSize=15, leading=19, spaceAfter=6),
        "h2": ParagraphStyle("h2", fontName=bold, fontSize=11.5, leading=15, spaceBefore=8, spaceAfter=4),
        "body": ParagraphStyle("b", fontName=regular, fontSize=8.8, leading=11.5),
        "small": ParagraphStyle("s", fontName=regular, fontSize=7.6, leading=9.6),
        "cell": ParagraphStyle("c", fontName=regular, fontSize=8.4, leading=10.5),
        "cellb": ParagraphStyle("cb", fontName=bold, fontSize=8.6, leading=10.8),
        "banner": ParagraphStyle("ban", fontName=bold, fontSize=13, leading=17, textColor="#ffffff"),
    }


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _image_flowable(image_bgr: np.ndarray, max_w: float, max_h: float, quality: int = 85):
    from reportlab.platypus import Image

    rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    height, width = rgb.shape[:2]
    scale = min(max_w / width, max_h / height)
    # Растр у PDF — не більше ~2,5 пікселя на пункт, щоб файл не роздувався.
    pixel_limit = 2.5
    if scale * pixel_limit < 1.0:
        factor = scale * pixel_limit
        rgb = cv2.resize(rgb, (max(1, int(width * factor)), max(1, int(height * factor))), interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("Не вдалося стиснути зображення для протоколу.")
    return Image(io.BytesIO(data.tobytes()), width=width * scale, height=height * scale)


def _marked(image: np.ndarray, result: LayoutComparison, numbered: bool) -> np.ndarray:
    out = image.copy()
    thickness = max(2, int(result.dpi / 100))
    pad = max(4, int(result.dpi / 25.4))
    groups = (
        (result.image_regions, "image"),
        (result.line_regions, "line"),
        (result.color_regions, "color"),
        (result.other_regions, "other"),
        (result.text_regions, "text"),
    )
    for regions, kind in groups:
        page_area = image.shape[0] * image.shape[1]
        for index, region in enumerate(regions, start=1):
            x, y, w, h = region.box
            color = _BOX_COLORS.get(region.kind or kind, (0, 0, 255))
            if kind == "line" and w * h > page_area * 0.4:
                # Висічка через усю сторінку: рамка навколо аркуша нічого не показує.
                continue
            cv2.rectangle(out, (x - pad, y - pad), (x + w + pad, y + h + pad), color, thickness if kind != "text" else thickness + 1)
            if numbered and kind == "text":
                cv2.putText(out, str(index), (x - pad, max(12, y - pad - 4)), cv2.FONT_HERSHEY_SIMPLEX,
                            max(0.6, result.dpi / 400), color, thickness, cv2.LINE_AA)
    return out


def _crop(image: np.ndarray, box, dpi: float, margin_mm: float = 3.0) -> np.ndarray:
    x, y, w, h = box
    pad = int(margin_mm / 25.4 * dpi)
    height, width = image.shape[:2]
    return image[max(0, y - pad): min(height, y + h + pad), max(0, x - pad): min(width, x + w + pad)]


def _diff_view(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    diff = cv2.absdiff(a, b).max(axis=2)
    view = np.full(a.shape, 255, np.uint8)
    view[diff > 40] = (40, 20, 220)
    view[(diff > 10) & (diff <= 40)] = (190, 200, 255)
    return view


def _summary_table(result: LayoutComparison, styles, width: float):
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    rows = []
    style_cmds = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d2dc")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for index, (state, title, detail) in enumerate(summary_lines(result)):
        label, fg, bg = _STATE[state]
        rows.append([
            Paragraph(f'<font color="{fg}"><b>{label}</b></font>', styles["cellb"]),
            Paragraph(_esc(title), styles["cellb"]),
            Paragraph(_esc(detail), styles["cell"]),
        ])
        style_cmds.append(("BACKGROUND", (0, index), (-1, index), colors.HexColor(bg)))
    table = Table(rows, colWidths=[width * 0.12, width * 0.38, width * 0.50])
    table.setStyle(TableStyle(style_cmds))
    return table


def _banner(result: LayoutComparison, styles, width: float):
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    if not result.text_ok or not result.barcodes_ok:
        color, text = "#b91c1c", "ТЕКСТ: Є РОЗБІЖНОСТІ — макет не можна друкувати без перевірки"
    elif result.verdict == "ЗБІГАЄТЬСЯ ПОВНІСТЮ":
        color, text = "#15803d", "ТЕКСТ ЗБІГАЄТЬСЯ НА 100%. Інших змін немає"
    else:
        color, text = "#15803d", "ТЕКСТ ЗБІГАЄТЬСЯ НА 100%"
    table = Table([[Paragraph(text, styles["banner"])]], colWidths=[width])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(color)),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
    ]))
    extra = []
    if result.text_ok and result.images_changed:
        warn = Table([[Paragraph("ЗОБРАЖЕННЯ НА ОРИГІНАЛІ Й МАКЕТІ РІЗНІ — потрібне погодження", styles["banner"])]], colWidths=[width])
        warn.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#c2410c")),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ]))
        extra.append(warn)
    return [table] + extra


def _pair_story(result: LayoutComparison, styles, frame_w: float, frame_h: float, title: str) -> list:
    from reportlab.lib import colors
    from reportlab.platypus import KeepTogether, PageBreak, Paragraph, Spacer, Table, TableStyle

    story: list = [Paragraph(_esc(title), styles["title"])]
    meta = [
        ["Оригінал", os.path.basename(result.original), result.original_digest],
        ["Новий макет", os.path.basename(result.layout), result.layout_digest],
        ["Перевірено", f"{result.checked_at}  {result.checked_by}".strip(), f"{int(result.dpi)} dpi"],
    ]
    meta_rows = [[Paragraph(_esc(a), styles["cellb"]), Paragraph(_esc(b), styles["cell"]), Paragraph(_esc(c), styles["small"])] for a, b, c in meta]
    meta_table = Table(meta_rows, colWidths=[frame_w * 0.16, frame_w * 0.64, frame_w * 0.20])
    meta_table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d2dc")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story += [meta_table, Spacer(1, 6)]
    story += _banner(result, styles, frame_w)
    story += [Spacer(1, 6), _summary_table(result, styles, frame_w)]
    if result.notes:
        story.append(Spacer(1, 4))
        for note in result.notes:
            story.append(Paragraph("• " + _esc(note), styles["small"]))
    legend = (
        '<font color="#dc1428"><b>■</b></font> текст/символи  '
        '<font color="#c85aa0"><b>■</b></font> зображення  '
        '<font color="#f0be00"><b>■</b></font> колір  '
        '<font color="#ff7800"><b>■</b></font> лінії  '
        '<font color="#0078dc"><b>■</b></font> інше'
    )
    if result.full_before is not None and result.full_after is not None:
        story.append(PageBreak())
        story.append(Paragraph("Макети з позначками: ліворуч оригінал, праворуч новий макет", styles["h2"]))
        story.append(Paragraph(legend, styles["small"]))
        half = (frame_w - 10) / 2
        left = _image_flowable(_marked(result.full_before, result, True), half, frame_h - 60)
        right = _image_flowable(_marked(result.full_after, result, True), half, frame_h - 60)
        pair = Table([[left, right]], colWidths=[half + 5, half + 5])
        pair.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        story.append(pair)
        if result.text_regions:
            story.append(PageBreak())
            story.append(Paragraph(f"Розбіжності тексту: {len(result.text_regions)}", styles["h2"]))
            story.append(Paragraph("Кожна пара: оригінал | новий макет | різниця (червоне — змінені пікселі).", styles["small"]))
            third = (frame_w - 12) / 3
            for index, region in enumerate(result.text_regions[:40], start=1):
                a = _crop(result.full_before, region.box, result.dpi)
                b = _crop(result.full_after, region.box, result.dpi)
                d = _diff_view(a, b)
                x_mm, y_mm, w_mm, h_mm = region.box_mm(result.dpi)
                caption = Paragraph(f"<b>{index}.</b> {x_mm:.0f}–{x_mm + w_mm:.0f} мм від лівого краю, "
                                    f"{y_mm:.0f}–{y_mm + h_mm:.0f} мм від верху", styles["small"])
                row = Table([[_image_flowable(img, third, 150) for img in (a, b, d)]], colWidths=[third + 4] * 3)
                row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (0, 0), (-1, -1), 0.3, colors.HexColor("#c9d2dc"))]))
                story.append(KeepTogether([caption, row, Spacer(1, 5)]))
            if len(result.text_regions) > 40:
                story.append(Paragraph(f"…і ще {len(result.text_regions) - 40}. Усі позначені на макеті.", styles["body"]))
        if result.images_changed and result.image_regions:
            story.append(PageBreak())
            story.append(Paragraph("Зображення: було / стало", styles["h2"]))
            story.append(Paragraph("Фото чи растрові елементи на оригіналі й макеті РІЗНІ. Потрібне погодження технолога.", styles["body"]))
            half = (frame_w - 10) / 2
            for region in result.image_regions[:6]:
                a = _crop(result.full_before, region.box, result.dpi, 1.0)
                b = _crop(result.full_after, region.box, result.dpi, 1.0)
                row = Table(
                    [[Paragraph("<b>Було (оригінал)</b>", styles["cell"]), Paragraph("<b>Стало (новий макет)</b>", styles["cell"])],
                     [_image_flowable(a, half, frame_h * 0.42), _image_flowable(b, half, frame_h * 0.42)]],
                    colWidths=[half + 5, half + 5],
                )
                row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
                story.append(KeepTogether([row, Spacer(1, 8)]))
    return story


def _summary_story(results: list[LayoutComparison], notes: list[str], styles, frame_w: float, checked_by: str) -> list:
    from reportlab.lib import colors
    from reportlab.platypus import PageBreak, Paragraph, Spacer, Table, TableStyle

    story: list = [
        Paragraph("Звірка «макет у макет» — зведення", styles["title"]),
        Paragraph(_esc(f"{datetime.now().strftime('%d.%m.%Y %H:%M')}   Перевірив: {checked_by}   Пар: {len(results)}"), styles["body"]),
        Spacer(1, 6),
    ]
    header = ["№", "Новий макет", "Текст", "Зображення", "Фон", "Лінії", "Штрихкод"]
    rows = [[Paragraph(f"<b>{h}</b>", styles["cell"]) for h in header]]
    cmds = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d2dc")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]

    def cell(text: str, state: str):
        label, fg, bg = _STATE[state]
        return Paragraph(f'<font color="{fg}"><b>{_esc(text)}</b></font>', styles["cell"]), bg

    for index, result in enumerate(results, start=1):
        cells = [Paragraph(str(index), styles["cell"]), Paragraph(_esc(os.path.basename(result.layout)), styles["cell"])]
        values = [
            ("100%" if result.text_ok else f"РОЗБІЖНОСТІ: {len(result.text_regions)}", "ok" if result.text_ok else "bad"),
            ("РІЗНІ" if result.images_changed else "однакові", "warn" if result.images_changed else "ok"),
            ("змінено" if result.tone else "без змін", "warn" if result.tone else "ok"),
            ("змінено" if result.line_regions else "без змін", "warn" if result.line_regions else "ok"),
            ("збігається" if result.barcodes_ok else "РОЗБІЖНІСТЬ", "ok" if result.barcodes_ok else "bad"),
        ]
        for column, (text, state) in enumerate(values, start=2):
            paragraph, bg = cell(text, state)
            cells.append(paragraph)
            cmds.append(("BACKGROUND", (column, index), (column, index), colors.HexColor(bg)))
        rows.append(cells)
    widths = [0.05, 0.33, 0.15, 0.14, 0.11, 0.11, 0.11]
    table = Table(rows, colWidths=[frame_w * w for w in widths], repeatRows=1)
    table.setStyle(TableStyle(cmds))
    story.append(table)
    if notes:
        story += [Spacer(1, 8), Paragraph("Файли без пари та примітки", styles["h2"])]
        story += [Paragraph("• " + _esc(note), styles["small"]) for note in notes]
    story.append(PageBreak())
    return story


def write_pdf(results: list[LayoutComparison], path: str, notes: list[str] | None = None, checked_by: str = "") -> str:
    """Пише PDF. Для кількох пар перша сторінка — зведена таблиця."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, SimpleDocTemplate

    styles = _styles()
    margin = 12 * mm
    doc = SimpleDocTemplate(
        path,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title="Звірка «макет у макет»",
        author=checked_by or "Labels",
    )
    frame_w = A4[0] - 2 * margin
    frame_h = A4[1] - 2 * margin
    story: list = []
    if len(results) > 1 or notes:
        story += _summary_story(results, notes or [], styles, frame_w, checked_by)
    for index, result in enumerate(results):
        if index:
            story.append(PageBreak())
        title = "Звірка «макет у макет»"
        if len(results) > 1:
            title += f" — пара {index + 1} з {len(results)}"
        story += _pair_story(result, styles, frame_w, frame_h, title)
    regular, _bold = _register_fonts()

    def footer(canvas, document) -> None:
        canvas.saveState()
        canvas.setFont(regular, 7)
        canvas.setFillGray(0.45)
        canvas.drawString(margin, 6 * mm, "Labels — звірка «макет у макет». Попіксельне порівняння, без розпізнавання тексту.")
        canvas.drawRightString(A4[0] - margin, 6 * mm, f"стор. {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    write_maps(results, path)
    return path


def map_paths(pdf_path: str, result: LayoutComparison, many: bool) -> tuple[str, str]:
    """Імена PNG поруч із PDF: карта з рамками на новому макеті і карта різниці."""
    stem = os.path.splitext(pdf_path)[0]
    if many:
        product = re.sub(r"[^\w\-]+", "_", os.path.splitext(os.path.basename(result.layout))[0]).strip("_")[:50]
        stem = f"{stem}_{product}"
    return stem + "_карта.png", stem + "_різниця.png"


def write_maps(results: list[LayoutComparison], pdf_path: str) -> list[str]:
    """PNG-карти поруч із PDF для кожної пари (ТЗ: карта різниць і рамки на новому макеті).

    «_карта.png» — новий макет із рамками: червоні — текст, сині — фото, інші — колір і лінії.
    «_різниця.png» — біле поле, де червоне — помітна зміна, рожеве — зміна відтінку.
    """
    written: list[str] = []
    for result in results:
        if result.full_before is None or result.full_after is None:
            continue
        marked_path, diff_path = map_paths(pdf_path, result, len(results) > 1)
        for target, image in (
            (marked_path, _marked(result.full_after, result, numbered=True)),
            (diff_path, _diff_view(result.full_before, result.full_after)),
        ):
            ok, data = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 6])
            if ok:
                data.tofile(target)  # tofile — кирилиця в шляху на Windows
                written.append(target)
    return written


def report_path(layout_path: str, many: bool = False, folder: str = "") -> str:
    """«Звірка/РРРР-ММ-ДД/ГГ-ХХ_Макет_у_макет_<виріб>.pdf» поруч із новим макетом (чи в папці пакета)."""
    when = datetime.now()
    base = folder or os.path.dirname(os.path.abspath(layout_path))
    day = os.path.join(base, "Звірка", when.strftime("%Y-%m-%d"))
    os.makedirs(day, exist_ok=True)
    if many:
        stem = f"{when.strftime('%H-%M')}_Макет_у_макет_зведення"
    else:
        product = re.sub(r"[^\w\-]+", "_", os.path.splitext(os.path.basename(layout_path))[0]).strip("_")[:60]
        stem = f"{when.strftime('%H-%M')}_Макет_у_макет_{product}"
    path = os.path.join(day, stem + ".pdf")
    counter = 2
    while os.path.exists(path):
        path = os.path.join(day, f"{stem}_{counter}.pdf")
        counter += 1
    return path

"""Перевірки рушія Labels (пакет label_audit) з файлів на диску → JSON-результат і файли для збереження.

Рушій працює з файлами й папками (так він жив у програмі для ПК), тому кожна задача отримує власну
тимчасову папку: туди кладуться вхідні файли з оригінальними назвами (назва еталона = назва виробу
в протоколі), а все, що рушій там створив, повертається як Output.files.

Модуль не знає про базу й HTTP: рішення перевіряльника приходять списком, результат — словником.
"""

from __future__ import annotations

import copy
import json
import logging
import mimetypes
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

log = logging.getLogger("labels_service")

Progress = Callable[[float, str], None]


@dataclass
class OutFile:
    """Файл, створений перевіркою."""

    role: str
    name: str
    data: bytes
    content_type: str = ""

    def __post_init__(self) -> None:
        if not self.content_type:
            self.content_type = mimetypes.guess_type(self.name)[0] or "application/octet-stream"


@dataclass
class Output:
    """Результат перевірки: JSON для API, короткий вердикт і файли."""

    result: dict[str, Any]
    verdict: str = ""
    files: list[OutFile] = field(default_factory=list)


@dataclass
class DecisionIn:
    """Рішення перевіряльника з бази (models.Decision) у вигляді, зручному рушію."""

    fingerprint: str
    action: str  # dismiss | absent
    reason: str = ""
    by: str = ""


# ---------------------------------------------------------------------------------------------- спільне


def diff_segments(expected: str, actual: str) -> tuple[list[tuple[str, bool]], list[tuple[str, bool]]]:
    """Два рядки шматками (текст, розбіжний?): фронтенд підсвічує саме ті символи, що розійшлися."""
    from label_audit.textnorm import _levenshtein_ops

    if actual in {"", "—"}:
        return [(expected, True)], [("—", True)]

    def push(out: list[tuple[str, bool]], text: str, bad: bool) -> None:
        if out and out[-1][1] == bad:
            out[-1] = (out[-1][0] + text, bad)
        else:
            out.append((text, bad))

    left: list[tuple[str, bool]] = []
    right: list[tuple[str, bool]] = []
    for kind, src, dst in _levenshtein_ops(expected, actual):
        if kind == "equal":
            push(left, src, False)
            push(right, dst, False)
        elif kind == "sub":
            push(left, src, True)
            push(right, dst, True)
        elif kind == "del":
            push(left, src, True)
        else:
            push(right, dst, True)
    return left, right


def _jpeg(image: np.ndarray, max_side: int, quality: int = 90) -> tuple[bytes, float]:
    """Копія для перегляду в браузері і її масштаб відносно оригіналу (якість 90: дрібні літери не пливуть)."""
    height, width = image.shape[:2]
    scale = min(1.0, max_side / max(height, width, 1))
    view = image if scale == 1 else cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("Не вдалося стиснути зображення макета.")
    return encoded.tobytes(), scale


def _collect(folder: Path, role_of: Callable[[Path], str | None]) -> list[OutFile]:
    """Файли, які рушій створив у папці (рекурсивно), з роллю за назвою; None — пропустити."""
    files: list[OutFile] = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        role = role_of(path)
        if role:
            files.append(OutFile(role, path.name, path.read_bytes()))
    return files


def _reference_json(document: Any) -> list[dict[str, Any]]:
    """Абзаци еталона зі словами (жирне, сумнівне) — для показу еталона поруч із макетом."""
    return [
        {
            "index": paragraph.index,
            "source": paragraph.source,
            "tokens": [
                {
                    "index": t.index,
                    "text": t.text,
                    "bold": bool(t.bold),
                    "glued": bool(t.glued),
                    "doubtful": bool(t.doubtful),
                }
                for t in paragraph.tokens
            ],
        }
        for paragraph in document.paragraphs
    ]


# ------------------------------------------------------------------------------------- звірка макета


MAX_LAYER_WORDS = 50_000


def read_text_layer(path: Path) -> list[Any]:
    """Слова текстового шару PDF, який браузер прочитав через pdf.js (frontend/src/lib/pdfRaster.ts).

    Формат: {"version": 1, "words": [{"text", "x", "y", "w", "h", "bold", "page", "line"}]}, координати —
    пікселі картинки, яку браузер надіслав замість PDF. Фільтр слів той самий, що в label_audit.pdf_source.
    """
    from label_audit.models import OcrWord
    from label_audit.textnorm import meaningful_text, normalize_token

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("файл не є JSON") from exc
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("words"), list):
        raise ValueError("очікується {version: 1, words: [...]}")
    if len(data["words"]) > MAX_LAYER_WORDS:
        raise ValueError(f"забагато слів (понад {MAX_LAYER_WORDS})")
    words: list[Any] = []
    for raw in data["words"]:
        try:
            text = str(raw["text"])[:200]
            box = tuple(round(float(raw[k])) for k in ("x", "y", "w", "h"))
            page, line = int(raw.get("page", 0)), int(raw.get("line", 0))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("слово без тексту чи координат") from exc
        bold = raw.get("bold")
        norm = normalize_token(text)
        if not norm or not meaningful_text(text) or box[2] <= 0 or box[3] <= 0:
            continue
        words.append(
            OcrWord(
                text=text,
                norm=norm,
                conf=99.0,
                bbox=box,
                block_id=40_000,
                line_id=f"pdf{page}-l{line}",
                font_bold=bool(bold) if isinstance(bold, bool) else None,
            )
        )
    return words


def _apply_decisions(issues: list[Any], decisions: list[DecisionIn]) -> tuple[int, int]:
    """Рішення перевіряльника з бази: «на макеті є» ховає рядок, «на макеті немає» робить його браком.

    Логіка та сама, що в label_audit.decisions (mark_dismissed + apply_absences), але без файлів.
    """
    from label_audit.decisions import issue_fingerprint, promote_to_missing

    by_print = {d.fingerprint: d for d in decisions}
    hidden = confirmed = 0
    for issue in issues:
        decision = by_print.get(issue_fingerprint(issue))
        if decision is None:
            continue
        if decision.action == "dismiss":
            issue.dismissed = True
            issue.dismiss_reason = decision.reason
            issue.dismissed_by = decision.by
            hidden += 1
        elif decision.action == "absent" and issue.severity != "critical":
            promote_to_missing(issue, decision.by)
            confirmed += 1
    return hidden, confirmed


def issue_json(index: int, issue: Any, original: Any) -> dict[str, Any]:
    """Розбіжність для API: тексти, рамка на макеті, слова еталона, підсвічені символи.

    original — той самий рядок до рішень перевіряльника: за його відбитком рішення зберігається,
    а з source його можна відновити, не читаючи макет удруге.
    """
    from label_audit.decisions import _look_row, issue_fingerprint
    from label_audit.report_writer import KIND_TITLE, SEVERITY_TITLE

    left, right = diff_segments(issue.expected, issue.actual)
    return {
        "index": index,
        "kind": issue.kind,
        "kind_title": KIND_TITLE.get(issue.kind, issue.kind),
        "severity": issue.severity,
        "severity_title": SEVERITY_TITLE.get(issue.severity, issue.severity),
        "expected": issue.expected,
        "actual": issue.actual,
        "message": issue.message,
        "bbox": list(issue.bbox) if issue.bbox else None,
        "paragraph": issue.paragraph,
        "token_keys": [list(key) for key in issue.token_keys],
        "dismissed": bool(issue.dismissed),
        "dismiss_reason": issue.dismiss_reason,
        "dismissed_by": issue.dismissed_by,
        "fingerprint": issue_fingerprint(original),
        "decidable": _look_row(original),
        "decided": bool(issue.dismissed) or issue.kind != original.kind,
        "source": {
            "kind": original.kind,
            "severity": original.severity,
            "actual": original.actual,
            "message": original.message,
        },
        "expected_diff": [[text, bad] for text, bad in left],
        "actual_diff": [[text, bad] for text, bad in right],
    }


def stats_json(stats: Any) -> dict[str, Any]:
    """Лічильники звірки."""
    return {
        "ref_tokens": stats.ref_tokens,
        "matched_tokens": stats.matched_tokens,
        "match_ratio": round(stats.match_ratio, 4),
        "critical": stats.critical,
        "warning": stats.warning,
        "info": stats.info,
        "bold_ok": stats.bold_ok,
        "bold_bad": stats.bold_bad,
        "review": stats.review,
        "extra_words": stats.extra_words,
        "missing_words": stats.missing_words,
        "number_bad": stats.number_bad,
        "unread": stats.unread,
        "ocr_words": stats.ocr_words,
        "mean_conf": round(stats.mean_conf, 1),
        "bold_reliable": bool(stats.bold_reliable),
    }


def run_audit(
    layout: Path,
    reference: Path,
    workdir: Path,
    *,
    checked_by: str,
    decisions: list[DecisionIn],
    check_bold: bool = True,
    quarter_turns: int | None = None,
    region: tuple[float, float, float, float] | None = None,
    preview_side: int = 6000,
    progress: Progress | None = None,
    text_layer: Path | None = None,
) -> Output:
    """Звірка макета з еталоном (головна функція Labels): розбіжності, протокол HTML, лист помилок Word.

    text_layer — JSON текстового шару, коли макет — картинка, яку браузер зробив із великого PDF.
    """
    from label_audit.decisions import file_digest
    from label_audit.error_sheet import write_error_sheet
    from label_audit.models import AuditOptions
    from label_audit.pipeline import run_audit as engine_audit
    from label_audit.report_writer import VERDICT_TITLE, protocol_product, rewrite_reports, verdict_sentence

    options = AuditOptions(
        check_bold=check_bold,
        checked_by=checked_by,
        quarter_turns=quarter_turns,
        region=region,
        use_decisions=False,
        use_saved_region=False,
        text_layer=read_text_layer(text_layer) if text_layer else None,
    )
    reports = workdir / "out"
    result, image = engine_audit(str(layout), str(reference), options, progress=progress, report_dir=str(reports))
    originals = [copy.copy(issue) for issue in result.issues]
    hidden, confirmed = _apply_decisions(result.issues, decisions)
    if hidden or confirmed:
        from label_audit.decisions import recount

        recount(result.stats, result.issues)
        result.hidden_by_decision = hidden
        if hidden:
            result.notes.append(f"Сховано за рішенням перевіряльника: {hidden}.")
        if confirmed:
            result.notes.append(f"Підтверджено, що на макеті немає тексту: {confirmed}.")
        rewrite_reports(result, image)
    product = protocol_product(str(reference), str(layout))
    sheet = reports / f"{product}_лист_помилок.docx"
    write_error_sheet(str(sheet), result.reference, [i for i in result.issues if not i.dismissed], product, False)
    preview, scale = _jpeg(image, preview_side)
    verdict = result.stats.verdict
    payload = {
        "product": product,
        "verdict": verdict,
        "verdict_title": VERDICT_TITLE.get(verdict, verdict),
        "verdict_sentence": verdict_sentence(result.stats),
        "stats": stats_json(result.stats),
        "issues": [
            issue_json(i, issue, original)
            for i, (issue, original) in enumerate(zip(result.issues, originals, strict=True))
        ],
        "notes": list(result.notes),
        "image_size": list(result.image_size),
        "preview_scale": scale,
        "quarter_turns": result.quarter_turns,
        "reference_kind": result.reference.kind,
        "reference_warnings": list(result.reference.warnings),
        "reference": _reference_json(result.reference),
        "image_sha256": result.image_sha256 or file_digest(str(layout)),
        "reference_sha256": result.reference_sha256 or file_digest(str(reference)),
        "elapsed_s": round(result.elapsed_s, 1),
        "checked_by": checked_by,
    }

    def role(path: Path) -> str | None:
        if path.suffix == ".html":
            return "protocol"
        if path.suffix == ".docx":
            return "error_sheet"
        return None

    files = [OutFile("preview", "макет.jpg", preview, "image/jpeg"), *_collect(reports, role)]
    return Output(payload, verdict, files)


def reapply_decisions(result: dict[str, Any], decisions: list[DecisionIn]) -> dict[str, Any]:
    """Перераховує збережений результат звірки після нового рішення перевіряльника (без повторного OCR)."""
    from label_audit.decisions import recount
    from label_audit.models import Issue, Stats
    from label_audit.report_writer import VERDICT_TITLE, verdict_sentence

    originals: list[Issue] = []
    for row in result.get("issues", []):
        source = row.get("source") or {}
        originals.append(
            Issue(
                kind=source.get("kind", row["kind"]),
                severity=source.get("severity", row["severity"]),
                expected=row["expected"],
                actual=source.get("actual", row["actual"]),
                message=source.get("message", row["message"]),
                bbox=tuple(row["bbox"]) if row.get("bbox") else None,
                paragraph=row.get("paragraph"),
                token_keys=[tuple(key) for key in row.get("token_keys", [])],
            )
        )
    issues = [copy.copy(issue) for issue in originals]
    _apply_decisions(issues, decisions)
    stats = Stats(**{k: v for k, v in result["stats"].items() if k in Stats.__dataclass_fields__})
    recount(stats, issues)
    updated = dict(result)
    updated["issues"] = [
        issue_json(i, issue, original) for i, (issue, original) in enumerate(zip(issues, originals, strict=True))
    ]
    updated["stats"] = stats_json(stats)
    updated["verdict"] = stats.verdict
    updated["verdict_title"] = VERDICT_TITLE.get(stats.verdict, stats.verdict)
    updated["verdict_sentence"] = verdict_sentence(stats)
    return updated


def error_sheet(result: dict[str, Any], partial: bool) -> tuple[str, bytes]:
    """Word «Зберегти всі помилки» / «Зберегти позначені» зі збереженого результату звірки (без OCR).

    Як у десктопі: лише незакриті рядки, крім довідкових; partial — тільки рядки з зеленою позначкою.
    Повертає назву файла і вміст; ValueError — коли зберігати нічого (текст повідомлення дає сервіс).
    """
    from label_audit.error_sheet import sheet_filename, write_error_sheet
    from label_audit.models import Issue, Paragraph, ReferenceDoc, RefToken

    marked = {int(i) for i in result.get("marked", [])}
    rows = [
        row
        for row in result.get("issues", [])
        if row.get("severity") != "info" and not row.get("dismissed") and (not partial or row["index"] in marked)
    ]
    if not rows:
        raise ValueError("empty")
    paragraphs = [
        Paragraph(
            index=int(p["index"]),
            source=str(p.get("source", "body")),
            tokens=[
                RefToken(
                    text=str(t["text"]),
                    norm="",
                    bold=bool(t.get("bold")),
                    paragraph=int(p["index"]),
                    index=int(t["index"]),
                    glued=bool(t.get("glued")),
                )
                for t in p.get("tokens", [])
            ],
        )
        for p in result.get("reference", [])
    ]
    reference = ReferenceDoc(path="", kind=str(result.get("reference_kind", "")), paragraphs=paragraphs, has_bold=False)
    issues = [
        Issue(
            kind=str(row["kind"]),
            severity=str(row["severity"]),
            expected=str(row["expected"]),
            actual=str(row["actual"]),
            message=str(row.get("message", "")),
            token_keys=[(int(k[0]), int(k[1])) for k in row.get("token_keys", [])],
        )
        for row in rows
    ]
    product = str(result.get("product") or "етикетка")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "sheet.docx"
        write_error_sheet(str(path), reference, issues, product, partial)
        return sheet_filename(product, partial), path.read_bytes()


# ------------------------------------------------------------------------------------- пакет пар


def batch_pairs(folder: Path) -> tuple[list[tuple[Path, Path]], list[str]]:
    """Пари «макет + еталон» у папці: pairs.json або однакові назви (як кнопка «Папка…» у Labels)."""
    from label_audit.batch import pair_jobs

    pairs, notes = pair_jobs(str(folder))
    return [(Path(image), Path(ref)) for image, ref in pairs], list(notes)


def batch_line_rank(verdict_title: str, warning: int, name: str) -> tuple[int, int, str]:
    """Черга перегляду пакета: збій, брак, зауваження, решта; усередині — більше «подивитись» вище."""
    from label_audit.batch import batch_rank
    from label_audit.models import BatchLine

    rank: tuple[int, int, str] = batch_rank(BatchLine(name, verdict_title, None, warning, "", ""))
    return rank


# ------------------------------------------------------------------------------------- макет у макет


def _regions(result: Any) -> list[dict[str, Any]]:
    groups = ("text_regions", "color_regions", "line_regions", "image_regions", "hidden_regions", "other_regions")
    return [
        {
            "kind": region.kind,
            "box": list(region.box),
            "box_mm": list(region.box_mm(result.dpi)),
            "pixels": int(region.pixels),
            "strength": int(region.strength),
        }
        for group in groups
        for region in getattr(result, group)
    ]


def _page_px(result: Any) -> list[int]:
    image = result.full_before if result.full_before is not None else result.full_after
    return [int(image.shape[1]), int(image.shape[0])] if image is not None else []


# ------------------------------------------------------------------ рішення перевіряльника «макет у макет»

# Що людина має вирішити («головне») і що лише дрібніше (колір, лінії) — як у підсумку.
LAYOUT_MAIN_KINDS = ("text", "image", "other")
LAYOUT_KIND_TITLES = {
    "text": "Текст",
    "image": "Зображення",
    "other": "Графіка",
    "color": "Колір елемента",
    "line": "Лінія висічки чи рамки",
    "line_color": "Колір лінії",
}


def _box_share(boxes: list[list[int]], page: list[int]) -> float:
    """Частка сторінки під рамками (об'єднання на сітці 4×4 пікселі, як у layout_similarity)."""
    import numpy as np

    step = 4
    width, height = -(-page[0] // step), -(-page[1] // step)
    mask = np.zeros((height, width), dtype=bool)
    for x, y, w, h in boxes:
        mask[y // step : -(-(y + h) // step), x // step : -(-(x + w) // step)] = True
    return float(mask.sum()) / float(width * height)


def apply_layout_decisions(pair: dict[str, Any]) -> dict[str, Any]:
    """Перерахунок пари після рішень: «не помилка» не знижує відсоток, «помилка» — вердикт «Є помилки»."""
    decisions: dict[str, Any] = pair.get("decisions") or {}
    regions: list[dict[str, Any]] = pair.get("regions") or []
    page = pair.get("page_px") or []
    if page:

        def kept(kind: str) -> list[list[int]]:
            return [
                r["box"]
                for i, r in enumerate(regions)
                if r["kind"] == kind and (decisions.get(str(i)) or {}).get("decision") != "ok"
            ]

        pair["similarity"] = {
            "text": _pct(1 - _box_share(kept("text"), page)),
            "images": _pct(1 - _box_share(kept("image"), page)),
        }
    main = [i for i, r in enumerate(regions) if r["kind"] in LAYOUT_MAIN_KINDS]
    errors = [i for i, r in enumerate(regions) if (decisions.get(str(i)) or {}).get("decision") == "error"]
    open_main = [i for i in main if str(i) not in decisions]
    base = pair.setdefault("auto_level", [pair.get("level"), pair.get("level_title"), pair.get("level_reason")])
    if not pair.get("barcodes_ok", True):
        pair["level"], pair["level_title"], pair["level_reason"] = base
    elif errors:
        pair["level"], pair["level_title"] = "fail", "Є помилки"
        pair["level_reason"] = f"Перевіряльник позначив помилки: {len(errors)}. Виправте ці місця на новому макеті."
    elif decisions and not open_main:
        pair["level"], pair["level_title"] = "ok", "Перевірено — помилок немає"
        pair["level_reason"] = "Усі зміни переглянуто й позначено як «не помилка»."
    elif decisions:
        pair["level"], pair["level_title"] = "review", LAYOUT_LEVELS["review"]
        pair["level_reason"] = f"Залишилось вирішити місць: {len(open_main)} (текст, зображення, графіка)."
    else:
        pair["level"], pair["level_title"], pair["level_reason"] = base
    return pair


def layouts_verdict(pairs: list[dict[str, Any]]) -> str:
    """Вердикт задачі «макет у макет»: найгірша пара."""
    levels = {p.get("level") for p in pairs}
    return "" if not pairs else "fail" if "fail" in levels else "ok" if levels == {"ok"} else "review"


def _barcodes(codes: list[Any]) -> list[dict[str, Any]]:
    return [{"code": b.code, "kind": b.kind, "valid": bool(b.valid)} for b in codes]


def _pct(value: float) -> float:
    """Частка → відсотки з одним знаком, без «100 %» для майже повного збігу."""
    pct = max(0.0, min(100.0, value * 100))
    return round(pct, 1) if pct < 99.95 or value >= 1 else 99.9


def _plural(n: int, one: str, few: str, many: str) -> str:
    tail = n % 100
    if 11 <= tail <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(n % 10, many)


def _places(n: int) -> str:
    return f"{n} {_plural(n, 'місце', 'місця', 'місць')}"


def layout_similarity(result: Any) -> dict[str, float]:
    """Схожість макетів у відсотках окремо для тексту й зображень: яка частка сторінки НЕ змінилася.

    Зміни рахуються площею їхніх рамок (об'єднання, без подвійного рахунку). Колір фону й елементів у відсоток
    не входить: він лише примітка в підсумку (рішення користувача — показувати «Текст» і «Зображення»).
    """
    import numpy as np

    image = result.full_before if result.full_before is not None else result.full_after
    if image is None:
        return {}
    step = 4  # сітка 4×4 пікселі: достатньо для відсотків і в сотні разів легше за повний растр
    height, width = -(-image.shape[0] // step), -(-image.shape[1] // step)
    page = float(height * width)

    def area(regions: list[Any]) -> float:
        mask = np.zeros((height, width), dtype=bool)
        for region in regions:
            x, y, w, h = region.box
            mask[y // step : -(-(y + h) // step), x // step : -(-(x + w) // step)] = True
        return float(mask.sum()) / page

    return {"text": _pct(1 - area(result.text_regions)), "images": _pct(1 - area(result.image_regions))}


def layout_summary(result: Any) -> tuple[list[dict[str, str]], dict[str, list[str]]]:
    """Висновок «макет у макет» людською мовою: рядки (стан, заголовок, пояснення) і підсумок «головне / дрібніше».

    Числа — це кількість місць на макеті, обведених рамками (одне змінене слово — зазвичай одне місце).
    """
    lines: list[dict[str, str]] = []
    main: list[str] = []
    minor: list[str] = []

    def add(state: str, title: str, detail: str = "") -> None:
        lines.append({"state": state, "title": title, "detail": detail})

    texts = len(result.text_regions)
    if result.text_ok:
        add("ok", "Текст: без змін", "Жодна літера, цифра чи знак не змінилися.")
    else:
        add(
            "bad",
            f"Текст: змінено {_places(texts)}",
            "Місця, де літери, цифри чи знаки відрізняються від оригіналу. Кожне обведено червоною рамкою "
            "на новому макеті нижче — перевірте їх.",
        )
        main.append(f"текст ({_places(texts)})")
    codes_before = ", ".join(b.code for b in result.barcodes_before) or "немає"
    codes_after = ", ".join(b.code for b in result.barcodes_after) or "немає"
    if result.barcodes_before or result.barcodes_after:
        if result.barcodes_ok:
            add("ok", "Штрихкод: той самий, контрольна цифра правильна", f"{codes_after}.")
        else:
            add("bad", "Штрихкод: відрізняється", f"Було: {codes_before}. Стало: {codes_after}.")
            main.append("штрихкод")
    if not result.size_match:
        add(
            "warn",
            "Розмір сторінки: різний",
            "Оригінал {:.0f}×{:.0f} мм, новий {:.0f}×{:.0f} мм. Новий макет розтягнуто до розміру оригіналу, "
            "тому решта порівняння може показувати зайві зміни.".format(
                *result.original_size_mm, *result.layout_size_mm
            ),
        )
        main.append("розмір сторінки")
    if result.images_changed:
        detail = "Фото чи картинки на новому макеті інші."
        if result.images_before != result.images_after:
            detail += f" Картинок було {result.images_before}, стало {result.images_after}."
        add("warn", "Зображення: змінено", detail + " Порівняйте «Оригінал» і «Новий макет» нижче.")
        main.append("зображення")
    else:
        add("ok", "Зображення: без змін")
    if result.tone is not None:
        tone = result.tone
        strength = "ледь помітно" if tone.delta < 12 else "помітно" if tone.delta < 40 else "сильно"
        add(
            "warn",
            "Колір фону: змінено",
            f"На {tone.share:.0%} сторінки фон {strength} іншого відтінку "
            f"(RGB {tuple(tone.before)} → {tuple(tone.after)}).",
        )
        minor.append(f"колір фону ({strength})")
    colors = len(result.color_regions)
    if colors:
        add(
            "warn",
            f"Колір окремих елементів: змінено {_places(colors)}",
            "Напис, плашка чи лінія тієї ж форми, але іншого кольору. Позначено жовтим.",
        )
        minor.append(f"колір елементів ({_places(colors)})")
    shaped = [r for r in result.line_regions if r.kind == "line"]
    colored = [r for r in result.line_regions if r.kind == "line_color"]
    if shaped or colored:
        parts = []
        if shaped:
            parts.append(f"{_places(len(shaped))} — інше положення чи форма")
        if colored:
            parts.append(f"{_places(len(colored))} — лише колір")
        add("warn", f"Лінії висічки й рамки: змінено {_places(len(shaped) + len(colored))}", "; ".join(parts) + ".")
        minor.append(f"лінії ({_places(len(shaped) + len(colored))})")
    else:
        add("ok", "Лінії висічки й рамки: без змін")
    if result.other_regions:
        add(
            "warn",
            f"Інші зміни: {_places(len(result.other_regions))}",
            "Поза текстом і фото: прозорість, накладання шарів. Позначено синім.",
        )
        minor.append(f"інше ({_places(len(result.other_regions))})")
    if result.hidden_regions:
        add(
            "info",
            f"Невидимі в друці відмінності: {_places(len(result.hidden_regions))}",
            "Вектор під фото: на надрукованому макеті їх не видно.",
        )
    return lines, {"main": main, "minor": minor}


LAYOUT_LEVELS = {"ok": "Збігається", "review": "Є зміни — перевірте", "fail": "Суттєва розбіжність"}


def layout_level(result: Any, similarity: dict[str, float], headline: dict[str, list[str]]) -> tuple[str, str]:
    """Вердикт пари від того, ЩО змінилося, а не від кількості місць.

    «Суттєва розбіжність» — лише інший штрихкод (товар не проскануєш). Змінений текст, фото чи колір — «Є зміни —
    перевірте»: людина дивиться позначені місця. «Збігається» — нічого не змінилося.
    """
    if not result.barcodes_ok:
        before = ", ".join(b.code for b in result.barcodes_before) or "немає"
        after = ", ".join(b.code for b in result.barcodes_after) or "немає"
        return "fail", f"Штрихкод на новому макеті інший: {before} → {after}."
    changes = [*headline["main"], *headline["minor"]]
    if result.text_ok and not changes and min(similarity.values(), default=100.0) >= 99.5:
        return "ok", "Текст, штрихкод, зображення й кольори ті самі."
    what = ", ".join(changes) if changes else "дрібні відмінності"
    code = "Штрихкод той самий. " if result.barcodes_before or result.barcodes_after else ""
    return "review", f"{code}Змінилося: {what}. Це не брак: перегляньте позначені місця й вирішіть."


def layout_json(result: Any, preview_scale: float) -> dict[str, Any]:
    """Одна пара «макет у макет» для API."""
    summary, headline = layout_summary(result)
    similarity = layout_similarity(result)
    level, reason = layout_level(result, similarity, headline)
    return {
        "level": level,
        "level_title": LAYOUT_LEVELS[level],
        "level_reason": reason,
        "original": os.path.basename(result.original),
        "layout": os.path.basename(result.layout),
        "verdict": result.verdict,
        "text_ok": result.text_ok,
        "barcodes_ok": result.barcodes_ok,
        "images_changed": bool(result.images_changed),
        "size_match": bool(result.size_match),
        "layers_separated": bool(result.layers_separated),
        "original_size_mm": list(result.original_size_mm),
        "layout_size_mm": list(result.layout_size_mm),
        "dpi": result.dpi,
        "summary": summary,
        "headline": headline,
        "similarity": similarity,
        "regions": _regions(result),
        "page_px": _page_px(result),
        "decisions": {},
        "barcodes_before": _barcodes(result.barcodes_before),
        "barcodes_after": _barcodes(result.barcodes_after),
        "tone": (
            {
                "share": result.tone.share,
                "before": list(result.tone.before),
                "after": list(result.tone.after),
                "delta": result.tone.delta,
            }
            if result.tone
            else None
        ),
        "notes": list(result.notes),
        "preview_scale": preview_scale,
        "original_digest": result.original_digest,
        "layout_digest": result.layout_digest,
    }


def run_layouts(
    pairs: list[tuple[Path, Path]],
    workdir: Path,
    *,
    checked_by: str,
    notes: list[str] | None = None,
    preview_side: int = 6000,
    progress: Progress | None = None,
) -> Output:
    """«Макет у макет»: попіксельна звірка пар (затверджений → новий), PDF-протокол і карти різниць."""
    from label_audit.compare_report import write_pdf
    from label_audit.layout_compare import compare_layouts

    results = []
    files: list[OutFile] = []
    rows: list[dict[str, Any]] = []
    total = max(1, len(pairs))
    for index, (before, after) in enumerate(pairs):

        def step(fraction: float, message: str, index: int = index) -> None:
            if progress:
                progress((index + fraction) / total * 0.9, message)

        result = compare_layouts(str(before), str(after), checked_by=checked_by, progress=step)
        scale = 1.0
        if result.full_after is not None and result.full_before is not None:
            after_jpg, scale = _jpeg(result.full_after, preview_side)
            before_jpg, _ = _jpeg(result.full_before, preview_side)
            files.append(OutFile(f"after_{index}", f"{index + 1}_новий.jpg", after_jpg, "image/jpeg"))
            files.append(OutFile(f"before_{index}", f"{index + 1}_оригінал.jpg", before_jpg, "image/jpeg"))
        rows.append(layout_json(result, scale))
        results.append(result)
    if progress:
        progress(0.92, "Пишу PDF-протокол")
    reports = workdir / "out"
    reports.mkdir(parents=True, exist_ok=True)
    pdf = reports / "Макет_у_макет.pdf"
    write_pdf(results, str(pdf), notes=notes or [], checked_by=checked_by)

    def role(path: Path) -> str | None:
        if path.suffix == ".pdf":
            return "report"
        if path.name.endswith("_карта.png"):
            return "map"
        if path.name.endswith("_різниця.png"):
            return "diff"
        return None

    files.extend(_collect(reports, role))
    verdict = layouts_verdict(rows)
    return Output({"pairs": rows, "notes": list(notes or [])}, verdict, files)


def layout_pairs(files: list[Path]) -> tuple[list[tuple[Path, Path]], list[str]]:
    """Багато файлів → пари «оригінал → новий» за артикулом у назві (як у Labels)."""
    from label_audit.layout_compare import pairs_from_files

    pairs, notes = pairs_from_files([str(f) for f in files])
    return [(Path(a), Path(b)) for a, b in pairs], list(notes)


# ------------------------------------------------------------------------------------- еталон


def _findings_json(findings: list[Any]) -> list[dict[str, Any]]:
    titles = {
        "allergen": "Алерген без виділення",
        "mixed": "Латиниця в слові",
        "russian": "Російська літера",
        "repeat": "Слово двічі",
        "ecode": "E-код",
        "typo": "Можлива описка",
    }
    return [
        {
            "kind": f.kind,
            "kind_title": titles.get(f.kind, f.kind),
            "text": f.text,
            "message": f.message,
            "paragraph": f.paragraph,
        }
        for f in findings
    ]


def run_reference(
    reference: Path,
    workdir: Path,
    *,
    checked_by: str,
    new_reference: Path | None = None,
    progress: Progress | None = None,
) -> Output:
    """Перевірка еталона (алергени, описки, латиниця, російські літери) і, якщо є другий, — що змінилося."""
    from label_audit.reference_check import check_reference, summary
    from label_audit.reference_diff import compare_references, write_diff_docx
    from label_audit.reference_loader import load_reference
    from label_audit.reference_tools import save_reference_docx

    reports = workdir / "out"
    reports.mkdir(parents=True, exist_ok=True)
    document = load_reference(str(reference), progress=progress)
    findings = check_reference(document)
    payload: dict[str, Any] = {
        "name": reference.name,
        "kind": document.kind,
        "has_bold": bool(document.has_bold),
        "warnings": list(document.warnings),
        "paragraphs": _reference_json(document),
        "findings": _findings_json(findings),
        "summary": summary(findings),
        "changes": None,
    }
    if document.kind not in ("docx", "text", "rtf", "odt", "html", "pdf-text"):
        # скан чи фото: розпізнаний текст → Word, щоб технолог виправив і зберіг як еталон
        save_reference_docx(document, str(reports / f"{reference.stem}_розпізнано.docx"))
    if new_reference is not None:
        if progress:
            progress(0.6, "Читаю новий еталон")
        newer = load_reference(str(new_reference))
        changes = compare_references(document, newer)
        payload["new_name"] = new_reference.name
        payload["new_findings"] = _findings_json(check_reference(newer))
        payload["changes"] = [
            {
                "kind": c.kind,
                "title": c.title,
                "before": c.before,
                "after": c.after,
                "context_before": c.context_before,
                "context_after": c.context_after,
                "flags": list(c.flags),
            }
            for c in changes
        ]
        write_diff_docx(document, newer, changes, str(reports / "Зміни_еталона.docx"), checked_by)
    files = _collect(reports, lambda p: "changes" if p.name == "Зміни_еталона.docx" else "reference_docx")
    has_findings = bool(findings) or bool(payload["changes"])
    return Output(payload, "review" if has_findings else "ok", files)


# ------------------------------------------------------------------------------------- переклад


def translation_engine() -> str:
    """Чим перекладає сервіс: «deepl» (є ключ DEEPL_API_KEY), «offline» (моделі OPUS-MT) або «» — нічим."""
    from .config import get_settings

    if get_settings().deepl_api_key:
        return "deepl"
    return "offline" if _offline_languages() else ""


def _offline_languages() -> set[str]:
    from label_audit.label_text import LANGUAGES
    from label_audit.translator import installed_packages, translation_chain

    try:
        packages = installed_packages()
    except OSError:
        return set()
    if not packages:
        return set()
    out = set()
    for code in LANGUAGES:
        if code == "uk":
            continue
        try:
            chain = translation_chain(code, packages)
        except Exception:
            chain = []
        if chain:
            out.add(code)
    return out


def translation_languages() -> list[dict[str, str]]:
    """Мови, з яких сервіс уміє перекладати: DeepL (з ключем) і встановлені офлайн-моделі. Порожньо — нічим."""
    from label_audit.label_text import LANGUAGES

    from . import deepl
    from .config import get_settings

    codes = _offline_languages()
    if get_settings().deepl_api_key:
        codes |= deepl.SOURCES
    return [{"code": code, "name": name} for code, (_tess, name) in LANGUAGES.items() if code in codes]


def run_translate(
    layout: Path,
    workdir: Path,
    *,
    checked_by: str,
    language: str = "auto",
    progress: Progress | None = None,
    machine: Callable[[str], Any] | None = None,
) -> Output:
    """Текст макета → переклад українською → Word, з оцінкою якості по блоках.

    machine(мова) — машинний перекладач (DeepL) або None: тоді офлайн-моделі OPUS-MT, як у десктопній програмі.
    """
    from label_audit.label_text import SECTION_TITLES
    from label_audit.translation_docx import translate_layout
    from label_audit.translator import overall_quality, quality_label

    reports = workdir / "out"
    reports.mkdir(parents=True, exist_ok=True)
    target = reports / f"{layout.stem}_переклад.docx"
    from label_audit.translator import LabelTranslator

    def factory(source: str) -> LabelTranslator:
        chosen = machine(source) if machine else None
        return LabelTranslator(source, machine=chosen) if chosen is not None else LabelTranslator(source)

    out = translate_layout(
        str(layout), language, checked_by, str(target), progress=progress, translator_factory=factory
    )
    quality = overall_quality(out.blocks)
    blocks = [
        {
            "section": b.section,
            "section_title": SECTION_TITLES.get(b.section, b.section),
            "original": b.original,
            "translated": b.plain,
            "segments": [[s.text, bool(s.allergen)] for s in b.translated],
            "quality": b.quality,
            "quality_title": quality_label(b.quality) if b.quality is not None else "",
            "weak": list(b.weak),
            "original_table": b.original_table,
            "translated_table": b.translated_table,
        }
        for b in out.blocks
    ]
    payload = {
        "language": out.language,
        "language_name": out.language_name,
        "source": out.source,
        "quality": quality,
        "quality_title": quality_label(quality) if quality is not None else "",
        "blocks": blocks,
        "notes": list(out.notes),
    }
    return Output(payload, "ok", [OutFile("translation", target.name, target.read_bytes())])


# ------------------------------------------------------------------------------------- стан рушія


def readiness() -> list[str]:
    """Порожньо — Tesseract і мовні дані на місці; інакше — що не так."""
    from label_audit.health import readiness as engine_readiness

    problems: list[str] = list(engine_readiness())
    return problems


def layout_sheet(result: dict[str, Any], previews: dict[str, bytes], checked_by: str) -> tuple[str, bytes]:
    """Word-протокол рішень «макет у макет»: для кожної пари — відсотки, вердикт і місця «було / стало» з рішенням.

    previews — JPEG-прев'ю пар (ролі before_N / after_N). Помилки — першими, далі «не помилка», далі не вирішені.
    """
    import io
    from datetime import datetime

    import cv2
    import numpy as np
    from docx import Document
    from docx.shared import Cm, Pt, RGBColor

    def crop(data: bytes | None, box: list[int], scale: float) -> bytes | None:
        if not data:
            return None
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return None
        x, y, w, h = (round(v * scale) for v in box)
        pad = max(12, int(max(w, h) * 0.4))
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(image.shape[1], x + w + pad), min(image.shape[0], y + h + pad)
        part = image[y0:y1, x0:x1].copy()
        cv2.rectangle(part, (x - x0, y - y0), (x - x0 + w, y - y0 + h), (40, 40, 220), max(2, w // 60 + 1))
        ok, out = cv2.imencode(".jpg", part, [cv2.IMWRITE_JPEG_QUALITY, 88])
        return out.tobytes() if ok else None

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(9)
    doc.add_heading("Макет у макет — протокол перевірки", level=1)
    doc.add_paragraph(f"Перевірив: {checked_by or '—'} · {datetime.now().strftime('%d.%m.%Y %H:%M')}")
    order = {"error": 0, "ok": 1}
    for index, pair in enumerate(result.get("pairs", [])):
        doc.add_heading(f"{pair.get('original')} → {pair.get('layout')}", level=2)
        sim = pair.get("similarity") or {}
        if sim:
            doc.add_paragraph(f"Текст {sim.get('text')} % · Зображення {sim.get('images')} %")
        verdict = doc.add_paragraph()
        verdict.add_run(f"{pair.get('level_title', '')}. ").bold = True
        verdict.add_run(str(pair.get("level_reason", "")))
        decisions: dict[str, Any] = pair.get("decisions") or {}
        regions = pair.get("regions") or []
        rows = [
            (i, r)
            for i, r in enumerate(regions)
            if r["kind"] != "hidden" and (r["kind"] in LAYOUT_MAIN_KINDS or str(i) in decisions)
        ]
        rows.sort(key=lambda item: (order.get((decisions.get(str(item[0])) or {}).get("decision", ""), 2), item[0]))
        if not rows:
            doc.add_paragraph("Змін тексту й зображень немає.")
            continue
        scale = float(pair.get("preview_scale") or 1.0)
        before, after = previews.get(f"before_{index}"), previews.get(f"after_{index}")
        table = doc.add_table(rows=1, cols=5)
        table.style = "Table Grid"
        for cell, title in zip(table.rows[0].cells, ("№", "Що", "Було", "Стало", "Рішення"), strict=True):
            cell.text = title
        for number, (i, region) in enumerate(rows, start=1):
            decision = decisions.get(str(i)) or {}
            cells = table.add_row().cells
            cells[0].text = str(number)
            x, y, w, h = (round(v, 1) for v in region.get("box_mm", [0, 0, 0, 0]))
            cells[1].text = f"{LAYOUT_KIND_TITLES.get(region['kind'], region['kind'])}\n{x}×{y} мм, {w}×{h} мм"
            for cell, data in ((cells[2], before), (cells[3], after)):
                picture = crop(data, region["box"], scale)
                if picture:
                    cell.paragraphs[0].add_run().add_picture(io.BytesIO(picture), width=Cm(4.2))
            label = {"error": "Помилка", "ok": "Не помилка"}.get(decision.get("decision", ""), "Не вирішено")
            run = cells[4].paragraphs[0].add_run(label)
            run.bold = True
            if decision.get("decision") == "error":
                run.font.color.rgb = RGBColor(0xC0, 0x20, 0x20)
            extra = [decision.get("reason", ""), decision.get("by", "")]
            if any(extra):
                cells[4].add_paragraph(" · ".join(e for e in extra if e))
    out = io.BytesIO()
    doc.save(out)
    return "Макет_у_макет_рішення.docx", out.getvalue()

"""Протокол звірки: HTML і JSON у папці дня. Word протоколу не пишеться."""

from __future__ import annotations

import base64
import html
import json
import os
import re
from datetime import datetime

import cv2
import numpy as np

from label_audit import APP_TITLE
from label_audit.models import AuditResult, BatchLine, Issue
from label_audit.textnorm import diff_html

KIND_TITLE = {
    "number": "Число",
    "text": "Інше слово",
    "case": "Літери",
    "syntax": "Знак",
    "missing": "Немає тексту",
    "unread": "Не прочитано",
    "extra": "Зайвий текст",
    "bold": "Жирний шрифт",
    "review": "Невпевнено",
}

SEVERITY_TITLE = {
    "critical": "Виправити",
    "warning": "Подивитись",
    "info": "Зайве",
}

VERDICT_TITLE = {
    "ok": "МОЖНА В ДРУК",
    "review": "Є ЗАУВАЖЕННЯ",
    "fail": "БРАК",
}


def verdict_sentence(stats) -> str:
    """Коротко над списком: частка збігу і скільки місць не збіглось.

    Частка не змінює вердикт у протоколі: дірка в читанні не скасовує розбіжність.
    """
    if stats.ref_tokens:
        percent = int(round(100 * stats.matched_tokens / stats.ref_tokens))
        head = f"Збіг {percent}% ({stats.matched_tokens} із {stats.ref_tokens} слів)."
    else:
        head = "В еталоні немає слів для збігу."
    if stats.critical:
        return f"{head} Не збіглось: {stats.critical}."
    return head


_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_UNSAFE = re.compile(r'[<>:"/\\|?*]+')


def protocol_product(reference_path: str, image_path: str = "") -> str:
    """Назва виробу з імені еталона, без знаків, які Windows не пускає в ім’я файла."""
    raw = os.path.splitext(os.path.basename(reference_path or image_path))[0]
    cleaned = _UNSAFE.sub(" ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:80] or "етикетка"


def _reports_root(directory: str) -> str:
    """Корінь «Звірка». Якщо передали вже папку дня, піднімаємось на рівень вище."""
    base = os.path.basename(directory.rstrip("\\/"))
    if _DAY.fullmatch(base):
        return os.path.dirname(directory)
    return directory


def rewrite_reports(result: AuditResult, image: np.ndarray) -> None:
    """Перезаписує вже відкритий протокол. Нову папку і новий час не створює."""
    if result.report_html and result.report_json:
        _write_html(result.report_html, result, image)
        _write_json(result.report_json, result)
        return
    directory = result.report_dir or os.path.join(os.path.dirname(result.reference_path), "Звірка")
    save_reports(result, image, directory)


def save_reports(result: AuditResult, image: np.ndarray, directory: str) -> AuditResult:
    """HTML і JSON у «Звірка/РРРР-ММ-ДД». Ім’я: час і виріб, щоб перевірки не зливались."""
    when = datetime.now()
    day = os.path.join(_reports_root(directory), when.strftime("%Y-%m-%d"))
    os.makedirs(day, exist_ok=True)
    product = protocol_product(result.reference_path, result.image_path)
    stem = f"{when.strftime('%H-%M')}_{product}"
    html_path = os.path.join(day, stem + ".html")
    if os.path.exists(html_path):
        stem = f"{when.strftime('%H-%M-%S')}_{product}"
        html_path = os.path.join(day, stem + ".html")
    json_path = os.path.join(day, stem + ".json")
    _write_html(html_path, result, image)
    _write_json(json_path, result)
    result.report_dir = day
    result.report_html = html_path
    result.report_docx = ""
    result.report_json = json_path
    return result


def crop_issue(image: np.ndarray, issue: Issue, max_side: int = 720) -> np.ndarray | None:
    if issue.bbox is None:
        return None
    height, width = image.shape[:2]
    x, y, w, h = issue.bbox
    pad_x = max(16, int(w * 0.12))
    pad_y = max(12, int(h * 1.1))
    x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
    x1, y1 = min(width, x + w + pad_x), min(height, y + h + pad_y)
    if x1 <= x0 or y1 <= y0:
        return None
    crop = image[y0:y1, x0:x1].copy()
    cv2.rectangle(
        crop,
        (x - x0, y - y0),
        (x - x0 + w, y - y0 + h),
        _RED,
        max(2, int(round(max(h, 8) * 0.08))),
    )
    longest = max(crop.shape[:2])
    if longest > max_side:
        scale = max_side / longest
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return crop


def overview_image(image: np.ndarray, issues: list[Issue], max_side: int = 1600) -> np.ndarray:
    height, width = image.shape[:2]
    scale = min(1.0, max_side / max(height, width))
    view = image if scale == 1 else cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    for issue in issues:
        if issue.bbox is None:
            continue
        x, y, w, h = issue.bbox
        p1 = (int(x * scale), int(y * scale))
        p2 = (int((x + w) * scale), int((y + h) * scale))
        cv2.rectangle(view, p1, p2, _RED, 2)
    return view


# BGR. Будь-яка розбіжність на макеті — червона рамка.
_RED = (32, 32, 210)


def _diff_pair(issue: Issue) -> tuple[str, str]:
    return diff_html(issue.expected, "" if issue.actual in {"", "—"} else issue.actual)


def _png_bytes(image: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        return b""
    return encoded.tobytes()


def _write_html(path: str, result: AuditResult, image: np.ndarray) -> None:
    stats = result.stats
    when = datetime.now().strftime("%d.%m.%Y %H:%M")
    shown = [issue for issue in result.issues if issue.severity != "info" and not issue.dismissed]
    overview = overview_image(image, shown)
    overview_uri = "data:image/png;base64," + base64.b64encode(_png_bytes(overview)).decode("ascii")
    rows = []
    for number, issue in enumerate(shown, start=1):
        crop = crop_issue(image, issue)
        if crop is not None:
            uri = "data:image/png;base64," + base64.b64encode(_png_bytes(crop)).decode("ascii")
            picture = f'<img src="{uri}" alt="фрагмент макета">'
        else:
            picture = "<p class='muted'>Фрагмент на макеті не виділено — текст не знайдено.</p>"
        rows.append(
            f"""
            <article class="issue {html.escape(issue.severity)}">
              <header>
                <span class="num">{number}</span>
                <span class="sev">{html.escape(SEVERITY_TITLE.get(issue.severity, issue.severity))}</span>
                <span class="kind">{html.escape(KIND_TITLE.get(issue.kind, issue.kind))}</span>
              </header>
              <p>{html.escape(issue.message)}</p>
              <div class="cols">
                <div><h3>Має бути</h3><p>{_diff_pair(issue)[0]}</p></div>
                <div><h3>Зараз на макеті</h3><p>{_diff_pair(issue)[1]}</p></div>
              </div>
              {picture}
            </article>
            """
        )
    notes = "".join(f"<li>{html.escape(note)}</li>" for note in result.notes)
    ratio = f"{stats.match_ratio * 100:.1f}"
    document = f"""<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="utf-8">
<title>Протокол звірки етикетки</title>
<style>
  body {{ font-family: "Segoe UI", sans-serif; color: #1c2430; margin: 32px auto; max-width: 980px; background: #f4f6f8; }}
  main {{ background: white; padding: 32px 36px 48px; border: 1px solid #d5dde6; }}
  h1 {{ font-size: 26px; margin: 0 0 4px; letter-spacing: 0.02em; }}
  .sub {{ color: #5c6b7a; margin: 0 0 20px; }}
  .verdict {{ display: inline-block; padding: 8px 14px; font-weight: 700; letter-spacing: 0.04em; }}
  .verdict.ok {{ background: #e5f6ec; color: #166534; }}
  .verdict.review {{ background: #fff4e5; color: #9a3412; }}
  .verdict.fail {{ background: #fde8e8; color: #9f1239; }}
  .cards {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 18px 0 8px; }}
  .card {{ border: 1px solid #d5dde6; padding: 10px 12px; }}
  .card b {{ display: block; font-size: 22px; }}
  .card span {{ color: #5c6b7a; font-size: 12px; }}
  table.meta {{ width: 100%; border-collapse: collapse; margin: 16px 0 20px; }}
  table.meta td {{ border-bottom: 1px solid #e6edf3; padding: 6px 4px; vertical-align: top; }}
  table.meta td:first-child {{ width: 180px; color: #5c6b7a; }}
  img {{ max-width: 100%; height: auto; border: 1px solid #e1e7ee; }}
  article.issue {{ border-top: 1px solid #e1e7ee; padding: 16px 0 8px; }}
  article.issue {{ border-left: 4px solid #c41212; padding-left: 12px; }}
  article header .sev {{ color: #c41212; }}
  .bad {{ color: #c41212; font-weight: 700; background: #fde8e8; }}
  article header {{ display: flex; gap: 10px; align-items: baseline; }}
  .num {{ font-weight: 700; color: #5c6b7a; }}
  .kind {{ color: #1c2430; font-weight: 650; }}
  .cols {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
  .cols h3 {{ margin: 0 0 4px; font-size: 12px; color: #5c6b7a; font-weight: 600; }}
  .muted {{ color: #5c6b7a; }}
  ul {{ margin-top: 0; }}
</style>
</head>
<body>
<main>
  <p class="sub">Протокол звірки макета етикетки · {html.escape(APP_TITLE)} · {when}</p>
  <h1>Контроль тексту і жирного накреслення</h1>
  <p class="verdict {html.escape(stats.verdict)}">{html.escape(verdict_sentence(stats))}</p>
  <div class="cards">
    <div class="card"><b>{stats.critical}</b><span>треба виправити</span></div>
    <div class="card"><b>{stats.warning}</b><span>подивитись очима</span></div>
    <div class="card"><b>{stats.bold_bad}</b><span>жирний шрифт</span></div>
    <div class="card"><b>{stats.matched_tokens} із {stats.ref_tokens}</b><span>слів еталона знайдено</span></div>
  </div>
  <table class="meta">
    <tr><td>Макет</td><td>{html.escape(result.image_path)}</td></tr>
    <tr><td>Еталон</td><td>{html.escape(result.reference_path)}</td></tr>
    <tr><td>Відбиток макета</td><td>{html.escape(_short_digest(result.image_sha256))}</td></tr>
    <tr><td>Відбиток еталона</td><td>{html.escape(_short_digest(result.reference_sha256))}</td></tr>
    <tr><td>Перевірив</td><td>{html.escape(result.checked_by or "—")}</td></tr>
    <tr><td>Знайдено</td><td>{ratio}% слів еталона є на макеті</td></tr>
    {"" if not result.hidden_by_decision else f"<tr><td>Сховано рішенням</td><td>{result.hidden_by_decision} — не автоматично, тільки те, що закрив перевіряльник</td></tr>"}
  </table>
  {"<ul>" + notes + "</ul>" if notes else ""}
  {_closed_html(result)}
  <h2>Макет із позначеними розбіжностями</h2>
  <img src="{overview_uri}" alt="макет">
  <h2>Що робити з макетом</h2>
  {"".join(rows) if rows else "<p>Виправляти нічого не потрібно.</p>"}
  <p class="muted">Червоне — треба виправити на макеті. «Подивитись» — програма прочитала невпевнено: якщо на макеті справді написано інакше, ніж в еталоні, це теж помилка друку. Зайвий дрібний шум читання в цей список не входить.</p>
</main>
</body>
</html>
"""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(document)


def _closed_issues(result: AuditResult) -> list[Issue]:
    return [issue for issue in result.issues if issue.dismissed and issue.severity != "info"]


def _closed_html(result: AuditResult) -> str:
    closed = _closed_issues(result)
    if not closed:
        return ""
    items = []
    for issue in closed:
        why = issue.dismiss_reason or "причину не вказано"
        who = issue.dismissed_by or "перевіряльник"
        items.append(
            "<li>"
            + html.escape(KIND_TITLE.get(issue.kind, issue.kind))
            + ": "
            + html.escape(issue.expected or "—")
            + " / "
            + html.escape(issue.actual or "—")
            + ". "
            + html.escape(why)
            + ". "
            + html.escape(who)
            + ".</li>"
        )
    return "<h2>Сховано рішенням перевіряльника</h2><ul>" + "".join(items) + "</ul>"


def _short_digest(digest: str) -> str:
    if not digest:
        return "—"
    return digest[:16]


def _write_json(path: str, result: AuditResult) -> None:
    payload = {
        "image": result.image_path,
        "reference": result.reference_path,
        "image_sha256": result.image_sha256,
        "reference_sha256": result.reference_sha256,
        "checked_by": result.checked_by,
        "hidden_by_decision": result.hidden_by_decision,
        "verdict": result.stats.verdict,
        "match_ratio": round(result.stats.match_ratio, 4),
        "elapsed_s": round(result.elapsed_s, 2),
        "stats": {
            "ref_tokens": result.stats.ref_tokens,
            "matched_tokens": result.stats.matched_tokens,
            "critical": result.stats.critical,
            "warning": result.stats.warning,
            "info": result.stats.info,
            "bold_ok": result.stats.bold_ok,
            "bold_bad": result.stats.bold_bad,
            "missing_words": result.stats.missing_words,
            "extra_words": result.stats.extra_words,
            "number_bad": result.stats.number_bad,
            "ocr_words": result.stats.ocr_words,
            "mean_conf": round(result.stats.mean_conf, 2),
        },
        "notes": result.notes,
        "closed": [
            {
                "kind": issue.kind,
                "expected": issue.expected,
                "actual": issue.actual,
                "reason": issue.dismiss_reason,
                "by": issue.dismissed_by,
            }
            for issue in _closed_issues(result)
        ],
        "issues": [
            {
                "kind": issue.kind,
                "severity": issue.severity,
                "expected": issue.expected,
                "actual": issue.actual,
                "message": issue.message,
                "bbox": list(issue.bbox) if issue.bbox else None,
                "paragraph": issue.paragraph,
                "dismissed": issue.dismissed,
            }
            for issue in result.issues
            if not issue.dismissed
        ],
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def save_folder_summary(folder: str, lines: list[BatchLine], notes: list[str], checked_by: str) -> str:
    """Один HTML на всю папку. Лежить у «Звірка» поруч із протоколами пар."""
    directory = os.path.join(folder, "Звірка")
    os.makedirs(directory, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(directory, f"Зведення_{stamp}.html")
    when = datetime.now().strftime("%d.%m.%Y %H:%M")
    rows = []
    for line in lines:
        crit = "—" if line.critical is None else str(line.critical)
        warn = "—" if line.warning is None else str(line.warning)
        if line.report_html and os.path.isfile(line.report_html):
            link = os.path.relpath(line.report_html, directory)
            protocol = f'<a href="{html.escape(link)}">протокол</a>'
        else:
            protocol = "—"
        rows.append(
            "<tr>"
            f"<td>{html.escape(line.name)}</td>"
            f"<td>{html.escape(line.verdict)}</td>"
            f"<td>{crit}</td><td>{warn}</td>"
            f"<td>{protocol}</td>"
            "</tr>"
        )
    extra = "".join(f"<li>{html.escape(note)}</li>" for note in notes)
    who = html.escape(checked_by or "—")
    document = f"""<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="utf-8">
<title>Зведення папки</title>
<style>
  body {{ font-family: "Segoe UI", sans-serif; color: #1c2430; margin: 32px auto; max-width: 980px; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ border-bottom: 1px solid #e6edf3; padding: 8px 6px; text-align: left; }}
  th {{ color: #5c6b7a; font-weight: 600; }}
  .muted {{ color: #5c6b7a; }}
</style>
</head>
<body>
  <p class="muted">{html.escape(APP_TITLE)} · {when} · перевірив {who}</p>
  <h1>Зведення папки</h1>
  <p>{html.escape(folder)}</p>
  <table>
    <tr><th>Макет</th><th>Вердикт</th><th>Виправити</th><th>Подивитись</th><th></th></tr>
    {"".join(rows)}
  </table>
  {"<ul>" + extra + "</ul>" if extra else ""}
</body>
</html>
"""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(document)
    return path

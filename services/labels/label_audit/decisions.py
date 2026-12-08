"""Рішення перевіряльника: «це не помилка друку».

Ховається лише те місце, яке людина закрила сама, і лише з тим самим
текстом. Інше число — інший відбиток, воно знову потрапляє в список.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

from label_audit.models import Issue, Stats
from label_audit.prefs import app_home


def file_digest(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def issue_fingerprint(issue: Issue) -> str:
    """Відбиток розбіжності. Рамка на картинці в нього не входить: вона плаває."""
    body = "\n".join(
        (
            issue.kind,
            _fold(issue.expected),
            _fold(issue.actual),
        )
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _fold(text: str) -> str:
    return " ".join((text or "").casefold().split())


def _store_path(reference_digest: str) -> str:
    folder = app_home() / "decisions"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / f"{reference_digest}.json")


def _read(reference_digest: str) -> list[dict]:
    path = _store_path(reference_digest)
    if not os.path.isfile(path):
        return []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = data.get("items", []) if isinstance(data, dict) else []
    return [item for item in items if isinstance(item, dict) and item.get("id")]


def _write(reference_digest: str, items: list[dict]) -> None:
    path = _store_path(reference_digest)
    payload = {"items": items}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def remembered_ids(reference_digest: str) -> set[str]:
    return {str(item["id"]) for item in _read(reference_digest)}


def remember(
    reference_digest: str,
    issue: Issue,
    reason: str = "",
    checked_by: str = "",
    action: str = "dismiss",
    source: dict | None = None,
    promoted_id: str = "",
) -> None:
    items = _read(reference_digest)
    fingerprint = issue_fingerprint(issue)
    items = [item for item in items if item.get("id") != fingerprint]
    items.append(
        {
            "id": fingerprint,
            "kind": issue.kind,
            "expected": issue.expected,
            "actual": issue.actual,
            "at": datetime.now().isoformat(timespec="minutes"),
            "reason": reason.strip(),
            "by": checked_by.strip(),
            "action": action,
            "source": source or {},
            "promoted_id": promoted_id,
        }
    )
    _write(reference_digest, items)


def forget_one(reference_digest: str, issue: Issue) -> None:
    fingerprint = issue_fingerprint(issue)
    items = [
        item
        for item in _read(reference_digest)
        if item.get("id") != fingerprint and item.get("promoted_id") != fingerprint
    ]
    if items:
        _write(reference_digest, items)
        return
    forget_all(reference_digest)


def forget_all(reference_digest: str) -> None:
    path = _store_path(reference_digest)
    if os.path.isfile(path):
        os.remove(path)


_FIXED_KINDS = {"text", "number", "case", "syntax", "bold"}
PRESENT_REASON = "На макеті є"
ABSENT_REASON = "На макеті немає"


def _look_row(issue: Issue) -> bool:
    """Рядок «подивитись». Інше слово, число, регістр, знак і жирний шрифт сюди не входять."""
    return issue.severity != "critical" and issue.kind not in _FIXED_KINDS and not issue.dismissed


def mark_dismissed(issues: list[Issue], reference_digest: str) -> int:
    """Позначає вже закриті місця. Список не скорочує: звіт сам їх пропускає.

    Рішення «на макеті немає» тут не ховає рядок: його піднімає apply_absences.
    """
    known = {str(item["id"]): item for item in _read(reference_digest)}
    hidden = 0
    for issue in issues:
        item = known.get(issue_fingerprint(issue))
        if item is None or item.get("action") == "absent":
            issue.dismissed = False
            issue.dismiss_reason = ""
            issue.dismissed_by = ""
            continue
        issue.dismissed = True
        issue.dismiss_reason = str(item.get("reason") or "")
        issue.dismissed_by = str(item.get("by") or "")
        hidden += 1
    return hidden


def confirm_present(reference_digest: str, issue: Issue, checked_by: str = "") -> bool:
    """«На макеті є»: ховає рядок огляду. Брак слова або цифри так не закривається."""
    if not _look_row(issue):
        return False
    remember(
        reference_digest,
        issue,
        reason=PRESENT_REASON,
        checked_by=checked_by,
        action="dismiss",
    )
    issue.dismissed = True
    issue.dismiss_reason = PRESENT_REASON
    issue.dismissed_by = checked_by.strip()
    return True


def promote_to_missing(issue: Issue, checked_by: str = "") -> None:
    who = checked_by.strip()
    tail = f" Підтвердив {who}: на макеті цього немає." if who else " Підтверджено: на макеті цього немає."
    issue.kind = "missing"
    issue.severity = "critical"
    issue.actual = "—"
    issue.message = f"На макеті немає цього тексту: «{issue.expected}».{tail}"
    issue.dismissed = False
    issue.dismiss_reason = ABSENT_REASON
    issue.dismissed_by = who


def confirm_absent(reference_digest: str, issue: Issue, checked_by: str = "") -> bool:
    """«На макеті немає»: рядок огляду стає браком «Немає тексту»."""
    if not _look_row(issue):
        return False
    source_id = issue_fingerprint(issue)
    source = {
        "kind": issue.kind,
        "severity": issue.severity,
        "actual": issue.actual,
        "message": issue.message,
    }
    promote_to_missing(issue, checked_by)
    items = [item for item in _read(reference_digest) if item.get("id") != source_id]
    items.append(
        {
            "id": source_id,
            "kind": source["kind"],
            "expected": issue.expected,
            "actual": source["actual"],
            "at": datetime.now().isoformat(timespec="minutes"),
            "reason": ABSENT_REASON,
            "by": checked_by.strip(),
            "action": "absent",
            "source": source,
            "promoted_id": issue_fingerprint(issue),
        }
    )
    _write(reference_digest, items)
    return True


def apply_absences(issues: list[Issue], reference_digest: str) -> int:
    """Повторна звірка знову ставить брак там, де перевіряльник уже підтвердив відсутність."""
    known = {str(item["id"]): item for item in _read(reference_digest) if item.get("action") == "absent"}
    promoted = 0
    for issue in issues:
        item = known.get(issue_fingerprint(issue))
        if item is None or issue.dismissed or issue.severity == "critical":
            continue
        promote_to_missing(issue, str(item.get("by") or ""))
        promoted += 1
    return promoted


def revert_decision(reference_digest: str, issue: Issue) -> bool:
    """Повертає рядок, який перевіряльник сховав або підтвердив як відсутній."""
    fingerprint = issue_fingerprint(issue)
    items = _read(reference_digest)
    found = next(
        (item for item in items if item.get("id") == fingerprint or item.get("promoted_id") == fingerprint),
        None,
    )
    if found is None:
        return False
    forget_one(reference_digest, issue)
    source = found.get("source") if isinstance(found.get("source"), dict) else {}
    if found.get("action") == "absent" and source:
        issue.kind = str(source.get("kind") or issue.kind)
        issue.severity = str(source.get("severity") or "warning")
        issue.actual = str(source.get("actual") or issue.actual)
        issue.message = str(source.get("message") or issue.message)
    issue.dismissed = False
    issue.dismiss_reason = ""
    issue.dismissed_by = ""
    return True


def recount(stats: Stats, issues: list[Issue]) -> None:
    """Лічильники вердикту — лише за місцями, які ще на екрані.

    Скільки слів еталона знайдено, не змінюється: закритий рядок не робить слово знайденим.
    """
    active = [issue for issue in issues if not issue.dismissed]
    stats.critical = sum(1 for issue in active if issue.severity == "critical")
    stats.warning = sum(1 for issue in active if issue.severity == "warning")
    stats.info = sum(1 for issue in active if issue.severity == "info")
    stats.bold_bad = sum(1 for issue in active if issue.kind == "bold")
    stats.review = sum(1 for issue in active if issue.kind == "review")
    stats.number_bad = sum(1 for issue in active if issue.kind == "number")
    stats.unread = sum(1 for issue in active if issue.kind == "unread")

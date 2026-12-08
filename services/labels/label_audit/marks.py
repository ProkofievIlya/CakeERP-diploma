"""Колір позначки на макеті: брак тексту, жирний шрифт, місце для очей."""

from __future__ import annotations

from label_audit.models import Issue


def issue_tone(issue: Issue) -> str:
    """bad — чуже слово чи число; bold — накреслення; check — дивитися очима."""
    if issue.kind == "bold":
        return "bold"
    if issue.kind in {"extra", "review"} or issue.severity in {"warning", "info"}:
        return "check"
    return "bad"

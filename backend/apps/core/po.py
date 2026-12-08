"""Переклади бекенду без інструментів GNU gettext (використовує `manage.py translations`).

Вихідні рядки в коді — українською (`_("...")` = gettext, `_l("...")` = gettext_lazy). Англійська — у
locale/en/LC_MESSAGES/django.po; Django читає скомпільований django.mo поруч.
"""

from __future__ import annotations

import ast
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
PO = ROOT / "locale" / "en" / "LC_MESSAGES" / "django.po"
MO = PO.with_suffix(".mo")
FUNCS = {"_", "_l", "gettext", "gettext_lazy"}
TEMPLATE_TRANSLATE = re.compile(r"""\{%\s*(?:translate|trans)\s+(["'])(.+?)\1\s*%\}""")
HEADER = "Content-Type: text/plain; charset=UTF-8\\nLanguage: en\\n"


def extract_ids(root: Path = ROOT / "apps") -> list[str]:
    ids: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        if "migrations" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in FUNCS
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                ids.add(node.args[0].value)
    # Django templates: {% translate "..." %} (one literal string, no blocktranslate in this project)
    for path in sorted(root.rglob("templates/**/*")):
        if path.suffix in {".html", ".txt"}:
            ids.update(m.group(2) for m in TEMPLATE_TRANSLATE.finditer(path.read_text(encoding="utf-8")))
    return sorted(ids)


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _unquote(s: str) -> str:
    return str(ast.literal_eval(s))


def read_po(path: Path = PO) -> dict[str, str]:
    entries: dict[str, str] = {}
    if not path.exists():
        return entries
    msgid = msgstr = None
    cur = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("msgid "):
            if msgid is not None:
                entries[msgid] = msgstr or ""
            msgid, msgstr, cur = _unquote(line[6:]), "", "id"
        elif line.startswith("msgstr "):
            msgstr, cur = _unquote(line[7:]), "str"
        elif line.startswith('"') and cur:
            if cur == "id":
                msgid = (msgid or "") + _unquote(line)
            else:
                msgstr = (msgstr or "") + _unquote(line)
    if msgid is not None:
        entries[msgid] = msgstr or ""
    entries.pop("", None)
    return entries


def write_po(entries: dict[str, str], path: Path = PO) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out = ['msgid ""', f'msgstr "{HEADER}"', ""]
    for k in sorted(entries):
        out += [f"msgid {_quote(k)}", f"msgstr {_quote(entries[k])}", ""]
    path.write_text("\n".join(out), encoding="utf-8")


def mo_bytes(entries: dict[str, str]) -> bytes:
    """Формат GNU .mo (та сама структура, що в Tools/i18n/msgfmt.py з CPython)."""
    items = sorted({"": HEADER.replace("\\n", "\n"), **{k: v for k, v in entries.items() if v}}.items())
    ids = b"".join(k.encode() + b"\0" for k, _ in items)
    strs = b"".join(v.encode() + b"\0" for _, v in items)
    n = len(items)
    koffsets, voffsets, ko, vo = [], [], 0, 0
    for k, v in items:
        koffsets += [len(k.encode()), ko]
        voffsets += [len(v.encode()), vo]
        ko += len(k.encode()) + 1
        vo += len(v.encode()) + 1
    keystart = 7 * 4 + 16 * n
    valuestart = keystart + len(ids)
    koffsets = [x + keystart if i % 2 else x for i, x in enumerate(koffsets)]
    voffsets = [x + valuestart if i % 2 else x for i, x in enumerate(voffsets)]
    header = struct.pack("Iiiiiii", 0x950412DE, 0, n, 7 * 4, 7 * 4 + n * 8, 0, 0)
    return header + struct.pack(f"{2 * n}i", *koffsets) + struct.pack(f"{2 * n}i", *voffsets) + ids + strs


def problems() -> list[str]:
    """Неперекладені рядки й застарілий django.mo (для `translations check` і тестів)."""
    entries = read_po()
    errs = [f"немає перекладу: {k}" for k in extract_ids() if not entries.get(k)]
    if not MO.exists() or MO.read_bytes() != mo_bytes(entries):
        errs.append("django.mo застарів: виконайте python manage.py translations compile")
    return errs

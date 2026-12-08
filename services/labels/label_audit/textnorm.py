"""Нормалізація й порівняння слів етикетки.

Нормальна форма потрібна лише, щоб знайти ту саму фразу на макеті.
Після цього порівнюється буквальне написання: регістр, знаки й цифри.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

# Латинські літери, які в друці мають вигляд кирилиці.
_HOMOGLYPHS = str.maketrans(
    {
        "a": "а",
        "e": "е",
        "o": "о",
        "p": "р",
        "c": "с",
        "y": "у",
        "x": "х",
        "k": "к",
        "m": "м",
        "t": "т",
        "b": "в",
        "h": "н",
        # латинська i й українська і
        "i": "і",
    }
)

# Зірочка на краю слова — позначка виноски у Word, не інше слово.
_EDGE = ".,;:()[]{}<>«»\"“”„`!?…|\\/*"
_APOSTROPHES = re.compile(r"['`’ʼ′‛ʻ]")
_DASHES = re.compile(r"[‐‑‒–—―−]")
_SPACES = re.compile(r"\s+")
_DECIMAL_DOT = re.compile(r"(?<=\d)\.(?=\d)")
_DIGITS = re.compile(r"\d+(?:[.,]\d+)?")
_SIGN = re.compile(r"\d+\s*([±+\-−–—*xх×])\s*\d+")

# Підміни, які майже завжди дає OCR, а не друкар.
_SAFE_PAIRS = {
    frozenset({"і", "!"}),
    frozenset({"і", "|"}),
    frozenset({"і", "l"}),
    frozenset({"ї", "!"}),
    frozenset({"°", "0"}),
    frozenset({"°", "o"}),
    frozenset({"°", "о"}),
}

# Схожі, але смислорозрізнювальні для української. Мовчки не приймаємо.
_REVIEW_PAIRS = {
    frozenset({"е", "є"}),
    frozenset({"г", "ґ"}),
    frozenset({"и", "і"}),
    frozenset({"и", "й"}),
    frozenset({"і", "ї"}),
    frozenset({"ь", "ъ"}),
    frozenset({"±", "+"}),
    frozenset({"±", "-"}),
    frozenset({"±", "*"}),
    frozenset({"±", "x"}),
    frozenset({"±", "х"}),
}


def _fold_phone_hyphens(text: str) -> str:
    """099-505-46-28 і 0995054628 — один номер. Діапазон 10-12 не склеюємо."""

    def repl(match: re.Match[str]) -> str:
        parts = match.group(0).split("-")
        digits = "".join(parts)
        if len(parts) >= 3 and all(1 <= len(part) <= 4 for part in parts) and 10 <= len(digits) <= 14:
            return digits
        return match.group(0)

    return re.sub(r"\d+(?:-\d+)+", repl, text)


def normalize_token(text: str) -> str:
    """Форма слова для зіставлення. Порожній рядок — токен не несе тексту."""
    s = text.replace("\u00ad", "").replace("\u200b", "").replace("\xa0", "")
    s = s.casefold()
    s = s.translate(_HOMOGLYPHS)
    s = _APOSTROPHES.sub("", s)
    s = _DASHES.sub("-", s)
    s = _fold_phone_hyphens(s)
    s = s.replace("º", "°").replace("˚", "°")
    s = _DECIMAL_DOT.sub(",", s)
    s = _SPACES.sub("", s)
    s = s.strip(_EDGE)
    # Код партії «З-L»: кирилична З перед дефісом — це цифра 3.
    s = re.sub(r"з(?=-)", "3", s)
    s = re.sub(r"^[з3][\-][l1і]$", "3-l", s)
    return s


def canonical_numbers(text: str) -> list[str]:
    """Числа в порядку появи. Десятковий роздільник — кома.

    Кирилична «З» перед дефісом — код, який на макеті має вигляд 3.
    """
    # «З-L» і прочитане як «3-1» — код партії, а не два числа.
    folded = re.sub(
        r"(?i)(?<![0-9])[з3]\s*-\s*[l1і](?![0-9a-zа-яіїєґ])",
        "3-l",
        text,
    )
    folded = re.sub(r"[Зз](?=\s*-)", "3", folded)
    found = _DIGITS.findall(folded.replace(" ", ""))
    return [item.replace(".", ",") for item in found]


def sign_skeleton(text: str) -> list[str]:
    """Знаки між числами: ±, +, −. Зірочка лишається зірочкою."""
    out = []
    for sign in _SIGN.findall(text):
        if sign in {"−", "–", "—"}:
            sign = "-"
        if sign in {"х", "×"}:
            sign = "x"
        out.append(sign)
    return out


@dataclass(frozen=True)
class DiffVerdict:
    """equal — можна прийняти; safe — типова помилка OCR; review — дивитися очима;
    number — розійшлися цифри чи знак ±; different — інший текст.
    """

    kind: str
    similarity: float


def _levenshtein_ops(a: str, b: str) -> list[tuple[str, str, str]]:
    """Операції перетворення a на b: equal / sub / ins / del."""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i
    for j in range(1, m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[i][j] = min(
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + cost,
            )
    ops: list[tuple[str, str, str]] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and a[i - 1] == b[j - 1] and dp[i][j] == dp[i - 1][j - 1]:
            ops.append(("equal", a[i - 1], b[j - 1]))
            i, j = i - 1, j - 1
        elif i > 0 and j > 0 and dp[i][j] == dp[i - 1][j - 1] + 1:
            ops.append(("sub", a[i - 1], b[j - 1]))
            i, j = i - 1, j - 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            ops.append(("del", a[i - 1], ""))
            i -= 1
        else:
            ops.append(("ins", "", b[j - 1]))
            j -= 1
    ops.reverse()
    return ops


def similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    ops = _levenshtein_ops(a, b)
    changes = sum(1 for op, _, _ in ops if op != "equal")
    return 1.0 - changes / max(len(a), len(b))


def _alpha_context(a: str, b: str) -> bool:
    letters = sum(ch.isalpha() for ch in a + b)
    digits = sum(ch.isdigit() for ch in a + b)
    return letters >= digits


def _pair_safe(left: str, right: str, alpha: bool) -> str:
    """safe / review / no."""
    if left == right:
        return "safe"
    pair = frozenset({left, right})
    if pair in _SAFE_PAIRS:
        return "safe"
    if alpha and pair in {
        frozenset({"0", "о"}),
        frozenset({"0", "o"}),
        frozenset({"1", "і"}),
        frozenset({"1", "l"}),
        frozenset({"3", "з"}),
    }:
        return "safe"
    if pair in _REVIEW_PAIRS:
        return "review"
    return "no"


_PERCENT = re.compile(r"(.*\d)%(.*)")
_PERCENT_READS = ("96", "76", "26", "79", "9б", "0/0", "%о")


def compare_tokens(expected_norm: str, actual_norm: str) -> DiffVerdict:
    """Клас розбіжності двох уже нормалізованих слів."""
    if expected_norm == actual_norm:
        return DiffVerdict("equal", 1.0)
    if not expected_norm or not actual_norm:
        return DiffVerdict("different", 0.0)
    # Одиниця «г / g» на дрібній таблиці часто читається як 6 чи 9.
    if expected_norm in {"g", "г", "гр"} and actual_norm in {"6", "9", "0", "b"}:
        return DiffVerdict("review", 0.4)
    if actual_norm in {"g", "г"} and expected_norm in {"6", "9"}:
        return DiffVerdict("review", 0.4)

    # Знак «%» дрібним кегелем OCR читає як «96», «76», «26»: «(9,5%)» → «(9,596)». Це помилка читання,
    # а не інше число: показуємо як «подивитись», не як критичну розбіжність.
    percent = _PERCENT.fullmatch(expected_norm)
    if percent and actual_norm in {percent[1] + glyph + percent[2] for glyph in _PERCENT_READS}:
        return DiffVerdict("review", similarity(expected_norm, actual_norm))

    exp_nums = canonical_numbers(expected_norm)
    act_nums = canonical_numbers(actual_norm)
    if exp_nums != act_nums and (exp_nums or act_nums):
        return DiffVerdict("number", similarity(expected_norm, actual_norm))

    exp_signs = sign_skeleton(expected_norm)
    act_signs = sign_skeleton(actual_norm)
    if exp_signs != act_signs:
        return DiffVerdict("number", similarity(expected_norm, actual_norm))

    ops = _levenshtein_ops(expected_norm, actual_norm)
    alpha = _alpha_context(expected_norm, actual_norm)
    classes = []
    for kind, left, right in ops:
        if kind == "equal":
            continue
        if kind == "sub":
            classes.append(_pair_safe(left, right, alpha))
        else:
            # Зайва чи пропущена «безпечна» графема OCR: ! | '
            ch = left or right
            if ch in {"!", "|", "'", "`"}:
                classes.append("safe")
            elif ch in {"±", "+", "-"}:
                classes.append("review")
            else:
                classes.append("no")

    sim = similarity(expected_norm, actual_norm)
    if not classes:
        return DiffVerdict("equal", 1.0)
    if any(item == "no" for item in classes):
        # Одна чужа літера в довгому слові частіше помилка читання, ніж інше слово.
        longest = max(len(expected_norm), len(actual_norm))
        if len(classes) == 1 and longest >= 5 and sim >= 0.75:
            return DiffVerdict("review", sim)
        if sim >= 0.84:
            return DiffVerdict("review", sim)
        return DiffVerdict("different", sim)
    if any(item == "review" for item in classes):
        return DiffVerdict("review", sim)

    # Лише типові підміни OCR.
    longest = max(len(expected_norm), len(actual_norm))
    if longest <= 2:
        return DiffVerdict("review", sim)
    if longest <= 4 and len(classes) > 1:
        return DiffVerdict("review", sim)
    if len(classes) <= 2:
        return DiffVerdict("safe", sim)
    return DiffVerdict("review", sim)


def meaningful_text(text: str) -> bool:
    return bool(re.search(r"[0-9A-Za-zА-Яа-яІіЇїЄєҐґ]", text))


# Ті самі схожі літери, але зі збереженням регістру: «B» і «В» у друці не розрізнити.
_HOMOGLYPHS_CASE = str.maketrans(
    {
        "a": "а",
        "A": "А",
        "e": "е",
        "E": "Е",
        "o": "о",
        "O": "О",
        "p": "р",
        "P": "Р",
        "c": "с",
        "C": "С",
        "y": "у",
        "Y": "У",
        "x": "х",
        "X": "Х",
        "k": "к",
        "K": "К",
        "m": "м",
        "M": "М",
        "t": "т",
        "T": "Т",
        "b": "в",
        "B": "В",
        "h": "н",
        "H": "Н",
        "i": "і",
        "I": "І",
    }
)


def literal_form(text: str) -> str:
    """Написання без пробілів і переносів. Регістр і знаки зберігаються."""
    s = text.replace("\u00ad", "").replace("\u200b", "").replace("\xa0", " ")
    s = _APOSTROPHES.sub("'", s)
    s = _DASHES.sub("-", s)
    s = _fold_phone_hyphens(s)
    s = s.replace("º", "°").replace("˚", "°")
    s = s.translate(_HOMOGLYPHS_CASE)
    s = re.sub(r"\s+", "", s)
    return s


def literal_kind(expected: str, actual: str) -> str:
    """equal, case, syntax або text.

    case — ті самі літери, інший регістр.
    syntax — ті самі літери й цифри, інші знаки.
    text — інше слово.
    """
    left = literal_form(expected)
    right = literal_form(actual)
    if left == right:
        return "equal"
    if left.casefold() == right.casefold():
        return "case"

    def core(value: str) -> str:
        return re.sub(r"[^0-9a-zа-яіїєґ]", "", value.casefold())

    if core(left) and core(left) == core(right):
        return "syntax"
    return "text"


def diff_html(expected: str, actual: str) -> tuple[str, str]:
    """Два рядки, у яких розбіжні символи позначено червоним."""
    if actual in {"", "—"}:
        return (
            f'<span class="bad">{html.escape(expected)}</span>',
            '<span class="bad">—</span>',
        )
    ops = _levenshtein_ops(expected, actual)
    left: list[str] = []
    right: list[str] = []
    for kind, src, dst in ops:
        if kind == "equal":
            left.append(html.escape(src))
            right.append(html.escape(dst))
        elif kind == "sub":
            left.append(f'<span class="bad">{html.escape(src)}</span>')
            right.append(f'<span class="bad">{html.escape(dst)}</span>')
        elif kind == "del":
            left.append(f'<span class="bad">{html.escape(src)}</span>')
        else:
            right.append(f'<span class="bad">{html.escape(dst)}</span>')
    return "".join(left), "".join(right)

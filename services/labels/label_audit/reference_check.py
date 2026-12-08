"""Перевірка самого еталона до звірки: алергени без виділення і типові друкарські помилки.

Без словника (офлайн): ловить те, що помітно за формою тексту.
• алерген у складі не виділено ні жирним, ні ВЕЛИКИМИ (вимога маркування алергенів);
• слово змішує кирилицю й латиницю («мoлоко» з латинською o — пошук і звірка його не знайдуть);
• російські літери ы, э, ё, ъ в українському тексті;
• одне слово двічі підряд («цукор цукор»);
• незвичний E-код (поза E100–E1599);
• можлива описка: слово на одну літеру основи відрізняється від частого слова словника
  («лецетин» → «лецитин»). Закінчення не порівнюються: «олія» й «олії» — не описка.
Усе це — підказки «подивитись», рішення за технологом.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from label_audit.models import ReferenceDoc

# Основи слів-алергенів (Регламент ЄС 1169/2011, додаток II; закон України про маркування).
# Похідні («молочна сироватка», «яєчний порошок», «соєвий лецитин») — теж алергени.
ALLERGEN_STEMS = (
    "молок", "молоч", "вершк", "вершков", "лактоз", "казеїн", "сироватк", "кефір", "сметан", "йогурт",
    "масло вершков", "сир ", "сирн",
    "яйц", "яєч", "яєць",
    "пшениц", "пшенич", "жит", "ячмін", "ячмен", "овес", "вівс", "глютен", "спельт", "камут",
    "со", "соєв", "соя",
    "арахіс", "горіх", "мигдал", "фундук", "волоськ", "кеш'ю", "кешью", "фісташ", "пекан",
    "макадамі", "бразильськ",
    "кунжут", "гірчиц", "селер", "люпин",
    "риб", "ракоподіб", "креветк", "краб", "молюск", "мідії",
    "сульфіт", "діоксид сірки", "сірчист", "метабісульфіт",
)
# Слова, що схожі на алергени за основою, але ними не є.
_NOT_ALLERGEN = {
    "сода", "соди", "содою", "сорбат", "сорбінова", "сорбіт", "сорбіту", "сорбітол", "сонячн", "соняшникова",
    "соняшникової", "соняшникового", "сольовий", "сосна", "соус", "соусу", "сочевиця", "сорт",
    "житт", "житло", "сирена", "сироп", "сиропу", "сиропом", "рибофлавін", "рибофлавіну",
    "вершина", "мігдал", "молочнокисл",
}
# Абзаци складу: тут алергени мають бути виділені.
_COMPOSITION = re.compile(r"склад|містить|може\s+містити|сліди|інгредієнт", re.IGNORECASE)

_CYR = re.compile(r"[А-Яа-яІіЇїЄєҐґЁё]")
_LAT = re.compile(r"[A-Za-z]")
_RUSSIAN = re.compile(r"[ЫыЭэЁёЪъ]")
_ECODE = re.compile(r"(?<![\w])[EЕ][\s-]?(\d{3,4})([a-zа-яі]?)(?![\d])", re.IGNORECASE)


@dataclass
class RefFinding:
    kind: str  # allergen | mixed | russian | repeat | ecode | typo
    text: str
    message: str
    paragraph: int


def _is_allergen(word: str) -> bool:
    low = word.casefold().strip("«»\"'()[],.;:!?")
    low = low.replace("’", "'").replace("`", "'")
    if len(low) < 3 or any(low.startswith(stop) for stop in _NOT_ALLERGEN):
        return False
    if low in {"сої", "соя", "сою", "соєю"}:
        return True
    for stem in ALLERGEN_STEMS:
        stem = stem.strip()
        if stem in {"со", "сир"}:
            continue  # лише точні форми вище або «сирн…»
        if low.startswith(stem):
            return True
    return low in {"сир", "сиру", "сиром"}


_UK_LETTERS = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя'"
_LEXICON: dict[str, int] | None = None


def lexicon() -> dict[str, int]:
    """Словник частот: вбудований (glossary/uk_words.txt) і свій технолога (%LOCALAPPDATA%\\LabelAudit)."""
    global _LEXICON
    if _LEXICON is not None:
        return _LEXICON
    from label_audit.paths import package_file
    from label_audit.prefs import app_home

    words: dict[str, int] = {}
    for path in (package_file("glossary/uk_words.txt"), str(app_home() / "uk_words.txt")):
        try:
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    if not line.strip() or line.startswith("#"):
                        continue
                    word, _tab, count = line.strip().partition("\t")
                    words[word.casefold()] = max(words.get(word.casefold(), 0), int(count) if count.isdigit() else 10)
        except OSError:
            continue
    _LEXICON = words
    return words


def typo_suggestion(word: str) -> str | None:
    """Частіше слово словника, від якого word відрізняється на одну літеру в основі."""
    low = word.casefold().replace("’", "'")
    if len(low) < 5 or not re.fullmatch(r"[а-яіїєґ']+", low):
        return None
    words = lexicon()
    own = words.get(low, 0)
    stem_end = len(low) - 2  # останні дві літери — закінчення, їх не чіпаємо
    best, best_count = None, 0
    candidates: set[str] = set()
    for position in range(stem_end):
        head, tail = low[:position], low[position + 1:]
        candidates.add(head + tail)  # зайва літера
        for letter in _UK_LETTERS:
            candidates.add(head + letter + tail)  # не та літера
            candidates.add(low[:position] + letter + low[position:])  # пропущена літера
    candidates.discard(low)
    for candidate in candidates:
        count = words.get(candidate, 0)
        if count > best_count:
            best, best_count = candidate, count
    if best is not None and best_count >= 5 and best_count >= 5 * max(1, own):
        return best
    return None


def _allergen_excused(tokens, index: int) -> bool:
    """Слово-алерген, яке не треба виділяти окремо.

    • назва в лапках: ароматизатор «Вершковий», глазур «Молоко»;
    • «молочна кислота» — регулятор кислотності, не молоко;
    • уточнення поруч із виділеним алергеном: «сироватка МОЛОЧНА», «ЯЙЦЕ куряче (меланж)».
    """
    token = tokens[index]
    if _inside_quotes(tokens, index):
        return True
    low = token.text.casefold()
    after = [tokens[i].text.casefold() for i in range(index + 1, min(len(tokens), index + 4))]
    before = [tokens[i].text.casefold() for i in range(max(0, index - 3), index)]
    # «молочна кислота», «ефіри молочної та жирних кислот», «молочно кислих організмів».
    if low.startswith("молочн") and any(word.startswith("кисл") for word in after + before):
        return True
    # Назви ароматизаторів: «ароматизатори (вершковий, ванільний)».
    if any(word.lstrip("(").startswith("ароматизатор") for word in before):
        return True
    # Сусід у тому самому інгредієнті (без коми між ними) — уже виділений алерген.
    near = []
    if index > 0 and not tokens[index - 1].text.endswith((",", ";", ".")):
        near.append(tokens[index - 1])
    if index + 1 < len(tokens) and not token.text.endswith((",", ";", ".")):
        near.append(tokens[index + 1])
    return any(_is_allergen(n.text) and _highlighted(n) for n in near)


def _inside_quotes(tokens, index: int) -> bool:
    """Слово всередині «…» — це назва (глазур «Молоко», наповнювач «Пряжене молоко»)."""
    depth = 0
    for position, token in enumerate(tokens):
        opens, closes = token.text.count("«"), token.text.count("»")
        if position == index:
            return depth > 0 or opens > 0 or closes > 0
        depth = max(0, depth + opens - closes)
    return False


def _highlighted(token) -> bool:
    letters = [ch for ch in token.text if ch.isalpha()]
    return bool(token.bold) or (len(letters) >= 2 and all(ch.isupper() for ch in letters))


def check_reference(document: ReferenceDoc) -> list[RefFinding]:
    findings: list[RefFinding] = []
    ukrainian = sum(1 for token in document.tokens if re.search(r"[іїєґІЇЄҐ]", token.text)) >= 3
    any_caps_allergen = any(_is_allergen(t.text) and _highlighted(t) for t in document.tokens)
    check_allergens = document.has_bold or any_caps_allergen

    for paragraph in document.paragraphs:
        text = paragraph.text
        tokens = paragraph.tokens
        if check_allergens and _COMPOSITION.search(text):
            seen: set[str] = set()
            for index, token in enumerate(tokens):
                if _is_allergen(token.text) and not _highlighted(token) and not _allergen_excused(tokens, index):
                    word = token.text.strip("«»\"'()[],.;:!?")
                    if word.casefold() in seen:
                        continue
                    seen.add(word.casefold())
                    findings.append(
                        RefFinding(
                            "allergen",
                            word,
                            f"Алерген «{word}» у складі не виділено ні жирним, ні ВЕЛИКИМИ літерами.",
                            paragraph.index,
                        )
                    )
        for token in tokens:
            # Суцільний шматок букв: «г(g)» — це два шматки, а «мoлоко» з латинською o — один.
            runs = re.findall(r"[^\W\d_]+", token.text)
            mixed = [run for run in runs if _CYR.search(run) and _LAT.search(run)]
            if mixed:
                latin = "".join(sorted(set(_LAT.findall("".join(mixed)))))
                findings.append(
                    RefFinding(
                        "mixed",
                        token.text,
                        f"Слово «{token.text}» змішує кирилицю й латиницю (латинські: {latin}). "
                        "Звірка й пошук його не впізнають.",
                        paragraph.index,
                    )
                )
            if ukrainian and _RUSSIAN.search(token.text):
                findings.append(
                    RefFinding(
                        "russian",
                        token.text,
                        f"Російська літера в українському тексті: «{token.text}».",
                        paragraph.index,
                    )
                )
        for first, second in zip(tokens, tokens[1:]):
            if (
                first.norm == second.norm
                and sum(ch.isalpha() for ch in first.norm) >= 3
                and _CYR.search(first.text)
                and not first.text.isupper()  # «MILK MILK», «ТОРТ ТОРТ» — назва, бренд
                and not first.text.endswith((",", ";", ":", "."))
            ):
                findings.append(
                    RefFinding("repeat", f"{first.text} {second.text}", f"Слово двічі підряд: «{first.text} {second.text}».", paragraph.index)
                )
        reported: set[str] = set()
        for token in tokens:
            for word in re.findall(r"[А-Яа-яІіЇїЄєҐґ'’]+", token.text):
                if word.isupper() and len(word) > 1:
                    continue  # АРАХІСУ, назви ВЕЛИКИМИ — словник їх не знає в усіх формах
                suggestion = typo_suggestion(word)
                if suggestion and word.casefold() not in reported:
                    reported.add(word.casefold())
                    findings.append(
                        RefFinding("typo", word, f"Можлива описка: «{word}» — може, «{suggestion}»?", paragraph.index)
                    )
        for match in _ECODE.finditer(text):
            number = int(match.group(1))
            if not 100 <= number <= 1599:
                findings.append(
                    RefFinding("ecode", match.group(0), f"Незвичний харчовий код «{match.group(0)}» (буває E100–E1599).", paragraph.index)
                )
    return findings


def summary(findings: list[RefFinding]) -> str:
    if not findings:
        return "Еталон перевірено: алергени виділено, явних друкарських помилок не знайдено."
    names = {
        "allergen": "алерген без виділення",
        "mixed": "латиниця в слові",
        "russian": "російська літера",
        "repeat": "слово двічі",
        "ecode": "E-код",
        "typo": "можлива описка",
    }
    counts: dict[str, int] = {}
    for item in findings:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    parts = [f"{names.get(kind, kind)}: {count}" for kind, count in counts.items()]
    return "Підказки щодо еталона — " + ", ".join(parts) + "."

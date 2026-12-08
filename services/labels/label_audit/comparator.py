"""Звірка прочитаного макета з еталоном."""

from __future__ import annotations

import re
import statistics
from difflib import SequenceMatcher

from label_audit.boldness import analyze_bold, bold_issues
from label_audit.models import (
    AuditOptions,
    AuditResult,
    Issue,
    OcrBlock,
    OcrWord,
    Paragraph,
    ReferenceDoc,
    RefToken,
    Stats,
)
from label_audit.ocr_engine import reread_word
from label_audit.textnorm import (
    canonical_numbers,
    compare_tokens,
    literal_form,
    literal_kind,
    meaningful_text,
    normalize_token,
    similarity,
)

_MAX_REREAD = 160


def compare(
    reference: ReferenceDoc,
    blocks: list[OcrBlock],
    image,
    options: AuditOptions,
) -> tuple[list[Issue], Stats, list[str]]:
    notes = list(reference.warnings)
    for paragraph in reference.paragraphs:
        paragraph.tokens = _explode_ref(paragraph.tokens)
    for block in blocks:
        block.words = _merge_ecodes(_explode_ocr(_join_wrapped_hyphens(block.words)))

    _hide_duplicate_reads(blocks)
    issues: list[Issue] = []
    matched = 0
    missing = 0
    reread_budget = _MAX_REREAD if options.reread else 0

    order = sorted(reference.paragraphs, key=lambda item: len(item.tokens), reverse=True)

    for paragraph in order:
        span = _best_span(paragraph, blocks)
        threshold = _min_score(len(paragraph.tokens))
        if span is None or span[0] < threshold:
            missing += len(paragraph.tokens)
            issues.append(_missing_paragraph(paragraph))
            continue
        _score, words, opcodes = span
        paragraph_matched, paragraph_missing, paragraph_issues, reread_budget = _issues_from_opcodes(
            paragraph,
            words,
            opcodes,
            image,
            options,
            reread_budget,
        )
        matched += paragraph_matched
        missing += paragraph_missing
        issues.extend(paragraph_issues)

    if options.include_extras:
        issues.extend(_extra_issues(blocks, {token.norm for token in reference.tokens}))

    bold_reliable = False
    if options.check_bold and reference.has_bold:
        model = analyze_bold([word for block in blocks for word in block.words])
        issues.extend(bold_issues(model))
        bold_ok = model.ok
        bold_bad = len(model.findings)
        bold_reliable = model.reliable
        if not model.reliable:
            notes.append("Жирний шрифт на цьому макеті ні з чим порівняти: немає рядка, де поруч є і жирні, і звичайні слова.")
    else:
        bold_ok = 0
        bold_bad = 0
        if options.check_bold and not reference.has_bold:
            notes.append("В еталоні немає жирного накреслення, перевірку виділення не виконано.")

    issues.extend(_missing_numbers(reference, blocks, issues))
    _soften_numbers_already_seen(issues, blocks)
    _drop_duplicate_messages(issues)
    issues = _collapse_reviews(issues)
    issues = _present_paragraphs(issues, blocks, reference)
    _soften_ocr_number_confusions(issues)

    _soften_scanned_reference(issues, reference)

    words = [word for block in blocks for word in block.words]
    confs = [word.conf for word in words]
    stats = Stats(
        ref_tokens=len(reference.tokens),
        matched_tokens=matched,
        bold_ok=bold_ok,
        bold_bad=bold_bad,
        missing_words=missing,
        extra_words=sum(1 for word in words if not word.consumed and _keep_extra(word)),
        number_bad=sum(1 for issue in issues if issue.kind == "number"),
        review=sum(1 for issue in issues if issue.kind == "review"),
        ocr_words=len(words),
        mean_conf=(statistics.mean(confs) if confs else 0.0),
        bold_reliable=bold_reliable,
    )
    for issue in issues:
        if issue.severity == "critical":
            stats.critical += 1
        elif issue.severity == "warning":
            stats.warning += 1
            if issue.kind == "unread":
                stats.unread += 1
        else:
            stats.info += 1
    return issues, stats, notes


def _best_span(paragraph: Paragraph, blocks: list[OcrBlock]):
    best = None
    ref_norms = [token.norm for token in paragraph.tokens]
    anchor = _anchor_index(paragraph.tokens)
    candidates: list[list[OcrWord]] = []
    for block in blocks:
        if not block.words:
            continue
        free = sum(1 for word in block.words if not word.consumed and word.norm)
        # Поле, де вже майже все розібране, ще може містити короткий абзац цілком.
        if free < max(1, len(paragraph.tokens) // 2):
            continue
        candidates.append(block.words)
    candidates.extend(_column_readings(blocks))
    for words in candidates:
        span = _search_block(paragraph.tokens, ref_norms, anchor, words)
        if span is None:
            continue
        score = span[0]
        if best is None or score > best[0]:
            best = span
    return best


def _anchor_index(tokens) -> int:
    ranked = sorted(range(len(tokens)), key=lambda i: len(tokens[i].norm), reverse=True)
    for index in ranked:
        if len(tokens[index].norm) >= 6:
            return index
    return ranked[0]


# Літери, які Tesseract плутає. Потрібні лише, щоб ЗНАЙТИ абзац, а не щоб пробачити помилку.
_FOLD = str.maketrans(
    {
        "и": "і",
        "ы": "і",
        "ї": "і",
        "є": "е",
        "ё": "е",
        "ґ": "г",
        "щ": "ш",
        "ъ": "ь",
    }
)


def _fold_norm(norm: str) -> str:
    return norm.translate(_FOLD)


def _search_block(tokens, ref_norms, anchor: int, words: list[OcrWord]):
    """Шукає абзац навіть тоді, коли частину слів прочитано з помилкою.

    Вікно будується за схожими словами. Саму розбіжність потім не пробачено:
    інше число лишається помилкою, схожа літера — позначкою «подивитись».
    """
    del tokens, anchor
    usable = [word for word in words if word.norm and not word.consumed]
    if not usable or not ref_norms:
        return None
    fold_hit = _fold_window(ref_norms, usable)
    soft_hit = _soft_window(ref_norms, usable)
    best = None
    for recall, start, end, long_hits in (fold_hit, soft_hit):
        if end <= start or recall <= 0:
            continue
        # Мало довгих слів — абзац легко «знайти» випадково. Але повний збіг підряд — не випадковість.
        if recall < 0.9 and len(ref_norms) >= 12 and long_hits < 4:
            continue
        if recall < 0.9 and len(ref_norms) >= 6 and long_hits < 2:
            continue
        if best is None or recall > best[0]:
            best = (recall, start, end)
    if best is None:
        return None
    recall, start, end = best
    # Край вікна — це часто саме те слово, яке прочитане інакше. Беремо кілька слів довкола.
    start = max(0, start - 4)
    end = min(len(usable), end + 4)
    window = usable[start:end]
    if not window:
        return None
    return (recall, window, None)


def _densest_span(blocks, ref_len: int) -> tuple[int, int, int]:
    """Найщільніша ділянка збігів, без розтягування на весь макет."""
    if ref_len < 15:
        limit = ref_len + 5
    else:
        limit = ref_len * 2 + 12
    best: tuple[int, int, int] | None = None
    for index, origin in enumerate(blocks):
        matched = 0
        end = origin.b + origin.size
        for block in blocks[index:]:
            if block.b > origin.b + limit:
                break
            matched += block.size
            end = block.b + block.size
        if best is None or matched > best[0]:
            best = (matched, origin.b, end)
    assert best is not None
    return best


def _fold_window(ref_norms: list[str], words: list[OcrWord]):
    ref_fold = [_fold_norm(norm) for norm in ref_norms]
    ocr_fold = [_fold_norm(word.norm) for word in words]
    matcher = SequenceMatcher(None, ref_fold, ocr_fold, autojunk=False)
    alive = [block for block in matcher.get_matching_blocks() if block.size > 0]
    if not alive:
        return (0.0, 0, 0, 0)
    matched, start, end = _densest_span(alive, len(ref_norms))
    long_hits = 0
    for block in alive:
        if block.b >= end or block.b + block.size <= start:
            continue
        for offset in range(block.size):
            if not start <= block.b + offset < end:
                continue
            if block.a + offset < len(ref_norms) and len(ref_norms[block.a + offset]) >= 5:
                long_hits += 1
    return (matched / len(ref_norms), start, end, long_hits)


def _soft_window(ref_norms: list[str], words: list[OcrWord]):
    """Іде еталоном і бере найближче схоже слово, а не лише точну копію."""
    cursor = 0
    hits = 0
    long_hits = 0
    start = None
    end = 0
    for norm in ref_norms:
        found = _next_hit(norm, words, cursor)
        if found is None:
            continue
        hits += 1
        if len(norm) >= 5:
            long_hits += 1
        if start is None:
            start = found
        end = found + 1
        cursor = found + 1
    if start is None:
        return (0.0, 0, 0, 0)
    return (hits / len(ref_norms), start, end, long_hits)


def _next_hit(norm: str, words: list[OcrWord], cursor: int) -> int | None:
    limit = min(len(words), cursor + (18 if len(norm) >= 4 else 6))
    folded = _fold_norm(norm)
    for index in range(cursor, limit):
        other = words[index].norm
        if other == norm or _fold_norm(other) == folded:
            return index
        if len(norm) >= 4 and similarity(norm, other) >= 0.62:
            return index
    return None


def _align_tokens(refs: list[RefToken], words: list[OcrWord]) -> list[tuple[RefToken | None, OcrWord | None]]:
    """Пари «слово еталона — слово макета». Чуже слово силою не приклеюється."""
    rows = len(refs)
    cols = len(words)
    if rows == 0:
        return [(None, word) for word in words]
    if cols == 0:
        return [(ref, None) for ref in refs]
    delete_cost = 1.0
    insert_cost = 1.0
    score = [[0.0] * (cols + 1) for _ in range(rows + 1)]
    step = [[""] * (cols + 1) for _ in range(rows + 1)]
    for i in range(1, rows + 1):
        score[i][0] = i * delete_cost
        step[i][0] = "del"
    for j in range(1, cols + 1):
        score[0][j] = j * insert_cost
        step[0][j] = "ins"
    for i in range(1, rows + 1):
        for j in range(1, cols + 1):
            pair = score[i - 1][j - 1] + _pair_cost(refs[i - 1], words[j - 1])
            delete = score[i - 1][j] + delete_cost
            insert = score[i][j - 1] + insert_cost
            best = pair
            kind = "pair"
            if delete < best:
                best = delete
                kind = "del"
            if insert < best:
                best = insert
                kind = "ins"
            score[i][j] = best
            step[i][j] = kind
    pairs: list[tuple[RefToken | None, OcrWord | None]] = []
    i, j = rows, cols
    while i > 0 or j > 0:
        kind = step[i][j]
        if kind == "pair":
            pairs.append((refs[i - 1], words[j - 1]))
            i -= 1
            j -= 1
        elif kind == "del":
            pairs.append((refs[i - 1], None))
            i -= 1
        else:
            pairs.append((None, words[j - 1]))
            j -= 1
    pairs.reverse()
    return pairs


def _pair_cost(ref: RefToken, word: OcrWord) -> float:
    if ref.norm == word.norm or _fold_norm(ref.norm) == _fold_norm(word.norm):
        return 0.0
    sim = similarity(ref.norm, word.norm)
    if sim >= 0.72:
        return 0.22
    if sim >= 0.55:
        return 0.7
    # Чуже слово не ставимо на місце еталона: інакше весь рядок «зсувається».
    return 2.6


def _column_readings(blocks: list[OcrBlock]) -> list[list[OcrWord]]:
    """Колонки зліва направо: абзац, що перейшов у сусідню колонку, — усе ще один текст."""
    words = [word for block in blocks for word in block.words if word.norm and not word.consumed]
    if len(words) < 8:
        return []
    ordered = sorted(words, key=lambda word: word.bbox[0] + word.bbox[2] / 2)
    widths = sorted(word.bbox[2] for word in words if word.bbox[2] > 0)
    typical = widths[len(widths) // 2] if widths else 40
    gap_limit = max(typical * 3.5, 90)
    groups: list[list[OcrWord]] = [[ordered[0]]]
    for word in ordered[1:]:
        prev = groups[-1][-1]
        gap = (word.bbox[0] + word.bbox[2] / 2) - (prev.bbox[0] + prev.bbox[2] / 2)
        if gap > gap_limit:
            groups.append([word])
        else:
            groups[-1].append(word)
    columns = [group for group in groups if len(group) >= 4]
    if len(columns) < 2:
        return []
    merged: list[OcrWord] = []
    for column in columns:
        merged.extend(sorted(column, key=lambda word: (word.bbox[1], word.bbox[0])))
    return [merged]


def _hide_duplicate_reads(blocks: list[OcrBlock]) -> None:
    """Той самий шматок макета читається кілька разів. Лишаємо впевненіше читання."""
    words = [word for block in blocks for word in block.words]
    words.sort(key=lambda word: (-word.conf, -len(word.norm)))
    kept: list[OcrWord] = []
    for word in words:
        if any(_box_iou(word.bbox, other.bbox) > 0.45 for other in kept):
            word.consumed = True
            continue
        kept.append(word)


def _box_iou(left: tuple[int, int, int, int], right: tuple[int, int, int, int]) -> float:
    ax, ay, aw, ah = left
    bx, by, bw, bh = right
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    union = aw * ah + bw * bh - inter
    if union <= 0:
        return 0.0
    return inter / union


def _exact(word: OcrWord) -> bool:
    """Слово з текстового шару PDF: це не здогадка розпізнавання, а самі літери макета."""
    return word.line_id.startswith("pdf") and word.conf >= 99


def _is_unreadable(word: OcrWord) -> bool:
    """Шум, який нікому не належить: невпевнене читання або уламок без сенсу."""
    if word.conf < 48:
        return True
    return word.conf < 80 and _looks_like_noise(word.text)


def _looks_like_noise(text: str) -> bool:
    """Уламки на зразок LdOl і oes — це не текст етикетки."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return sum(ch.isdigit() for ch in text) < 3
    cyrillic = sum(1 for ch in letters if "\u0400" <= ch <= "\u04ff" or ch in "ІіЇїЄєҐґ")
    if cyrillic / len(letters) < 0.55 and not re.search(r"\d{4}", text):
        return True
    alnum = sum(ch.isalnum() for ch in text)
    return alnum / max(len(text), 1) < 0.45


# Літери, у яких велика і мала форма майже однакові (відрізняються розміром).
# На дрібному друці розпізнавання плутає їх регістр, тож це не доказ помилки друку.
# У гротесках більшість малих кириличних літер — зменшена велика (капітель): в, г, д, к, л, м, н, п, т...
_SIMILAR_CASE = set("косрухнтмпзшщцжэиьвгдйлфчъюяхі")
_LATIN = re.compile(r"[A-Za-z]")
_CYRILLIC = re.compile(r"[А-Яа-яІіЇїЄєҐґ]")


def _case_is_reliable(expected: str, actual: str) -> bool:
    """Регістр вважаємо доведеним, якщо літери, що розійшлись, явно різні за формою.

    Слово, прочитане латинськими літерами замість кирилиці, ненадійне: це мовна плутанина
    розпізнавання, а не вибір друкаря.
    """
    if _LATIN.search(actual) and not _LATIN.search(expected) and _CYRILLIC.search(expected):
        return False
    left = literal_form(expected)
    right = literal_form(actual)
    if len(left) != len(right):
        return True
    differing = [a for a, b in zip(left, right) if a != b]
    if not differing:
        return True
    return any(char.casefold() not in _SIMILAR_CASE for char in differing)


def _latin_case_noise(expected: str, actual: str) -> bool:
    """«He» замість «не», «Ta» замість «та»: англійська модель прочитала малу кириличну як велику латинську.

    Регістр тут не доведено: усі розбіжності регістру припадають на латинські літери прочитаного.
    """
    left = literal_form(expected)
    right = literal_form(actual)
    raw = re.sub(r"\s+", "", actual.replace("\u00ad", "").replace("\u200b", ""))
    if len(left) != len(right) or len(raw) != len(right) or left.casefold() != right.casefold():
        return False
    differing = [index for index, (a, b) in enumerate(zip(left, right)) if a != b]
    return bool(differing) and all(raw[index].isascii() for index in differing)


def _caps_styling(expected: str, actual: str) -> bool:
    """На макеті все слово великими («ПОЖИВНА»), в еталоні звичайним регістром. Це оформлення."""
    letters = [ch for ch in literal_form(actual) if ch.isalpha()]
    ref_letters = [ch for ch in literal_form(expected) if ch.isalpha()]
    if len(letters) < 3 or not all(ch.isupper() for ch in letters):
        return False
    return any(ch.islower() for ch in ref_letters)


def _colon_changed(expected: str, actual: str) -> bool:
    return (":" in expected) != (":" in actual)


def _lost_inequality(expected: str, actual: str) -> bool:
    """Знак «менше» чи «більше» перед числом — це не кома."""
    def sign(text: str) -> str:
        if "<" in text:
            return "<"
        if ">" in text:
            return ">"
        return ""

    return sign(expected) != sign(actual) and bool(sign(expected) or sign(actual))


def _min_score(count: int) -> float:
    # Частка слів абзацу, упізнаних хоча б приблизно.
    if count >= 40:
        return 0.34
    if count >= 25:
        return 0.4
    if count >= 8:
        return 0.62
    if count >= 4:
        return 0.75
    return 0.5


def _issues_from_opcodes(paragraph, words, opcodes, image, options, budget):
    """Зводить слова еталона зі словами вікна. Схожі помилки читання збирає в одну позначку."""
    del opcodes
    ref_fold = [_fold_norm(token.norm) for token in paragraph.tokens]
    ocr_fold = [_fold_norm(word.norm) for word in words]
    matcher = SequenceMatcher(None, ref_fold, ocr_fold, autojunk=False)
    matched = 0
    missing = 0
    issues: list[Issue] = []
    pending_missing: list[RefToken] = []
    pending_review: list[tuple[RefToken, OcrWord]] = []
    pending_text: list[tuple[RefToken, OcrWord]] = []
    last_sure: OcrWord | None = None

    def remember(word: OcrWord | None) -> None:
        nonlocal last_sure
        last_sure = word if _sure_neighbor(word) else None

    def flush_missing(following: OcrWord | None) -> None:
        nonlocal missing
        if not pending_missing:
            return
        missing += len(pending_missing)
        issue = _text_issue("missing", pending_missing, [], paragraph.index)
        issue.bbox = _neighbor_box(last_sure, following)
        if not _gap_was_seen(last_sure, following):
            _as_unread(issue)
        issues.append(issue)
        pending_missing.clear()

    def flush_review() -> None:
        if not pending_review:
            return
        refs = [ref for ref, _word in pending_review]
        got = [word for _ref, word in pending_review]
        issues.append(_text_issue("review", refs, got, paragraph.index))
        pending_review.clear()

    def flush_text() -> None:
        if not pending_text:
            return
        refs = [ref for ref, _word in pending_text]
        got = [word for _ref, word in pending_text]
        issues.append(_text_issue("text", refs, got, paragraph.index))
        pending_text.clear()

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        ref_slice = paragraph.tokens[i1:i2]
        word_slice = words[j1:j2]
        if tag == "insert":
            # Зайве слово у вікні абзацу. Забираємо лише явний шум: ясне слово може належати
            # сусідньому абзацу («BOSS"», «(g)», «2022»), і без нього той абзац «не прочитано».
            for word in word_slice:
                if _is_unreadable(word):
                    word.consumed = True
            continue
        if ref_slice and len(ref_slice) == len(word_slice):
            pairs = list(zip(ref_slice, word_slice))
        else:
            pairs = _align_tokens(ref_slice, word_slice)
        for ref, word in pairs:
            if ref is None or word is None:
                flush_review()
                flush_text()
                if ref is not None:
                    pending_missing.append(ref)
                elif word is not None and _is_unreadable(word):
                    word.consumed = True
                continue
            flush_missing(word)
            remember(word)
            verdict = compare_tokens(ref.norm, word.norm)
            if _same_printing([ref], [word]):
                flush_review()
                flush_text()
                word.consumed = True
                word.expected_bold = ref.bold
                word.ref_key = (ref.paragraph, ref.index)
                matched += 1
                surface, budget = _surface_issue([ref], [word], paragraph.index, image, options, budget)
                if surface is not None:
                    issues.append(surface)
                continue
            if verdict.kind in {"equal", "safe"}:
                flush_review()
                flush_text()
                word.consumed = True
                word.expected_bold = ref.bold
                word.ref_key = (ref.paragraph, ref.index)
                matched += 1
                continue
            if verdict.kind == "number" or _lost_inequality(ref.text, word.text):
                flush_review()
                flush_text()
                word.consumed = True
                word.expected_bold = ref.bold
                word.ref_key = (ref.paragraph, ref.index)
                matched += 1
                act_nums = canonical_numbers(word.text)
                if not canonical_numbers(ref.text) and act_nums and all(len(item) == 1 for item in act_nums):
                    pending_review.append((ref, word))
                    continue
                if _plusminus_noise(ref.text, word.text) or _ecode_read_as_one(ref.text, word.text):
                    pending_review.append((ref, word))
                    continue
                if not _exact(word):
                    sure, budget = _second_opinion(image, word.bbox, ref.text, options, budget)
                    if sure:
                        continue
                issues.append(_text_issue("number", [ref], [word], paragraph.index))
                continue
            if (
                verdict.kind == "review"
                or verdict.similarity >= 0.5
                or len(word.norm) <= 3
                or _looks_like_noise(word.text)
            ) and not _exact(word):
                flush_text()
                word.consumed = True
                matched += 1
                sure, budget = _second_opinion(image, word.bbox, ref.text, options, budget)
                if sure:
                    continue
                if pending_review and pending_review[-1][1].line_id != word.line_id:
                    flush_review()
                pending_review.append((ref, word))
                continue
            flush_review()
            word.consumed = True
            matched += 1
            if not _exact(word):
                sure, budget = _second_opinion(image, word.bbox, ref.text, options, budget)
                if sure:
                    continue
            if pending_text and pending_text[-1][1].line_id != word.line_id:
                flush_text()
            pending_text.append((ref, word))
        flush_review()
        flush_text()
    flush_missing(None)
    flush_review()
    flush_text()
    return matched, missing, issues, budget


def _second_opinion(image, bbox, ref_text: str, options, budget: int) -> tuple[bool, int]:
    """Спірне слово підтверджено, якщо два незалежні перечитування дали слово еталона літера в літеру.

    Слово з еталона в OCR не передається: збіг може виникнути лише сам.
    """
    if budget <= 0 or image is None or not options.reread or not ref_text.strip():
        return False, budget
    wanted = literal_form(ref_text)
    votes = 0
    digits = any(ch.isdigit() for ch in ref_text)
    for text in reread_word(image, bbox, options.languages, digits=digits):
        forms = {literal_form(text)}
        for piece in text.split():
            forms.add(literal_form(piece))
            forms.update(literal_form(bit) for bit in _unglue_bits(piece))
        if wanted in forms:
            votes += 1
            if votes >= 2:
                return True, budget - 1
    return False, budget - 1


def _needs_reread(verdicts, ref_slice, ocr_slice) -> bool:
    if not verdicts:
        return True
    return any(item.kind in {"number", "review", "different"} for item in verdicts)


def _all_safe(verdicts, ref_slice, ocr_slice) -> bool:
    if not verdicts or len(verdicts) != len(ref_slice):
        return False
    return all(item.kind in {"equal", "safe"} for item in verdicts)


def _assign_bold(ref_slice, ocr_slice) -> None:
    if len(ref_slice) == len(ocr_slice):
        for ref, word in zip(ref_slice, ocr_slice):
            word.expected_bold = ref.bold
            word.ref_key = (ref.paragraph, ref.index)
        return
    for ref in ref_slice:
        if not ocr_slice:
            return
        best = max(ocr_slice, key=lambda word: similarity(ref.norm, word.norm))
        if similarity(ref.norm, best.norm) >= 0.72:
            best.expected_bold = ref.bold
            best.ref_key = (ref.paragraph, ref.index)


def _same_printing(ref_slice, ocr_slice) -> bool:
    """Однакові літери й числа. Регістр і знаки перевіряються окремо й не пробачаються."""
    expected = _join(ref_slice)
    actual = _join(ocr_slice)
    if not expected or not actual:
        return False
    if _plusminus_noise(expected, actual):
        return False
    if canonical_numbers(expected) != canonical_numbers(actual):
        return False
    exp = re.sub(r"[^0-9a-zа-яіїєґ]", "", _squash(expected))
    act = re.sub(r"[^0-9a-zа-яіїєґ]", "", _squash(actual))
    if not exp or not act:
        return False
    return exp == act


def _surface_issue(ref_slice, ocr_slice, paragraph: int, image, options, budget):
    """Регістр і знаки. Пробіли не вважаються відмінністю, решта — червона розбіжність."""
    if not ref_slice or not ocr_slice:
        return None, budget
    expected = _join(ref_slice)
    actual = _join(ocr_slice)
    kind = literal_kind(expected, actual)
    if _lost_inequality(expected, actual):
        kind = "syntax"
    if kind == "equal":
        return None, budget
    if kind not in {"case", "syntax"}:
        return None, budget
    if kind == "syntax" and not _lost_inequality(expected, actual) and _harmless_syntax(expected, actual):
        return None, budget
    if kind == "syntax" and _only_loose_marks(ref_slice, actual):
        return None, budget
    if kind == "case" and _latin_case_noise(expected, actual):
        return None, budget
    bbox = _union([word.bbox for word in ocr_slice])
    keys = [(token.paragraph, token.index) for token in ref_slice]
    if kind == "case" and _caps_styling(expected, actual):
        return (
            Issue(
                kind="case",
                severity="info",
                expected=expected,
                actual=actual,
                message=(
                    f"На макеті слово набрано великими літерами: «{_short(actual)}», в еталоні «{_short(expected)}». "
                    "Це оформлення, перевірте лише, чи так задумано."
                ),
                bbox=bbox,
                paragraph=paragraph,
                token_keys=keys,
            ),
            budget,
        )
    exact = all(_exact(word) for word in ocr_slice)
    if not exact:
        sure, budget = _second_opinion(image, bbox, expected, options, budget)
        if sure:
            return None, budget
    case_sure = kind == "case" and (exact or _case_is_reliable(expected, actual))
    serious = exact or case_sure or _lost_inequality(expected, actual) or _colon_changed(expected, actual)
    if kind == "case" and not case_sure:
        message = (
            f"Подивіться регістр очима. Програма прочитала «{_short(actual)}», в еталоні «{_short(expected)}». "
            "Ці літери в малому і великому вигляді схожі, тож розпізнавання тут може помилятись."
        )
    elif kind == "case":
        message = f"Виправте великі або малі літери. Зараз на макеті: «{_short(actual)}». Має бути: «{_short(expected)}»."
    elif _lost_inequality(expected, actual):
        message = f"Виправте знак перед числом. Зараз на макеті: «{_short(actual)}». Має бути: «{_short(expected)}»."
    elif serious:
        message = f"Виправте знак. Зараз на макеті: «{_short(actual)}». Має бути: «{_short(expected)}»."
    else:
        message = f"Подивіться знак очима. Програма прочитала «{_short(actual)}», в еталоні «{_short(expected)}»."
    return (
        Issue(
            kind=kind,
            severity="critical" if serious else "warning",
            expected=expected,
            actual=actual,
            message=message,
            bbox=bbox,
            paragraph=paragraph,
            token_keys=keys,
        ),
        budget,
    )


_QUOTES = set("«»\"“”„‹›")


def _only_loose_marks(ref_slice, actual: str) -> bool:
    """Різниця лише в знаках, які в еталоні стояли через пробіл («соєвий ;»).

    Такий знак на макеті може бути і впритул, і через пробіл; другий випадок розпізнавання не бачить (окремий
    знак не є словом), тож відсутність саме цього знака на макеті — не підстава для розбіжності.
    """
    loose = "".join(getattr(token, "loose", "") for token in ref_slice)
    if not loose:
        return False
    stripped = " ".join(
        "".join(ch for ch in token.text if ch not in getattr(token, "loose", "")) for token in ref_slice
    ).strip()
    return bool(stripped) and literal_kind(stripped, actual) == "equal"


def _harmless_syntax(expected: str, actual: str) -> bool:
    """Лапки й десяткова крапка замість коми — не брак друку."""

    def fold(text: str) -> str:
        folded = "".join(ch for ch in literal_form(text) if ch not in _QUOTES)
        folded = re.sub(r"(?<=\d)\.(?=\d)", ",", folded)
        return folded.strip("*")

    return bool(fold(expected)) and fold(expected) == fold(actual)


def _join_wrapped_hyphens(words: list[OcrWord]) -> list[OcrWord]:
    """«моло-» в кінці рядка і «ко» на початку наступного — одне слово."""
    if len(words) < 2:
        return words
    order = sorted(range(len(words)), key=lambda index: (words[index].bbox[1], words[index].bbox[0]))
    skip: set[int] = set()
    joined: dict[int, OcrWord] = {}
    for pos, index in enumerate(order[:-1]):
        if index in skip:
            continue
        word = words[index]
        text = word.text.rstrip()
        if len(text) < 3 or not text.endswith("-") or not text[-2].isalpha():
            continue
        nxt_index = order[pos + 1]
        nxt = words[nxt_index]
        if not nxt.text[:1].isalpha():
            continue
        next_line = 0 < (nxt.bbox[1] - word.bbox[1]) < max(word.bbox[3], nxt.bbox[3], 12) * 1.8
        wrapped = nxt.bbox[0] + 4 < word.bbox[0]
        if not next_line or not wrapped:
            continue
        text_joined = text[:-1] + nxt.text
        skip.add(nxt_index)
        joined[index] = OcrWord(
            text=text_joined,
            norm=normalize_token(text_joined),
            conf=min(word.conf, nxt.conf),
            bbox=_union([word.bbox, nxt.bbox]),
            block_id=word.block_id,
            line_id=word.line_id,
            stroke=word.stroke,
            weight=word.weight,
        )
    if not joined:
        return words
    return [joined.get(index, word) for index, word in enumerate(words) if index not in skip]


def _ecode_read_as_one(expected: str, actual: str) -> bool:
    """«е401» на дрібному кеглі часто читається як «1401». Інша цифра коду лишається помилкою."""
    exp = re.fullmatch(r"[eе](\d{3,4})", normalize_token(expected))
    act = re.fullmatch(r"1?(\d{3,4})", normalize_token(actual))
    if exp is None or act is None:
        return False
    return exp.group(1) == act.group(1)


def _plusminus_noise(expected: str, actual: str) -> bool:
    """± на етикетці OCR часто склеює в 622 або читає як #."""
    if "±" not in expected and "±" not in actual:
        return False
    exp = canonical_numbers(expected)
    act = canonical_numbers(actual)
    if exp == act:
        return True
    joined = "".join(exp)
    if act == [joined] or exp == ["".join(act)]:
        return True
    # «6±2» часто перетворюється на «622»: зайва двійка на місці знака.
    if len(exp) == 2 and len(act) == 1:
        left, right = exp
        glued = act[0].replace(",", "")
        return glued.startswith(left) and glued.endswith(right) and len(glued) <= len(left) + len(right) + 1
    return False


def _hunk_kind(verdicts, ref_slice, ocr_slice) -> str:
    expected = _join(ref_slice)
    actual = _join(ocr_slice)
    if _plusminus_noise(expected, actual):
        return "review"
    if any(item.kind == "number" for item in verdicts):
        return "number"
    if verdicts and all(item.kind == "review" for item in verdicts):
        return "review"
    expected = _join(ref_slice)
    actual = _join(ocr_slice)
    if canonical_numbers(expected) != canonical_numbers(actual) and (
        canonical_numbers(expected) or canonical_numbers(actual)
    ):
        return "number"
    sim = similarity(_squash(expected), _squash(actual))
    if sim >= 0.72:
        return "review"
    return "text"


def _text_issue(kind: str, ref_slice, ocr_slice, paragraph: int) -> Issue:
    expected = _join(ref_slice)
    actual = _join(ocr_slice)
    bbox = _union([word.bbox for word in ocr_slice]) if ocr_slice else None
    keys = [(token.paragraph, token.index) for token in ref_slice]
    if kind == "missing":
        severity = "critical"
        message = f"На макеті немає цього тексту: «{_short(expected)}»."
        actual = "—"
    elif kind == "number":
        severity = "critical"
        message = f"Виправте число. Зараз на макеті: «{_short(actual)}». Має бути: «{_short(expected)}»."
    elif kind == "case":
        severity = "critical"
        message = f"Виправте великі або малі літери. Зараз на макеті: «{_short(actual)}». Має бути: «{_short(expected)}»."
    elif kind == "syntax":
        severity = "critical"
        message = f"Виправте знак. Зараз на макеті: «{_short(actual)}». Має бути: «{_short(expected)}»."
    elif kind == "review":
        severity = "warning"
        message = (
            f"Подивіться очима. Програма прочитала «{_short(actual)}», "
            f"в еталоні «{_short(expected)}». Якщо на макеті справді так — це помилка друку."
        )
    else:
        severity = "critical"
        message = f"Виправте слово. Зараз на макеті: «{_short(actual)}». Має бути: «{_short(expected)}»."
    return Issue(
        kind=kind,
        severity=severity,
        expected=expected,
        actual=actual,
        message=message,
        bbox=bbox,
        paragraph=paragraph,
        token_keys=keys,
    )


_PARAGRAPH_NOT_FOUND = "Програма не знайшла на макеті абзац."
_UNREAD_LEAD = "Програма це місце не прочитала. Подивіться, чи воно є на макеті"


def _sure_neighbor(word: OcrWord | None) -> bool:
    """Слово, яке програма справді прочитала: висока впевненість, не шум, є літери."""
    if word is None or not word.line_id:
        return False
    if word.conf < 80 or _looks_like_noise(word.text):
        return False
    return sum(ch.isalnum() for ch in word.text) >= 2


def _gap_was_seen(before: OcrWord | None, after: OcrWord | None) -> bool:
    """Діра між двома ясними словами одного рядка: це місце бачили, а тексту там немає."""
    if not _sure_neighbor(before) or not _sure_neighbor(after):
        return False
    return before.line_id == after.line_id


def _as_unread(issue: Issue) -> None:
    issue.kind = "unread"
    issue.severity = "warning"
    issue.actual = "—"
    issue.message = f"{_UNREAD_LEAD}: «{_short(issue.expected, 220)}»."


def _missing_paragraph(paragraph: Paragraph) -> Issue:
    text = paragraph.text
    keys = [(token.paragraph, token.index) for token in paragraph.tokens]
    if re.search(r"додати|виправити|замінити|відсутн\w*\s+штрих", text, re.IGNORECASE):
        return Issue(
            kind="missing",
            severity="info",
            expected=text,
            actual="—",
            message=f"Позначка для макета, на етикетці її немає: «{_short(text, 220)}».",
            paragraph=paragraph.index,
            token_keys=keys,
        )
    issue = Issue(
        kind="unread",
        severity="warning",
        expected=text,
        actual="—",
        message="",
        paragraph=paragraph.index,
        token_keys=keys,
    )
    _as_unread(issue)
    return issue


def _extra_issues(blocks: list[OcrBlock], reference_norms: set[str]) -> list[Issue]:
    issues = []
    for block in blocks:
        group: list[OcrWord] = []

        def flush() -> None:
            if not group:
                return
            text = " ".join(word.text for word in group)
            if sum(ch.isalnum() for ch in text) < 3 or all(word.norm in reference_norms for word in group):
                group.clear()
                return
            if not _extra_group_matters(group):
                group.clear()
                return
            issues.append(
                Issue(
                    kind="extra",
                    severity="info",
                    expected="—",
                    actual=text,
                    message=f"На макеті є текст, якого немає в еталоні: «{_short(text, 180)}». Перевірте, чи він потрібен.",
                    bbox=_union([word.bbox for word in group]),
                )
            )
            group.clear()

        for word in block.words:
            if word.consumed or not _keep_extra(word):
                flush()
                continue
            if group:
                prev = group[-1]
                gap = abs((word.bbox[1] + word.bbox[3] / 2) - (prev.bbox[1] + prev.bbox[3] / 2))
                if gap > max(28, prev.bbox[3] * 1.8):
                    flush()
            group.append(word)
        flush()
    return issues


_PROOF_MARK = re.compile(
    r"макет|затверджен|gmail|факс|опис продук|оригінал|вис[іi]чка|шахтар|melkom|лакуван",
    re.IGNORECASE,
)


def _keep_extra(word: OcrWord) -> bool:
    if word.conf < 70 or not meaningful_text(word.text):
        return False
    if _PROOF_MARK.search(word.text):
        return False
    if _looks_like_noise(word.text):
        return False
    return sum(ch.isalnum() for ch in word.text) >= 2


def _extra_group_matters(group: list[OcrWord]) -> bool:
    """Один короткий уламок не показуємо. Залишаємо фразу або число, якого немає в еталоні."""
    solid = [word for word in group if len(word.norm) >= 5 and word.conf >= 75 and not _looks_like_noise(word.text)]
    numbered = [word for word in group if re.search(r"\d{3,}", word.text)]
    return len(solid) >= 2 or bool(numbered) or (len(solid) == 1 and solid[0].conf >= 88)


def _missing_numbers(reference: ReferenceDoc, blocks: list[OcrBlock], issues: list[Issue]) -> list[Issue]:
    """Страхувальна перевірка кодів, відсотків і довгих чисел."""
    blob = " ".join(word.norm for block in blocks for word in block.words)
    compact = blob.replace(" ", "").replace("-", "")
    already = " ".join(
        issue.expected for issue in issues if issue.kind in {"number", "missing", "text", "unread"}
    )
    found: list[Issue] = []
    seen = set()
    pattern = re.compile(r"(?:е\d{3,4}|\d+,\d+|\d{3,})")
    for token in reference.tokens:
        for number in pattern.findall(token.norm):
            if number in seen:
                continue
            seen.add(number)
            if number in blob or number.replace(",", "") in compact or number in compact:
                continue
            if number in already.replace(" ", "").replace(".", ","):
                continue
            close = _one_digit_off(number, pattern.findall(blob))
            if close and ("," in number or len(number) >= 4):
                found.append(
                    Issue(
                        kind="number",
                        severity="critical",
                        expected=number,
                        actual=close,
                        message=f"Виправте число. Зараз на макеті: «{close}». Має бути: «{number}».",
                        paragraph=token.paragraph,
                        token_keys=[(token.paragraph, token.index)],
                    )
                )
                continue
            found.append(
                Issue(
                    kind="unread",
                    severity="warning",
                    expected=token.text,
                    actual="—",
                    message=f"{_UNREAD_LEAD}: «{number}».",
                    paragraph=token.paragraph,
                    token_keys=[(token.paragraph, token.index)],
                )
            )
    return found


def _ocr_number_confusion(expected: str, actual: str) -> bool:
    """Типові помилки читання чисел, а не друку: кома прочитана як цифра («3,9» → «369»)
    або одиниця «g» одразу після числа — як 9 («34 g» → «349»)."""
    expected, actual = expected.strip(), actual.strip()
    if not re.fullmatch(r"\d+(?:,\d+)?", expected) or not re.fullmatch(r"\d+(?:,\d+)?", actual):
        return False
    if "," in expected and len(expected) == len(actual):
        at = expected.index(",")
        if actual[at].isdigit() and expected[:at] + expected[at + 1 :] == actual[:at] + actual[at + 1 :]:
            return True
    return actual == expected + "9"


def _soften_ocr_number_confusions(issues: list[Issue]) -> None:
    """Число, яке відрізняється від еталона лише типовою помилкою читання, — «перевірте очима», не критично."""
    for issue in issues:
        if issue.kind == "number" and issue.severity == "critical" and _ocr_number_confusion(issue.expected, issue.actual):
            issue.kind = "review"
            issue.severity = "warning"
            issue.message = (
                f"Перевірте число очима: має бути «{issue.expected}», прочитано «{issue.actual}» — "
                "схоже на помилку читання (кома чи «g» поруч із числом), а не друку."
            )


def _one_digit_off(number: str, page_numbers: list[str]) -> str:
    """1264,45 і прочитане 1764,45 — те саме поле, інша цифра."""
    for other in page_numbers:
        if other == number or len(other) != len(number):
            continue
        if sum(left != right for left, right in zip(number, other)) != 1:
            continue
        # «е401», прочитане як «1401», — відома плутанина дрібного кегля, не інша цифра.
        if _ecode_read_as_one(number, other):
            continue
        return other
    return ""


_LETTER = "A-Za-zА-Яа-яІіЇїЄєҐґ"
# Знак, після якого в еталоні часто забувають пробіл: «кислот,ефіри», «Е440),регулятор».
_GLUE_AFTER = re.compile(rf"(?<=[;:)\]»])(?=[0-9{_LETTER}(«])")
# Дужка, що відкривається одразу після слова: «куряче(меланж)», «(20,46%)(наповнювач».
_GLUE_BEFORE = re.compile(rf"(?<=[0-9{_LETTER}%)»])(?=[(«])")
# Код добавки: «Е440», «E1442». Цифри від літери Е не відриваємо.
_ECODE_HEAD = re.compile(rf"(?<![{_LETTER}])[ЕEеe](?=\d{{3,4}})")


def _split_glued_punctuation(text: str) -> list[str]:
    """Ділить слова, склеєні знаком без пробілу. Знак лишається біля свого слова."""
    # Кома всередині числа (9,2) не ділить: лівий бік вимагає літеру, % або дужку.
    marked = _GLUE_AFTER.sub("\n", text)
    marked = re.sub(rf"(?<=[{_LETTER}%)]),(?=[{_LETTER}(«])", ",\n", marked)
    marked = _GLUE_BEFORE.sub("\n", marked)
    return [bit for bit in marked.split("\n") if bit]


def _unglue_bits(text: str) -> list[str]:
    """Відділяє число від прилиплих літер: «14д», «700г», «1401,6кДж». Знак ± не чіпає.

    Склеєні знаком слова («куряче(меланж),», «кислот,ефіри») теж ділить. Код «Е440» цілий.
    """
    bits: list[str] = []
    for piece in _split_glued_punctuation(text):
        guarded = _ECODE_HEAD.sub(lambda match: match.group(0) + "\x00", piece)
        spaced = re.sub(rf"(\d)(?=[{_LETTER}])", r"\1\n", guarded)
        spaced = re.sub(rf"([{_LETTER}])(?=\d)", r"\1\n", spaced)
        spaced = spaced.replace("\x00", "")
        bits.extend(bit.strip() for bit in spaced.split("\n"))
    return [bit for bit in bits if meaningful_text(bit)]


_SCANNED_KINDS = {"image", "pdf-scan"}
_SCAN_NOTE = " Еталон розпізнано з картинки, це слово прочитано невпевнено: звірте з паперовим оригіналом."
_SCAN_BOLD_NOTE = " Жирне в еталоні визначено за картинкою: звірте з паперовим оригіналом."


def _soften_scanned_reference(issues: list[Issue], reference: ReferenceDoc) -> None:
    """Еталон із картинки сам може містити помилку розпізнавання.

    Розбіжність на невпевнено прочитаному слові еталона і будь-яка розбіжність жирного
    стає «подивитись», а не «брак»: хибна тривога через скан гірша за пропуск.
    """
    if reference.kind not in _SCANNED_KINDS:
        return
    doubtful = {
        (token.paragraph, token.index)
        for paragraph in reference.paragraphs
        for token in paragraph.tokens
        if token.doubtful
    }
    for issue in issues:
        if issue.severity != "critical":
            continue
        if issue.kind == "bold":
            issue.severity = "warning"
            issue.message += _SCAN_BOLD_NOTE
        elif doubtful and any(tuple(key) in doubtful for key in issue.token_keys):
            issue.severity = "warning"
            issue.message += _SCAN_NOTE


def _explode_ref(tokens: list[RefToken]) -> list[RefToken]:
    exploded: list[RefToken] = []
    for token in tokens:
        bits = _unglue_bits(token.text)
        if len(bits) <= 1:
            exploded.append(token)
            continue
        first = True
        for bit in bits:
            norm = normalize_token(bit)
            if not norm:
                continue
            exploded.append(
                RefToken(
                    bit,
                    norm,
                    token.bold,
                    token.paragraph,
                    token.index,
                    glued=token.glued if first else True,
                    doubtful=token.doubtful,
                    loose=token.loose,
                )
            )
            first = False
    exploded = _merge_ref_ecodes(exploded)
    for index, token in enumerate(exploded):
        token.index = index
    return exploded


def _merge_ref_ecodes(tokens: list[RefToken]) -> list[RefToken]:
    """«(Е 440)» в еталоні — один код, як і на макеті після _merge_ecodes."""
    merged: list[RefToken] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if index + 1 < len(tokens) and token.norm in {"е", "e"}:
            nxt = tokens[index + 1]
            if re.match(r"\d{3,4}", nxt.norm):
                text = f"{token.text}{nxt.text}"
                merged.append(
                    RefToken(
                        text,
                        normalize_token(text),
                        token.bold or nxt.bold,
                        token.paragraph,
                        token.index,
                        glued=token.glued,
                        doubtful=token.doubtful or nxt.doubtful,
                    )
                )
                index += 2
                continue
        merged.append(token)
        index += 1
    return merged


def _bit_boxes(word: OcrWord, bits: list[str]) -> list[tuple[int, int, int, int]]:
    """Рамка кожної частини слова — відповідна частка рамки за кількістю знаків.

    Однакова рамка в усіх частин робила їх «повторним читанням», і _hide_duplicate_reads
    ховав усе, крім однієї: «700г» втрачало «г», «куряче(меланж),» — «(меланж),».
    """
    x, y, w, h = word.bbox
    total = sum(len(bit) for bit in bits) or 1
    horizontal = w >= h * 0.8 or len(word.text) <= 2
    boxes = []
    offset = 0
    for bit in bits:
        start = offset / total
        size = len(bit) / total
        offset += len(bit)
        if horizontal:
            boxes.append((int(round(x + w * start)), y, max(1, int(round(w * size))), h))
        else:
            # Рамка, повернута з боку: текст іде вздовж висоти.
            boxes.append((x, int(round(y + h * start)), w, max(1, int(round(h * size)))))
    return boxes


def _explode_ocr(words: list[OcrWord]) -> list[OcrWord]:
    exploded: list[OcrWord] = []
    for word in words:
        bits = _unglue_bits(word.text)
        if len(bits) <= 1:
            exploded.append(word)
            continue
        for bit, box in zip(bits, _bit_boxes(word, bits)):
            norm = normalize_token(bit)
            if not norm:
                continue
            exploded.append(
                OcrWord(
                    text=bit,
                    norm=norm,
                    conf=word.conf,
                    bbox=box,
                    block_id=word.block_id,
                    line_id=word.line_id,
                    stroke=word.stroke,
                    weight=word.weight,
                    font_bold=word.font_bold,
                )
            )
    return exploded


def _merge_ecodes(words: list[OcrWord]) -> list[OcrWord]:
    merged: list[OcrWord] = []
    index = 0
    while index < len(words):
        word = words[index]
        if index + 1 < len(words):
            nxt = words[index + 1]
            same_line = abs(word.bbox[1] - nxt.bbox[1]) < max(word.bbox[3], nxt.bbox[3], 12)
            if word.norm in {"е", "e"} and re.fullmatch(r"\d{3,4}", nxt.norm) and same_line:
                text = f"{word.text}{nxt.text}"
                merged.append(
                    OcrWord(
                        text=text,
                        norm=normalize_token(text),
                        conf=min(word.conf, nxt.conf),
                        bbox=_union([word.bbox, nxt.bbox]),
                        block_id=word.block_id,
                        line_id=word.line_id,
                        stroke=None,
                    )
                )
                index += 2
                continue
        merged.append(word)
        index += 1
    return merged


def _join(tokens) -> str:
    return " ".join(getattr(token, "text", "") for token in tokens).strip()


def _squash(text: str) -> str:
    parts = [normalize_token(piece) for piece in re.split(r"\s+", text.strip())]
    return "".join(part for part in parts if part)


def _short(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _neighbor_box(before: OcrWord | None, after: OcrWord | None):
    """Місце самої діри, не сусідні слова.

    Інакше клік по рядку підсвічує на фото іншу фразу, ніж в оригіналі.
    """
    if before is not None and after is not None and before.line_id and before.line_id == after.line_id:
        left, right = (before, after) if before.bbox[0] <= after.bbox[0] else (after, before)
        x0 = left.bbox[0] + left.bbox[2]
        gap = right.bbox[0] - x0
        limit = max(left.bbox[2], right.bbox[2], 16) * 6
        if 2 <= gap <= limit:
            top = min(left.bbox[1], right.bbox[1])
            bottom = max(left.bbox[1] + left.bbox[3], right.bbox[1] + right.bbox[3])
            return (x0, top, gap, max(1, bottom - top))
        return None
    word = before or after
    if word is None:
        return None
    x, y, w, h = word.bbox
    slot = max(12, min(w, 48))
    if after is None:
        return (x + w, y, slot, h)
    if x < 8:
        return None
    width = min(slot, x)
    return (x - width, y, width, h)


def _union(boxes: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int]:
    x1 = min(box[0] for box in boxes)
    y1 = min(box[1] for box in boxes)
    x2 = max(box[0] + box[2] for box in boxes)
    y2 = max(box[1] + box[3] for box in boxes)
    return (x1, y1, max(1, x2 - x1), max(1, y2 - y1))


def _soften_numbers_already_seen(issues: list[Issue], blocks: list[OcrBlock]) -> None:
    """«700» не вважається зниклим, якщо те саме число вже прочитано в іншому місці макета."""
    blob = " ".join(word.norm for block in blocks for word in block.words)
    compact = blob.replace(" ", "")
    for issue in issues:
        if issue.kind != "missing" or issue.severity != "critical":
            continue
        if len(issue.expected) > 70:
            continue
        numbers = [num for num in canonical_numbers(issue.expected) if len(num) >= 3 or "," in num]
        if not numbers:
            continue
        if all(num in blob or num in compact for num in numbers):
            issue.severity = "warning"
            issue.message = (
                f"Число на макеті є, але цей фрагмент еталона не збігся дослівно: "
                f"«{_short(issue.expected)}»."
            )


def _collapse_reviews(issues: list[Issue]) -> list[Issue]:
    """Кілька невпевнено прочитаних слів одного абзацу — один пункт «подивитись»."""
    grouped: dict[int, list[Issue]] = {}
    rest: list[Issue] = []
    for issue in issues:
        if issue.kind == "review" and issue.paragraph is not None:
            grouped.setdefault(issue.paragraph, []).append(issue)
        else:
            rest.append(issue)
    for paragraph, items in grouped.items():
        if len(items) == 1:
            rest.append(items[0])
            continue
        sample = items[:4]
        examples = "; ".join(f"«{item.actual}» має бути «{item.expected}»" for item in sample)
        tail = f" Ще {len(items) - 4}." if len(items) > 4 else ""
        rest.append(
            Issue(
                kind="review",
                severity="warning",
                expected=" ; ".join(item.expected for item in sample),
                actual=" ; ".join(item.actual for item in sample),
                message=(
                    f"Подивіться абзац очима: {len(items)} слів прочитано невпевнено. "
                    f"Наприклад: {examples}.{tail} Якщо на макеті справді написано інакше — це помилка друку."
                ),
                bbox=_boxes_of(items),
                paragraph=paragraph,
                token_keys=_keys_of(items),
            )
        )
    missed: dict[tuple[str, int], list[Issue]] = {}
    folded: list[Issue] = []
    for issue in rest:
        if issue.kind in {"missing", "unread"} and issue.severity == "warning" and issue.paragraph is not None:
            missed.setdefault((issue.kind, issue.paragraph), []).append(issue)
        else:
            folded.append(issue)
    for (kind, paragraph), items in missed.items():
        if len(items) == 1:
            folded.append(items[0])
            continue
        names = ", ".join(f"«{_short(item.expected, 40)}»" for item in items[:6])
        if kind == "unread":
            message = f"{_UNREAD_LEAD}: {names}."
        else:
            message = f"Подивіться, чи є на макеті ці слова: {names}. Програма їх не прочитала."
        folded.append(
            Issue(
                kind=kind,
                severity="warning",
                expected=" ; ".join(item.expected for item in items[:6]),
                actual="—",
                message=message,
                paragraph=paragraph,
                bbox=_boxes_of(items),
                token_keys=_keys_of(items),
            )
        )
    return folded


def _keys_of(items: list[Issue]) -> list[tuple[int, int]]:
    keys: list[tuple[int, int]] = []
    for item in items:
        for key in item.token_keys:
            if key not in keys:
                keys.append(key)
    return keys


def _boxes_of(items: list[Issue]):
    """Одна рамка, якщо всі місця поруч. Інакше жодної: не показувати чуже слово."""
    boxes = [item.bbox for item in items if item.bbox]
    if not boxes:
        return None
    if len(boxes) == 1:
        return boxes[0]
    union = _union(boxes)
    if union[3] > max(box[3] for box in boxes) * 3:
        return None
    return union


def _present_paragraphs(issues: list[Issue], blocks: list[OcrBlock], reference: ReferenceDoc) -> list[Issue]:
    """Абзац, який на макеті є, але прочитаний криво, не називаємо відсутнім і не дублюємо як зайвий."""
    fold_set = {_fold_norm(token.norm) for token in reference.tokens if len(token.norm) >= 4}
    words = [word for block in blocks for word in block.words]
    page_norms = [word.norm for word in words if len(word.norm) >= 4]
    kept: list[Issue] = []
    for issue in issues:
        if issue.kind == "extra" and _echoes(issue.actual, fold_set):
            continue
        looked = issue.kind in {"missing", "unread"} and (
            issue.severity == "critical" or issue.kind == "unread" or issue.message.startswith(_PARAGRAPH_NOT_FOUND)
        )
        if looked:
            page_numbers = re.findall(r"(?:е\d{3,4}|\d+,\d+|\d{3,})", " ".join(page_norms))
            promoted = False
            for number in re.findall(r"(?:е\d{3,4}|\d+,\d+|\d{3,})", normalize_token(issue.expected)):
                close = _one_digit_off(number, page_numbers)
                if not close or not ("," in number or len(number) >= 4):
                    continue
                issue.kind = "number"
                issue.severity = "critical"
                issue.expected = number
                issue.actual = close
                issue.message = f"Виправте число. Зараз на макеті: «{close}». Має бути: «{number}»."
                promoted = True
                break
            # Цілий непрочитаний абзац, чиї слова на сторінці є, — це криве читання, не діра.
            # Діру між двома ясними словами одного рядка так не знімаємо: її вже бачили.
            if not promoted and issue.kind == "unread" and _echoes(issue.expected, set(), page_norms):
                issue.severity = "warning"
                issue.kind = "review"
                issue.message = (
                    "Цей текст на макеті є, але прочитаний з помилками. "
                    f"Звірте абзац очима з еталоном: «{_short(issue.expected, 180)}»."
                )
        kept.append(issue)
    return kept


def _echoes(text: str, known: set[str], fuzzy: list[str] | None = None) -> bool:
    tokens = [normalize_token(piece) for piece in text.split()]
    tokens = [token for token in tokens if len(token) >= 5]
    if len(tokens) < 3:
        return False
    hits = 0
    for token in tokens:
        folded = _fold_norm(token)
        if folded in known or (fuzzy and any(folded == _fold_norm(item) or similarity(token, item) >= 0.62 for item in fuzzy)):
            hits += 1
    return hits / len(tokens) >= 0.4


def _drop_duplicate_messages(issues: list[Issue]) -> None:
    seen = set()
    kept = []
    for issue in issues:
        key = (issue.kind, issue.expected[:180], issue.actual[:180])
        if key in seen:
            continue
        seen.add(key)
        kept.append(issue)
    issues[:] = kept


def empty_result(image_path: str, reference: ReferenceDoc, size: tuple[int, int]) -> AuditResult:
    return AuditResult(
        image_path=image_path,
        reference_path=reference.path,
        image_size=size,
        reference=reference,
        blocks=[],
        issues=[],
        stats=Stats(),
    )

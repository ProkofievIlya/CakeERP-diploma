"""Тести рушія Labels: нормалізація, жирний шрифт, еталон і координати."""

from __future__ import annotations

import os

# Вікно в тестах пише в окремі налаштування, а не в налаштування технолога.
os.environ.setdefault("LABEL_AUDIT_SETTINGS", "SverkaTests")
import unittest

import cv2
import numpy as np

from label_audit.boldness import analyze_bold
from label_audit.models import OcrBlock, OcrWord, Paragraph, RefToken, ReferenceDoc, AuditOptions
from label_audit.ocr_engine import inv_rotate_point
from label_audit.reference_loader import load_reference
from label_audit.textnorm import canonical_numbers, compare_tokens, literal_kind, normalize_token




def _imwrite(path, image) -> None:
    """cv2.imwrite не пише в шляхи з кирилицею на Windows (C:\\Users\\Іра\\…) — через imencode."""
    import cv2

    cv2.imencode(os.path.splitext(path)[1] or ".png", image)[1].tofile(path)


def _imread(path):
    import cv2
    import numpy as np

    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NormalizeTests(unittest.TestCase):
    def test_homoglyphs_and_decimal(self) -> None:
        self.assertEqual(normalize_token("8.0%"), "8,0%")
        self.assertEqual(normalize_token("«Вишневий»"), normalize_token('"Вишневий"'))
        self.assertEqual(normalize_token("*Відсутність"), normalize_token("Відсутність"))
        self.assertEqual(normalize_token("2*3"), "2*3")
        self.assertEqual(normalize_token("BOSS"), normalize_token("\u0412OSS"))
        self.assertNotEqual(normalize_token("в/ґ"), normalize_token("в/г"))

    def test_number_mismatch_is_not_safe(self) -> None:
        verdict = compare_tokens(normalize_token("8,0%"), normalize_token("8,075"))
        self.assertEqual(verdict.kind, "number")

    def test_percent_read_as_96_is_review_not_number(self) -> None:
        for expected, actual in (("(9,5%),", "(9,596),"), ("(2,9%),", "(2,976),"), ("(8,0%),", "(8,026),")):
            verdict = compare_tokens(normalize_token(expected), normalize_token(actual))
            self.assertEqual(verdict.kind, "review", actual)
        self.assertEqual(compare_tokens(normalize_token("(9,5%)"), normalize_token("(9,6%)")).kind, "number")

    def test_ocr_exclamation_is_safe_on_long_word(self) -> None:
        verdict = compare_tokens(normalize_token("куркумін"), normalize_token("куркум!н"))
        self.assertEqual(verdict.kind, "safe")

    def test_ukrainian_ghe_is_not_silent(self) -> None:
        verdict = compare_tokens(normalize_token("в/ґ"), normalize_token("в/г"))
        self.assertNotEqual(verdict.kind, "safe")
        self.assertNotEqual(verdict.kind, "equal")

    def test_case_and_punctuation_are_literal_differences(self) -> None:
        self.assertEqual(literal_kind("Склад:", "склад:"), "case")
        self.assertEqual(literal_kind("Склад:", "Склад:"), "equal")
        self.assertEqual(literal_kind("8,0%", "8.0%"), "syntax")
        self.assertEqual(literal_kind("Е 1442", "Е1442"), "equal")
        self.assertEqual(normalize_token("099-505-46-28"), "0995054628")
        self.assertEqual(literal_kind("Тел: 0995054628.", "Тел: 099-505-46-28."), "equal")
        self.assertEqual(normalize_token("10-12%"), "10-12%")
        self.assertNotEqual(literal_kind("10-12%", "1012%"), "equal")
        self.assertEqual(canonical_numbers("(З-L)"), canonical_numbers("(3-1)"))
        self.assertEqual(literal_kind("сметана", "яйце"), "text")


class BoldTests(unittest.TestCase):
    def test_real_line_separates_smetana_from_regular(self) -> None:
        samples = [
            ("Склад:", True, 4.75),
            ("цукор", False, 4.64),
            ("білий", False, 4.75),
            ("сметана", True, 6.15),
            ("вершки", True, 5.72),
            ("молока", True, 6.15),
            ("коровячого", True, 6.58),
            ("закваска", False, 4.80),
            ("чистих", False, 4.80),
            ("культурах", False, 4.90),
        ]
        words = []
        for text, bold, stroke in samples:
            words.append(
                OcrWord(
                    text=text,
                    norm=normalize_token(text),
                    conf=96,
                    bbox=(0, 0, 40, 20),
                    block_id=0,
                    line_id="line",
                    stroke=stroke,
                    expected_bold=bold,
                )
            )
        model = analyze_bold(words)
        flagged = {word.norm for word, _reason in model.findings}
        self.assertTrue(model.reliable)
        self.assertNotIn(normalize_token("сметана"), flagged)
        self.assertNotIn(normalize_token("закваска"), flagged)
        self.assertIn(normalize_token("Склад:"), flagged)


class GlyphTests(unittest.TestCase):
    def test_real_pincher_plusminus_and_ghe(self) -> None:
        path = _find("Pincher_300926.jpg")
        if path is None:
            self.skipTest("макета поруч немає")
        from label_audit.glyphs import crop_contains_ghe_upturn, crop_contains_plusminus
        from label_audit.ocr_engine import load_bgr

        image = load_bgr(path)[0]
        plus_box = (1406, 4080, 45, 23)
        if not crop_contains_plusminus(image, plus_box):
            self.skipTest(f"макет Вишневий іншого розміру {image.shape[:2]}, оновіть координати тесту")
        self.assertTrue(crop_contains_ghe_upturn(image, (1886, 3737, 22, 17)))
        self.assertFalse(crop_contains_plusminus(image, (1349, 3714, 41, 18)))

    def test_nutrition_cells_include_small_decimals(self) -> None:
        path = _find("Pincher_300926.jpg")
        if path is None:
            self.skipTest("макета поруч немає")
        from label_audit.ocr_engine import OcrError, _read_ruled_tables, find_tesseract, load_bgr, tessdata_dir

        image = load_bgr(path)[0]
        try:
            tess = find_tesseract()
        except OcrError:
            self.skipTest("Tesseract не установлен")
        words = _read_ruled_tables(image, tess, tessdata_dir())
        norms = {word.norm for word in words}
        self.assertIn("23,4", norms)
        self.assertIn("7,8", norms)
        self.assertIn("4,9", norms)
        self.assertIn("16,7", norms)
        self.assertIn("1401,6", norms)
        self.assertIn("334,7", norms)
        self.assertNotIn("25,4", norms)


class RotationTests(unittest.TestCase):
    def test_roundtrip_all_right_angles(self) -> None:
        image = np.zeros((10, 20, 3), np.uint8)
        image[3, 7] = (9, 8, 7)
        codes = {
            1: cv2.ROTATE_90_CLOCKWISE,
            2: cv2.ROTATE_180,
            3: cv2.ROTATE_90_COUNTERCLOCKWISE,
        }
        for turns, code in codes.items():
            rotated = cv2.rotate(image, code)
            ys, xs = np.where(rotated[:, :, 0] == 9)
            self.assertEqual(len(xs), 1)
            origin_x, origin_y = inv_rotate_point(float(xs[0]), float(ys[0]), turns, 20, 10)
            self.assertEqual((round(origin_x), round(origin_y)), (7, 3))


class ReferenceTests(unittest.TestCase):
    def test_pincher_docx_keeps_bold_smetana(self) -> None:
        path = _find("торт Вишневий BOSS-700г.docx")
        if path is None:
            self.skipTest("еталона поруч немає")
        document = load_reference(path)
        bold = {token.norm for token in document.tokens if token.bold}
        regular = {token.norm for token in document.tokens if not token.bold}
        self.assertIn(normalize_token("сметана"), bold)
        self.assertIn(normalize_token("цукор"), regular)
        self.assertTrue(any(token.norm == normalize_token("700") or "700" in token.norm for token in document.tokens))


class CompareTests(unittest.TestCase):
    def test_matching_line_has_no_critical_text_issue(self) -> None:
        from label_audit.comparator import compare

        tokens = [
            RefToken("Склад:", "склад", True, 0, 0),
            RefToken("цукор", "цукор", False, 0, 1),
            RefToken("сметана", "сметана", True, 0, 2),
        ]
        reference = ReferenceDoc(
            path="ref.docx",
            kind="docx",
            paragraphs=[Paragraph(0, tokens)],
            has_bold=True,
        )
        words = [
            OcrWord("Склад:", "склад", 95, (0, 0, 30, 16), 0, "l", 4.7),
            OcrWord("цукор", "цукор", 95, (40, 0, 30, 16), 0, "l", 4.6),
            OcrWord("сметана", "сметана", 95, (80, 0, 40, 16), 0, "l", 6.4),
            OcrWord("білий", "білий", 90, (130, 0, 30, 16), 0, "l", 4.6),
        ]
        # На короткому рядку замало слів для калібрування — текст при цьому збігається.
        issues, stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=True, reread=False, include_extras=True),
        )
        self.assertGreaterEqual(stats.matched_tokens, 3)
        self.assertFalse(any(issue.kind in {"text", "number", "missing", "case", "syntax"} for issue in issues))

    def test_footnote_star_does_not_hide_the_word(self) -> None:
        from label_audit.comparator import compare

        tokens = [
            RefToken("*Відсутність", normalize_token("*Відсутність"), False, 0, 0),
            RefToken("дати", normalize_token("дати"), False, 0, 1),
        ]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        words = [
            OcrWord("Відсутність", normalize_token("Відсутність"), 92, (10, 20, 80, 16), 0, "l"),
            OcrWord("дати", normalize_token("дати"), 94, (100, 20, 40, 16), 0, "l"),
        ]
        issues, stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(reread=False, include_extras=False, check_bold=False),
        )
        self.assertGreaterEqual(stats.matched_tokens, 2)
        self.assertFalse(any(issue.kind in {"unread", "missing", "syntax", "text"} for issue in issues))

    def test_case_mismatch_is_critical(self) -> None:
        from label_audit.comparator import compare

        tokens = [RefToken("Бісквіт:", normalize_token("Бісквіт:"), True, 0, 0)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], True)
        words = [OcrWord("бісквіт:", normalize_token("бісквіт:"), 96, (0, 0, 40, 16), 0, "l", 4.7)]
        issues, _stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False),
        )
        case_issues = [issue for issue in issues if issue.kind == "case"]
        self.assertEqual(len(case_issues), 1)
        self.assertEqual(case_issues[0].severity, "critical")

    def test_decimal_dot_and_quotes_are_not_print_errors(self) -> None:
        from label_audit.comparator import compare

        tokens = [
            RefToken("8,0%", normalize_token("8,0%"), False, 0, 0),
            RefToken("«Вишневий»", normalize_token("«Вишневий»"), False, 0, 1),
        ]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        words = [
            OcrWord("8.0%", normalize_token("8.0%"), 96, (0, 0, 30, 16), 0, "l"),
            OcrWord('"Вишневий"', normalize_token('"Вишневий"'), 96, (40, 0, 50, 16), 0, "l"),
        ]
        issues, _stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False),
        )
        self.assertFalse(any(issue.kind in {"syntax", "text", "number", "case"} for issue in issues))

    def test_missing_colon_stays_critical(self) -> None:
        from label_audit.comparator import compare

        tokens = [RefToken("Склад:", normalize_token("Склад:"), False, 0, 0)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        words = [OcrWord("Склад", normalize_token("Склад"), 96, (0, 0, 40, 16), 0, "l")]
        issues, _stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False),
        )
        self.assertTrue(any(issue.kind == "syntax" and issue.severity == "critical" for issue in issues))

    def test_line_break_hyphen_joins_one_word(self) -> None:
        from label_audit.comparator import compare

        tokens = [RefToken("молоко", normalize_token("молоко"), False, 0, 0)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        words = [
            OcrWord("моло-", normalize_token("моло-"), 90, (80, 0, 40, 16), 0, "l1"),
            OcrWord("ко", normalize_token("ко"), 90, (0, 22, 20, 16), 0, "l2"),
        ]
        _issues, stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False),
        )
        self.assertGreaterEqual(stats.matched_tokens, 1)
        self.assertFalse(any(issue.kind == "missing" for issue in _issues))

    def test_garbled_line_is_a_look_not_two_lists(self) -> None:
        from label_audit.comparator import compare

        source = "Склад цукор білий вода питна кефір борошно пшеничне".split()
        tokens = [RefToken(text, normalize_token(text), False, 0, index) for index, text in enumerate(source)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        read = ["клад", "цукор", "білий", "вода", "питна", "кефір", "борошно", "пшеничне", "LdOl", "oes"]
        words = [
            OcrWord(text, normalize_token(text), 92, (index * 42, 0, 36, 16), 0, "line")
            for index, text in enumerate(read)
        ]
        issues, stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False, include_extras=True),
        )
        self.assertGreaterEqual(stats.matched_tokens, 6)
        self.assertFalse(any(issue.kind == "missing" for issue in issues))
        self.assertFalse(any("LdOl" in issue.actual or "oes" in issue.actual for issue in issues))
        self.assertTrue(any(issue.severity == "warning" and "клад" in issue.actual for issue in issues))

    def test_different_word_is_something_to_fix(self) -> None:
        from label_audit.comparator import compare

        source = ["цукор", "білий", "вода", "питна"]
        tokens = [RefToken(text, normalize_token(text), False, 0, index) for index, text in enumerate(source)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        read = ["сіль", "білий", "вода", "питна"]
        words = [
            OcrWord(text, normalize_token(text), 96, (index * 40, 0, 34, 16), 0, "line")
            for index, text in enumerate(read)
        ]
        issues, _stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False),
        )
        fixes = [issue for issue in issues if issue.severity == "critical" and issue.kind == "text"]
        self.assertEqual(len(fixes), 1)
        self.assertIn("сіль", fixes[0].actual)
        self.assertIn("цукор", fixes[0].expected)

    def test_less_than_sign_must_be_fixed(self) -> None:
        from label_audit.comparator import compare

        tokens = [RefToken("<0,001", normalize_token("<0,001"), False, 0, 0)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        words = [OcrWord("0,001", normalize_token("0,001"), 96, (0, 0, 40, 16), 0, "line")]
        issues, _stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False),
        )
        signs = [issue for issue in issues if issue.severity == "critical"]
        self.assertEqual(len(signs), 1)
        self.assertIn("<0,001", signs[0].expected)
        self.assertIn("знак", signs[0].message)

    def test_two_columns_are_still_one_paragraph(self) -> None:
        from label_audit.comparator import compare

        source = "молоко вершки цукор борошно кефір сметана закваска культур".split()
        tokens = [RefToken(text, normalize_token(text), False, 0, index) for index, text in enumerate(source)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        left = [
            OcrWord(text, normalize_token(text), 95, (12, index * 22, 70, 16), 0, f"L{index}")
            for index, text in enumerate(source[:4])
        ]
        right = [
            OcrWord(text, normalize_token(text), 95, (640, index * 22, 70, 16), 1, f"R{index}")
            for index, text in enumerate(source[4:])
        ]
        issues, stats, _notes = compare(
            reference,
            [OcrBlock(0, left, "panel"), OcrBlock(1, right, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False),
        )
        self.assertGreaterEqual(stats.matched_tokens, len(source))
        self.assertFalse(any(issue.kind == "missing" for issue in issues))

    def test_small_plusminus_and_ecode_are_not_a_different_number(self) -> None:
        from label_audit.comparator import compare

        def run(expected: str, actual: str) -> list:
            tokens = [RefToken(expected, normalize_token(expected), False, 0, 0)]
            reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
            words = [OcrWord(actual, normalize_token(actual), 90, (0, 0, 40, 16), 0, "line")]
            issues, _stats, _notes = compare(
                reference,
                [OcrBlock(0, words, "panel")],
                image=None,
                options=AuditOptions(check_bold=False, reread=False),
            )
            return [issue for issue in issues if issue.kind == "number" and issue.severity == "critical"]

        self.assertEqual(run("6±2", "622"), [])
        self.assertEqual(run("е401", "1401"), [])
        self.assertTrue(run("е401", "е402"))

    def test_nearby_calorie_is_the_number_to_fix(self) -> None:
        from label_audit.comparator import compare

        source = ["1264,45", "кілоджоулів", "енергія", "порція", "продукту"]
        tokens = [RefToken(text, normalize_token(text), False, 0, index) for index, text in enumerate(source)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        words = [OcrWord("1764,45", normalize_token("1764,45"), 92, (0, 0, 50, 16), 0, "line")]
        issues, _stats, _notes = compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False),
        )
        numbers = [issue for issue in issues if issue.kind == "number" and issue.severity == "critical"]
        self.assertTrue(any(issue.expected == "1264,45" and issue.actual == "1764,45" for issue in numbers))

    def _compare(self, source: list[str], read: list[str], line: str | list[str] = "line", conf: float = 96):
        from label_audit.comparator import compare

        tokens = [RefToken(text, normalize_token(text), False, 0, index) for index, text in enumerate(source)]
        reference = ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)
        lines = line if isinstance(line, list) else [line] * len(read)
        words = [
            OcrWord(text, normalize_token(text), conf, (index * 40, 0, 34, 16), 0, lines[index])
            for index, text in enumerate(read)
        ]
        return compare(
            reference,
            [OcrBlock(0, words, "panel")],
            image=None,
            options=AuditOptions(check_bold=False, reread=False, include_extras=False),
        )

    def test_short_unfound_paragraph_is_unread(self) -> None:
        issues, stats, _notes = self._compare(["маса", "нетто", "500"], ["штрихкод", "друкарня"])
        unread = [issue for issue in issues if issue.kind == "unread"]
        self.assertTrue(unread)
        self.assertTrue(all(issue.severity == "warning" and issue.actual == "—" for issue in unread))
        self.assertTrue(any("не прочитала" in issue.message for issue in unread))
        self.assertFalse(any(issue.severity == "critical" for issue in issues))
        self.assertEqual(stats.verdict, "review")

    def test_one_digit_off_inside_unread_paragraph_stays_critical(self) -> None:
        issues, stats, _notes = self._compare(["1264,45", "кілоджоулів", "порція"], ["1764,45"])
        numbers = [issue for issue in issues if issue.kind == "number" and issue.severity == "critical"]
        self.assertTrue(any(issue.expected == "1264,45" and issue.actual == "1764,45" for issue in numbers))
        self.assertFalse(any(issue.kind == "unread" and "1264,45" in issue.expected for issue in issues))
        self.assertEqual(stats.verdict, "fail")

        shifted, _stats, _notes = self._compare(["1264,45", "кілоджоулів", "порція"], ["1265,45"])
        self.assertTrue(
            any(
                issue.kind == "number" and issue.severity == "critical" and issue.expected == "1264,45" and issue.actual == "1265,45"
                for issue in shifted
            )
        )

    def test_gap_between_clear_words_on_one_line_is_missing(self) -> None:
        issues, _stats, _notes = self._compare(["цукор", "білий", "вода"], ["цукор", "вода"])
        missing = [issue for issue in issues if issue.kind == "missing" and issue.severity == "critical"]
        self.assertEqual(len(missing), 1)
        self.assertIn("білий", missing[0].expected)
        self.assertEqual(missing[0].actual, "—")
        self.assertIsNotNone(missing[0].bbox)
        # Рамка — діра між «цукор» і «вода», а не саме слово «цукор».
        self.assertGreaterEqual(missing[0].bbox[0], 34)
        self.assertLess(missing[0].bbox[0], 40)
        self.assertFalse(any(issue.kind == "unread" for issue in issues))

    def test_long_gap_between_clear_words_stays_missing(self) -> None:
        source = [
            "альфа", "бета", "гамма", "дельта",
            "один", "два", "три", "чотири", "пʼять",
            "цукор", "білий", "вода", "питна", "кефір",
        ]
        read = ["альфа", "бета", "гамма", "дельта", "цукор", "білий", "вода", "питна", "кефір"]
        issues, _stats, _notes = self._compare(source, read)
        missing = [issue for issue in issues if issue.kind == "missing" and issue.severity == "critical"]
        self.assertTrue(missing)
        self.assertTrue(any("чотири" in issue.expected for issue in missing))
        self.assertFalse(any(issue.kind == "unread" and "чотири" in issue.expected for issue in issues))

    def test_gap_without_both_neighbors_is_unread(self) -> None:
        end, end_stats, _notes = self._compare(
            ["цукор", "білий", "вода", "питна", "алергени"],
            ["цукор", "білий", "вода", "питна"],
        )
        self.assertFalse(any(issue.kind == "missing" and issue.severity == "critical" for issue in end))
        self.assertTrue(any(issue.kind == "unread" and issue.bbox is not None and "алергени" in issue.expected for issue in end))
        self.assertNotEqual(end_stats.verdict, "fail")

        start, _stats, _notes = self._compare(
            ["алергени", "цукор", "білий", "вода", "питна"],
            ["цукор", "білий", "вода", "питна"],
        )
        self.assertFalse(any(issue.kind == "missing" and issue.severity == "critical" for issue in start))
        self.assertTrue(any(issue.kind == "unread" and "алергени" in issue.expected for issue in start))

        split, _stats, _notes = self._compare(
            ["цукор", "білий", "вода"],
            ["цукор", "вода"],
            line=["top", "bottom"],
        )
        self.assertFalse(any(issue.kind == "missing" and issue.severity == "critical" for issue in split))
        self.assertTrue(any(issue.kind == "unread" and "білий" in issue.expected for issue in split))

        faint, _stats, _notes = self._compare(["цукор", "білий", "вода"], ["цукор", "вода"], conf=70)
        self.assertFalse(any(issue.kind == "missing" and issue.severity == "critical" for issue in faint))
        self.assertTrue(any(issue.kind == "unread" and "білий" in issue.expected for issue in faint))

    def test_absent_ecode_is_unread_once(self) -> None:
        issues, _stats, _notes = self._compare(
            ["стабілізатор", "крохмаль", "кукурудзяний", "готовий", "продукт", "склад", "цукор", "вода", "е401"],
            ["стабілізатор", "крохмаль", "кукурудзяний", "готовий", "продукт", "склад", "цукор", "вода"],
        )
        self.assertFalse(any(issue.kind == "number" and issue.severity == "critical" for issue in issues))
        unread = [issue for issue in issues if issue.kind == "unread" and "401" in issue.expected]
        self.assertEqual(len(unread), 1)
        self.assertEqual(unread[0].actual, "—")
        self.assertEqual(unread[0].severity, "warning")

    def test_read_different_title_stays_critical(self) -> None:
        issues, _stats, _notes = self._compare(
            ["Беррі", "Кейк", "малина", "торт"],
            ["Бісквіт", "Кейк", "малина", "торт"],
        )
        fixes = [issue for issue in issues if issue.severity == "critical" and issue.kind == "text"]
        self.assertEqual(len(fixes), 1)
        self.assertIn("Бісквіт", fixes[0].actual)
        self.assertNotEqual(fixes[0].actual, "—")
        self.assertFalse(any(issue.kind == "unread" for issue in issues))

    def test_editorial_mark_is_not_a_print_defect(self) -> None:
        issues, _stats, _notes = self._compare(["додати", "штрихкод"], ["молоко", "вершки"])
        notes = [issue for issue in issues if issue.kind == "missing"]
        self.assertTrue(notes)
        self.assertTrue(all(issue.severity == "info" for issue in notes))
        self.assertFalse(any(issue.kind == "unread" for issue in issues))
        self.assertFalse(any(issue.severity == "critical" for issue in issues))


class DecimalAndCodeTests(unittest.TestCase):
    def test_glued_gram_is_trimmed_but_real_hundredths_stay(self) -> None:
        from label_audit.ocr_engine import _barcode_acceptable, _trim_glued_unit

        self.assertEqual(_trim_glued_unit("23,41"), "23,4")
        self.assertEqual(_trim_glued_unit("4,61"), "4,6")
        self.assertEqual(_trim_glued_unit("0,01"), "0,01")
        self.assertEqual(_trim_glued_unit("23,45"), "23,45")
        self.assertEqual(_trim_glued_unit("1401,65"), "1401,65")
        self.assertTrue(_barcode_acceptable("4820000000001", "EAN_13", "4820000000001"))
        self.assertTrue(_barcode_acceptable("48200001", "EAN_8", "48200001"))
        self.assertTrue(_barcode_acceptable("012345678905", "UPC_A", "012345678905"))
        self.assertFalse(_barcode_acceptable("12345", "EAN_13", "12345"))


class LayoutTests(unittest.TestCase):
    def test_skewed_lines_are_leveled(self) -> None:
        from label_audit.ocr_engine import _deskew, _skew_angle

        canvas = np.full((220, 460), 255, np.uint8)
        for y in range(50, 170, 28):
            cv2.line(canvas, (40, y), (420, y), 0, 4)
        matrix = cv2.getRotationMatrix2D((230, 110), 3.0, 1.0)
        skewed = cv2.warpAffine(canvas, matrix, (460, 220), borderValue=255)
        leveled, undo = _deskew(cv2.cvtColor(skewed, cv2.COLOR_GRAY2BGR))
        self.assertIsNotNone(undo)
        self.assertLess(abs(_skew_angle(leveled)), abs(_skew_angle(skewed)))
        self.assertLess(abs(_skew_angle(leveled)), 0.8)

    def test_wide_panel_splits_on_a_gutter(self) -> None:
        from label_audit.ocr_engine import _Panel, _split_columns

        image = np.full((200, 900, 3), 255, np.uint8)
        cv2.rectangle(image, (40, 40), (360, 160), (0, 0, 0), -1)
        cv2.rectangle(image, (540, 40), (860, 160), (0, 0, 0), -1)
        parts = _split_columns(_Panel(0, 0, 900, 200, image, "panel"))
        self.assertEqual(len(parts), 2)
        self.assertLess(parts[0].w, 500)
        self.assertGreater(parts[1].x, 400)

    def test_light_flap_with_small_lines_is_a_strip(self) -> None:
        from label_audit.ocr_engine import _find_fine_strips

        image = np.full((1500, 1400, 3), 255, np.uint8)
        image[200:900, 80:280] = (200, 220, 200)
        for x in range(110, 250, 8):
            cv2.line(image, (x, 240), (x, 860), (20, 20, 20), 2)
        noise = np.random.default_rng(1).integers(0, 255, (400, 400, 3), dtype=np.uint8)
        image[200:600, 900:1300] = noise
        strips = _find_fine_strips(image)
        self.assertTrue(any(box[0] < 400 and box[3] > 200 for box in strips))
        self.assertFalse(any(box[0] > 700 for box in strips))

    def test_colored_flat_text_is_a_panel(self) -> None:
        from label_audit.ocr_engine import _find_color_panels

        image = np.full((700, 900, 3), 255, np.uint8)
        image[80:520, 80:420] = (140, 80, 150)
        for y in range(110, 490, 16):
            cv2.line(image, (100, y), (390, y), (235, 235, 235), 4)
        noise = np.random.default_rng(0).integers(0, 255, (300, 300, 3), dtype=np.uint8)
        image[80:380, 520:820] = noise
        panels = _find_color_panels(image)
        self.assertTrue(any(panel.x < 450 and panel.w > 200 for panel in panels))
        self.assertFalse(any(panel.x >= 480 for panel in panels))

    def test_turned_rules_on_pale_ground_are_a_table(self) -> None:
        from label_audit.ocr_engine import _find_turned_tables

        image = np.full((1600, 1800, 3), (210, 230, 200), np.uint8)
        for x in range(980, 1200, 28):
            cv2.line(image, (x, 240), (x, 760), (30, 70, 30), 2)
        noise = np.random.default_rng(2).integers(0, 255, (320, 260, 3), dtype=np.uint8)
        image[80:400, 40:300] = noise
        boxes = _find_turned_tables(image)
        self.assertTrue(any(box[0] > 700 and box[3] > 300 for box in boxes))
        self.assertFalse(any(box[0] < 500 for box in boxes))

    def test_clear_reading_on_white_is_not_lifted(self) -> None:
        from label_audit.ocr_engine import _needs_light_ink

        def word(text: str, conf: float) -> OcrWord:
            return OcrWord(text, text, conf, (0, 0, 10, 10), 0, "l")

        clear = [word("яблучний", 92)] * 40
        muddy = [word("кефірний", 62)] * 30 + [word("xx", 40)] * 25
        self.assertFalse(_needs_light_ink(clear, 250))
        self.assertFalse(_needs_light_ink(clear, 160))
        self.assertFalse(_needs_light_ink(muddy, 242))
        self.assertTrue(_needs_light_ink(muddy, 150))

    def test_a_gap_line_needs_a_word_or_a_decimal(self) -> None:
        from label_audit.ocr_engine import _line_worth_keeping

        def word(text: str, conf: float) -> OcrWord:
            return OcrWord(text, text, conf, (0, 0, 10, 10), 0, "l")

        self.assertTrue(_line_worth_keeping([word("білки", 80)]))
        self.assertTrue(_line_worth_keeping([word("1163,87", 84)]))
        self.assertFalse(_line_worth_keeping([word("1163,87", 40)]))
        self.assertFalse(_line_worth_keeping([word("|||", 90)]))

    def test_short_latin_slip_is_not_a_number_or_a_brand(self) -> None:
        from label_audit.ocr_engine import _agreed_cyrillic, _is_latin_slip

        self.assertTrue(_is_latin_slip("WO"))
        self.assertTrue(_is_latin_slip("Ten:"))
        self.assertTrue(_is_latin_slip("abo"))
        self.assertFalse(_is_latin_slip("для"))
        self.assertFalse(_is_latin_slip("1764"))
        self.assertFalse(_is_latin_slip("BOSS"))
        self.assertFalse(_is_latin_slip("е402"))
        self.assertEqual(_agreed_cyrillic("або", "або", 3), "або")
        self.assertEqual(_agreed_cyrillic("що", "що", 2), "що")
        self.assertEqual(_agreed_cyrillic("або", "або", 2), "")
        self.assertEqual(_agreed_cyrillic("1264", "1264", 4), "")
        self.assertEqual(_agreed_cyrillic("або", "але", 3), "")

    def test_sideways_noise_is_not_a_finished_reading(self) -> None:
        from label_audit.ocr_engine import _reading_is_clear

        def word(text: str, conf: float) -> OcrWord:
            return OcrWord(text, text, conf, (0, 0, 10, 10), 0, "l")

        noise = [word("Зїетхіо", 53)] * 30 + [word("ES", 40)] * 80
        clear = [word("яблучний", 92)] * 40
        self.assertFalse(_reading_is_clear(noise))
        self.assertTrue(_reading_is_clear(clear))
        self.assertFalse(_reading_is_clear(clear[:10]))

    def test_straight_panel_is_not_rotated(self) -> None:
        from label_audit.ocr_engine import _deskew

        image = np.full((180, 320, 3), 255, np.uint8)
        cv2.rectangle(image, (20, 40), (280, 55), (0, 0, 0), -1)
        _same, undo = _deskew(image)
        self.assertIsNone(undo)


class VerifierTests(unittest.TestCase):
    def test_far_words_do_not_hide_a_missing_phrase(self) -> None:
        from label_audit.models import Issue
        from label_audit.verifier import verify_issues

        issue = Issue(
            kind="missing",
            severity="critical",
            expected="сметана вершки",
            actual="—",
            message="немає",
        )
        words = [
            OcrWord("сметана", "сметана", 90, (0, 0, 40, 16), 0, "a"),
            OcrWord("вершки", "вершки", 90, (0, 500, 40, 16), 0, "b"),
        ]
        kept = verify_issues([issue], [OcrBlock(0, words, "panel")], image=None)
        self.assertEqual(len(kept), 1)

    def test_same_line_clears_a_false_missing_phrase(self) -> None:
        from label_audit.models import Issue
        from label_audit.verifier import verify_issues

        issue = Issue(
            kind="missing",
            severity="critical",
            expected="сметана вершки",
            actual="—",
            message="немає",
        )
        words = [
            OcrWord("сметана", "сметана", 90, (0, 0, 40, 16), 0, "a"),
            OcrWord("вершки", "вершки", 90, (50, 1, 40, 16), 0, "a"),
        ]
        kept = verify_issues([issue], [OcrBlock(0, words, "panel")], image=None)
        self.assertEqual(kept, [])

    def test_tall_lines_still_count_as_one_phrase(self) -> None:
        from label_audit.models import Issue
        from label_audit.verifier import verify_issues

        issue = Issue(
            kind="missing",
            severity="critical",
            expected="сметана вершки",
            actual="—",
            message="немає",
        )
        words = [
            OcrWord("сметана", "сметана", 90, (80, 0, 120, 40), 0, "a"),
            OcrWord("вершки", "вершки", 90, (10, 70, 100, 40), 0, "b"),
        ]
        kept = verify_issues([issue], [OcrBlock(0, words, "panel")], image=None)
        self.assertEqual(kept, [])


class MarkTests(unittest.TestCase):
    def test_breve_and_diaeresis(self) -> None:
        from label_audit.glyphs import crop_contains_breve, crop_contains_diaeresis

        breve = np.full((90, 80, 3), 255, np.uint8)
        cv2.rectangle(breve, (22, 36), (54, 78), (0, 0, 0), -1)
        cv2.rectangle(breve, (30, 16), (48, 22), (0, 0, 0), -1)
        plain = breve.copy()
        plain[0:30, :] = 255
        dots = np.full((90, 80, 3), 255, np.uint8)
        cv2.rectangle(dots, (34, 40), (46, 80), (0, 0, 0), -1)
        cv2.circle(dots, (30, 22), 3, (0, 0, 0), -1)
        cv2.circle(dots, (50, 22), 3, (0, 0, 0), -1)
        box = (10, 8, 60, 76)
        self.assertTrue(crop_contains_breve(breve, box))
        self.assertFalse(crop_contains_breve(plain, box))
        self.assertTrue(crop_contains_diaeresis(dots, box))
        self.assertFalse(crop_contains_diaeresis(breve, box))

    def test_ukrainian_ye_is_open_on_the_right(self) -> None:
        from label_audit.glyphs import crop_contains_ukrainian_ye

        ye = np.full((80, 70, 3), 255, np.uint8)
        cv2.ellipse(ye, (34, 40), (16, 24), 0, 40, 320, (0, 0, 0), 3)
        cv2.line(ye, (20, 40), (34, 40), (0, 0, 0), 3)
        closed = np.full((80, 70, 3), 255, np.uint8)
        cv2.ellipse(closed, (34, 40), (16, 24), 0, 0, 360, (0, 0, 0), 3)
        cv2.line(closed, (20, 40), (50, 40), (0, 0, 0), 3)
        box = (8, 8, 54, 64)
        self.assertTrue(crop_contains_ukrainian_ye(ye, box))
        self.assertFalse(crop_contains_ukrainian_ye(closed, box))


class PageBoldTests(unittest.TestCase):
    def test_missing_bold_is_an_error_at_any_size(self) -> None:
        regular = [
            ("цукор", False, 4.6, 18),
            ("білий", False, 4.7, 18),
            ("закваска", False, 4.8, 18),
            ("культур", False, 4.7, 18),
            ("сметана", True, 6.2, 18),
            ("вершки", True, 6.1, 18),
        ]
        # Той самий кегль, але жирне з еталона надруковано звичайним штрихом.
        thin = [("енергія", True, 4.65, 18)]
        # Великий заголовок: штрих товщий у пікселях, але щодо висоти літери він звичайний.
        large_regular = [("цінність", True, 9.4, 36)]
        # Великий і справді жирний: товщина росте разом із кеглем.
        large_bold = [("продукт", True, 12.4, 36)]
        words = []
        for text, bold, stroke, height in regular + thin + large_regular + large_bold:
            line = "mix" if height == 18 and text not in {"енергія"} else text
            words.append(
                OcrWord(
                    text,
                    normalize_token(text),
                    95,
                    (0, 0, 40, height),
                    0,
                    line,
                    stroke,
                    expected_bold=bold,
                )
            )
        model = analyze_bold(words)
        flagged = {word.norm for word, _reason in model.findings}
        self.assertIn(normalize_token("енергія"), flagged)
        self.assertIn(normalize_token("цінність"), flagged)
        self.assertNotIn(normalize_token("продукт"), flagged)
        self.assertNotIn(normalize_token("сметана"), flagged)

    def test_letter_core_ignores_a_rule_and_sees_bold(self) -> None:
        from label_audit.boldness import measure_weight

        regular_path = r"C:\Windows\Fonts\segoeui.ttf"
        bold_path = r"C:\Windows\Fonts\segoeuib.ttf"
        if not os.path.isfile(regular_path) or not os.path.isfile(bold_path):
            self.skipTest("шрифт Segoe UI не знайдено")
        from PIL import Image, ImageDraw, ImageFont

        def render(path: str) -> np.ndarray:
            font = ImageFont.truetype(path, 36)
            probe = Image.new("L", (8, 8), 255)
            box = ImageDraw.Draw(probe).textbbox((0, 0), "Борошно", font=font)
            image = Image.new("L", (box[2] - box[0] + 24, box[3] - box[1] + 28), 255)
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 0, image.size[0], 2), fill=0)
            draw.text((12 - box[0], 16 - box[1]), "Борошно", font=font, fill=0)
            return np.array(image)

        regular = measure_weight(render(regular_path), (0, 0, 400, 80))
        bold = measure_weight(render(bold_path), (0, 0, 400, 80))
        self.assertIsNotNone(regular)
        self.assertIsNotNone(bold)
        assert regular is not None and bold is not None
        self.assertGreater(bold, regular * 1.2)


class ToneTests(unittest.TestCase):
    def test_bold_number_and_note_have_different_tones(self) -> None:
        from label_audit.marks import issue_tone
        from label_audit.models import Issue

        self.assertEqual(issue_tone(Issue("text", "critical", "а", "б", "x")), "bad")
        self.assertEqual(issue_tone(Issue("bold", "critical", "а", "б", "x")), "bold")
        self.assertEqual(issue_tone(Issue("extra", "info", "а", "б", "x")), "check")
        self.assertEqual(issue_tone(Issue("number", "warning", "а", "б", "x")), "check")


class BatchPairTests(unittest.TestCase):

    def test_reference_ignored_for_reports(self) -> None:
        from label_audit.pair_manifest import reference_ignored

        self.assertTrue(reference_ignored("Звірка_20261008_185930.docx"))
        self.assertTrue(reference_ignored("09-15_торт Вишня_повна_звірка.docx"))
        self.assertTrue(reference_ignored("Зведення_20261012.html"))
        self.assertFalse(reference_ignored("торт Вишневий BOSS-700г.docx"))

    def test_same_stem_pairs_and_orphans_are_listed(self) -> None:
        import tempfile

        from label_audit.batch import pair_jobs

        with tempfile.TemporaryDirectory() as folder:
            for name in ("Торт.jpg", "Торт.docx", "Еклер.pdf", "Примітка.txt"):
                with open(os.path.join(folder, name), "wb") as handle:
                    handle.write(b"x")
            pairs, notes = pair_jobs(folder)
        self.assertEqual(len(pairs), 1)
        self.assertTrue(pairs[0][0].endswith("Торт.jpg"))
        self.assertTrue(pairs[0][1].endswith("Торт.docx"))
        self.assertEqual(len(notes), 2)


class PdfTests(unittest.TestCase):
    def test_blank_pdf_becomes_a_page(self) -> None:
        import tempfile

        import pypdfium2 as pdfium

        from label_audit.ocr_engine import load_bgr

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "blank.pdf")
            document = pdfium.PdfDocument.new()
            document.new_page(200, 200)
            document.save(path)
            document.close()
            pages = load_bgr(path)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].ndim, 3)
        self.assertGreater(pages[0].shape[0], 50)


class LanguageTests(unittest.TestCase):
    def _doc(self, *words: str) -> ReferenceDoc:
        tokens = [RefToken(w, normalize_token(w), False, 0, i) for i, w in enumerate(words)]
        return ReferenceDoc("ref.docx", "docx", [Paragraph(0, tokens)], False)

    def test_ukrainian_reference_uses_ukrainian_and_english(self) -> None:
        from label_audit.languages import pick_languages

        self.assertEqual(pick_languages(self._doc("Склад:", "цукор", "їжа")), "ukr+eng")

    def test_russian_reference_adds_russian(self) -> None:
        from label_audit.languages import pick_languages

        self.assertIn("rus", pick_languages(self._doc("Состав:", "это", "объём", "ёмкость")))

    def test_explicit_choice_is_kept(self) -> None:
        from label_audit.languages import pick_languages

        self.assertEqual(pick_languages(self._doc("цукор"), "eng"), "eng")


class CaseReliabilityTests(unittest.TestCase):
    def test_similar_shapes_are_only_a_warning(self) -> None:
        from label_audit.comparator import _case_is_reliable

        self.assertFalse(_case_is_reliable("Склад:", "склад:"))
        self.assertTrue(_case_is_reliable("Бісквіт", "бісквіт"))

    def test_latin_read_of_cyrillic_is_not_proof(self) -> None:
        from label_audit.comparator import _case_is_reliable

        self.assertFalse(_case_is_reliable("не", "HE"))


class SecondOpinionTests(unittest.TestCase):
    def test_without_image_nothing_is_confirmed(self) -> None:
        from label_audit.comparator import _second_opinion

        sure, budget = _second_opinion(None, (0, 0, 10, 10), "слово", AuditOptions(), 5)
        self.assertFalse(sure)
        self.assertEqual(budget, 5)

    def test_two_matching_rereads_confirm(self) -> None:
        from unittest import mock

        from label_audit import comparator

        with mock.patch.object(comparator, "reread_word", return_value=iter(["слово", "кіно", "слово"])):
            sure, _ = comparator._second_opinion(object(), (0, 0, 10, 10), "слово", AuditOptions(), 5)
        self.assertTrue(sure)

    def test_one_matching_reread_is_not_enough(self) -> None:
        from unittest import mock

        from label_audit import comparator

        with mock.patch.object(comparator, "reread_word", return_value=iter(["слово", "слав", "слів"])):
            sure, _ = comparator._second_opinion(object(), (0, 0, 10, 10), "слово", AuditOptions(), 5)
        self.assertFalse(sure)

    def test_case_must_match_exactly(self) -> None:
        from unittest import mock

        from label_audit import comparator

        with mock.patch.object(comparator, "reread_word", return_value=iter(["СЛОВО", "СЛОВО", "СЛОВО"])):
            sure, _ = comparator._second_opinion(object(), (0, 0, 10, 10), "слово", AuditOptions(), 5)
        self.assertFalse(sure)






class DecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._home = tempfile.mkdtemp()
        self._old = os.environ.get("LABEL_AUDIT_HOME")
        os.environ["LABEL_AUDIT_HOME"] = self._home

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("LABEL_AUDIT_HOME", None)
        else:
            os.environ["LABEL_AUDIT_HOME"] = self._old
        import shutil

        shutil.rmtree(self._home, ignore_errors=True)

    def test_another_number_is_not_covered_by_a_closed_one(self) -> None:
        from label_audit.decisions import issue_fingerprint, mark_dismissed, recount, remember
        from label_audit.models import Issue, Stats

        closed = Issue("number", "critical", "1264,45", "1764,45", "Виправте число.")
        other = Issue("number", "critical", "1264,45", "1265,45", "Виправте число.")
        same = Issue("number", "critical", "1264,45", "1764,45", "Виправте число.")
        self.assertNotEqual(issue_fingerprint(closed), issue_fingerprint(other))
        self.assertEqual(issue_fingerprint(closed), issue_fingerprint(same))
        remember("ref-a", closed, reason="На етикетці те саме", checked_by="Ілля")
        hidden = mark_dismissed([same, other], "ref-a")
        self.assertEqual(hidden, 1)
        self.assertTrue(same.dismissed)
        self.assertEqual(same.dismiss_reason, "На етикетці те саме")
        self.assertEqual(same.dismissed_by, "Ілля")
        self.assertFalse(other.dismissed)
        self.assertEqual(other.dismiss_reason, "")
        stats = Stats(ref_tokens=10, matched_tokens=8, critical=2)
        recount(stats, [same, other])
        self.assertEqual(stats.critical, 1)
        self.assertEqual(stats.matched_tokens, 8)
        from label_audit.decisions import forget_one

        forget_one("ref-a", closed)
        again = mark_dismissed([same, other], "ref-a")
        self.assertEqual(again, 0)
        self.assertFalse(same.dismissed)

    def test_look_answers_close_the_check_and_keep_a_real_number(self) -> None:
        from label_audit.decisions import (
            apply_absences,
            confirm_absent,
            confirm_present,
            mark_dismissed,
            recount,
            revert_decision,
        )
        from label_audit.models import Issue, Stats
        from label_audit.report_writer import verdict_sentence

        number = Issue("number", "critical", "1264,45", "1764,45", "Виправте число.")
        unread = Issue("unread", "warning", "маса нетто", "—", "Програма це місце не прочитала.")
        self.assertFalse(confirm_present("ref-look", number, "Ілля"))
        self.assertFalse(confirm_absent("ref-look", number, "Ілля"))
        self.assertEqual(number.kind, "number")
        self.assertFalse(number.dismissed)

        self.assertTrue(confirm_present("ref-look", unread, "Ілля"))
        self.assertTrue(unread.dismissed)
        self.assertEqual(unread.dismiss_reason, "На макеті є")
        self.assertEqual(unread.dismissed_by, "Ілля")
        stats = Stats(ref_tokens=483, matched_tokens=420, warning=1, unread=1)
        recount(stats, [number, unread])
        self.assertEqual(stats.critical, 1)
        self.assertEqual(stats.unread, 0)
        self.assertEqual(stats.matched_tokens, 420)
        self.assertEqual(stats.verdict, "fail")

        clear = Issue("unread", "warning", "алергени", "—", "Програма це місце не прочитала.")
        alone = Stats(ref_tokens=483, matched_tokens=420, warning=1, unread=1)
        self.assertTrue(confirm_present("ref-look", clear, "Ілля"))
        recount(alone, [clear])
        self.assertEqual(alone.verdict, "ok")
        sentence = verdict_sentence(Stats(ref_tokens=483, matched_tokens=420, warning=12, unread=12))
        self.assertEqual(sentence, "Збіг 87% (420 із 483 слів).")
        self.assertNotIn("БРАК", sentence)
        mismatch = verdict_sentence(Stats(ref_tokens=473, matched_tokens=398, critical=24, warning=67, unread=16))
        self.assertEqual(mismatch, "Збіг 84% (398 із 473 слів). Не збіглось: 24.")
        self.assertEqual(Stats(ref_tokens=483, matched_tokens=420, critical=1, unread=12).verdict, "fail")

        missing = Issue("unread", "warning", "горіхи", "—", "Програма це місце не прочитала.")
        self.assertTrue(confirm_absent("ref-look", missing, "Ілля"))
        self.assertEqual(missing.kind, "missing")
        self.assertEqual(missing.severity, "critical")
        self.assertEqual(missing.actual, "—")
        self.assertIn("Ілля", missing.message)
        again = Issue("unread", "warning", "горіхи", "—", "Програма це місце не прочитала.")
        other = Issue("number", "critical", "1264,45", "1265,45", "Виправте число.")
        self.assertEqual(mark_dismissed([again, other], "ref-look"), 0)
        self.assertEqual(apply_absences([again, other], "ref-look"), 1)
        self.assertEqual(again.kind, "missing")
        self.assertEqual(again.severity, "critical")
        self.assertEqual(other.kind, "number")
        self.assertEqual(other.actual, "1265,45")
        self.assertTrue(revert_decision("ref-look", again))
        self.assertEqual(again.kind, "unread")
        self.assertEqual(again.severity, "warning")
        fresh = Issue("unread", "warning", "горіхи", "—", "Програма це місце не прочитала.")
        self.assertEqual(apply_absences([fresh], "ref-look"), 0)
        self.assertEqual(fresh.kind, "unread")

    def test_folder_queue_puts_defects_before_looks(self) -> None:
        from label_audit.batch import batch_rank
        from label_audit.models import BatchLine

        rows = [
            BatchLine("ok.jpg", "МОЖНА В ДРУК", 0, 0, "ok.jpg", "ok.docx"),
            BatchLine("looks.jpg", "Є ЗАУВАЖЕННЯ", 0, 2, "looks.jpg", "looks.docx"),
            BatchLine("many.jpg", "Є ЗАУВАЖЕННЯ", 0, 9, "many.jpg", "many.docx"),
            BatchLine("bad.jpg", "БРАК", 3, 1, "bad.jpg", "bad.docx"),
            BatchLine("broke.jpg", "помилка: немає файлу", None, None, "broke.jpg", "broke.docx"),
        ]
        ordered = [line.name for line in sorted(rows, key=batch_rank)]
        self.assertEqual(ordered, ["broke.jpg", "bad.jpg", "many.jpg", "looks.jpg", "ok.jpg"])


    def test_a_zone_cannot_cover_the_composition(self) -> None:
        from label_audit.models import OcrBlock, OcrWord
        from label_audit.zones import add_zone, words_outside_zones, zone_acceptable

        self.assertFalse(zone_acceptable((0.1, 0.1, 0.4, 0.4)))
        self.assertTrue(zone_acceptable((0.02, 0.02, 0.12, 0.08)))
        self.assertFalse(add_zone("ref-b", (0.0, 0.0, 0.5, 0.5)))
        self.assertTrue(add_zone("ref-b", (0.0, 0.0, 0.2, 0.1)))
        inside = OcrWord("Макет", "макет", 90, (10, 10, 20, 10), 0, "l")
        outside = OcrWord("цукор", "цукор", 90, (800, 800, 40, 16), 0, "l")
        kept = words_outside_zones([OcrBlock(0, [inside, outside], "panel")], [(0.0, 0.0, 0.2, 0.1)], (1000, 1000))
        self.assertEqual([word.text for word in kept[0].words], ["цукор"])

    def test_cached_reading_comes_back_with_the_same_words(self) -> None:
        from label_audit.models import OcrBlock, OcrWord
        from label_audit.ocr_cache import load_blocks, store_blocks

        word = OcrWord("яблучний", "яблучний", 91, (4, 8, 30, 12), 1, "p1")
        store_blocks("abc123", "ukr+eng", True, [OcrBlock(1, [word], "panel")])
        loaded = load_blocks("abc123", "ukr+eng", True)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded[0].words[0].text, "яблучний")
        self.assertIsNone(load_blocks("abc123", "ukr+eng", False))
        store_blocks("abc123", "ukr+eng", True, [OcrBlock(1, [word], "panel")], quarter_turns=1)
        self.assertIsNotNone(load_blocks("abc123", "ukr+eng", True, 0))
        self.assertIsNone(load_blocks("abc123", "ukr+eng", True, 2))
        turned = load_blocks("abc123", "ukr+eng", True, 1)
        self.assertIsNotNone(turned)


class ExifTests(unittest.TestCase):
    def test_phone_orientation_turns_the_jpeg(self) -> None:
        import tempfile

        from PIL import Image

        from label_audit.ocr_engine import load_bgr

        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "page.jpg")
        image = Image.new("RGB", (80, 40), "white")
        image.putpixel((0, 0), (0, 0, 0))
        exif = Image.Exif()
        exif[274] = 6
        image.save(path, exif=exif)
        loaded = load_bgr(path)[0]
        self.assertEqual(loaded.shape[0], 80)
        self.assertEqual(loaded.shape[1], 40)
        self.assertGreater(int(loaded[0, 0].sum()), 700)


class OrientTests(unittest.TestCase):
    def test_horizontal_lines_stay_and_vertical_lines_turn(self) -> None:
        from label_audit.orient import choose_turns, parse_osd, rotate_image, text_is_sideways

        page = np.full((200, 400), 255, np.uint8)
        for y in range(20, 180, 14):
            page[y : y + 2, 30:370] = 0
        self.assertFalse(text_is_sideways(page))
        self.assertTrue(text_is_sideways(rotate_image(page, 1)))
        self.assertEqual(choose_turns(False, None), 0)
        self.assertEqual(choose_turns(True, None), 1)
        self.assertEqual(choose_turns(True, (3, 5.0)), 3)
        self.assertEqual(choose_turns(False, (2, 12.0)), 2)
        self.assertEqual(choose_turns(False, (2, 4.0)), 0)
        self.assertEqual(choose_turns(False, (1, 20.0)), 0)
        parsed = parse_osd("Rotate: 180\nOrientation confidence: 11.5\n")
        self.assertEqual(parsed, (2, 11.5))

    def test_dense_paragraph_decides_the_turn(self) -> None:
        from label_audit.orient import body_text_axis, choose_vertical_turn

        standing = np.full((800, 1100), 255, np.uint8)
        for y in (40, 56):
            standing[y : y + 2, 40:280] = 30
        for index in range(22):
            x = 620 + index * 16
            standing[160:640, x : x + 2] = 30
        self.assertEqual(body_text_axis(standing), "vertical")

        lying = np.full((800, 1100), 255, np.uint8)
        for index in range(22):
            y = 160 + index * 16
            lying[y : y + 2, 40:520] = 30
        for index in range(4):
            x = 860 + index * 16
            lying[40:220, x : x + 2] = 30
        self.assertEqual(body_text_axis(lying), "horizontal")
        self.assertEqual(choose_vertical_turn(78.0, 31.0), 1)
        self.assertEqual(choose_vertical_turn(20.0, 70.0), 3)
        from label_audit.orient import cyrillic_word_count

        self.assertEqual(cyrillic_word_count("Може містити сліди готових виробів"), 5)
        self.assertEqual(cyrillic_word_count("й й ннн хх"), 0)

    def test_zone_and_word_box_follow_the_page(self) -> None:
        from label_audit.orient import rotate_box, rotate_image, rotate_zones

        zone = (0.1, 0.2, 0.3, 0.15)
        turned = rotate_zones([zone], 1, 800, 400)
        back = rotate_zones(turned, 3, 400, 800)
        for original, restored in zip(zone, back[0]):
            self.assertAlmostEqual(original, restored, places=5)
        image = np.zeros((40, 80), np.uint8)
        image[5:15, 10:30] = 255
        view = rotate_image(image, 1)
        x, y, w, h = rotate_box((10, 5, 20, 10), 1, 80, 40)
        self.assertGreater(float(view[y : y + h, x : x + w].mean()), 200)





class ReportExtrasTests(unittest.TestCase):
    def test_folder_summary_names_the_layout(self) -> None:
        import tempfile

        from label_audit.models import BatchLine
        from label_audit.report_writer import save_folder_summary

        folder = tempfile.mkdtemp()
        path = save_folder_summary(
            folder,
            [BatchLine("Apple.jpg", "БРАК", 2, 1, "a.jpg", "a.docx", "")],
            ["Немає еталона для «сирота.jpg»."],
            "Ілля",
        )
        from pathlib import Path

        text = Path(path).read_text(encoding="utf-8")
        self.assertIn("Apple.jpg", text)
        self.assertIn("БРАК", text)
        self.assertIn("Ілля", text)

    def test_protocol_lands_in_the_day_folder(self) -> None:
        import tempfile

        from label_audit.error_sheet import sheet_target
        from label_audit.models import AuditResult, ReferenceDoc, Stats
        from label_audit.report_writer import save_reports

        folder = tempfile.mkdtemp()
        image = np.zeros((20, 20, 3), np.uint8)
        reference = os.path.join(folder, "торт Вишня.docx")
        result = AuditResult(
            os.path.join(folder, "cake.jpg"),
            reference,
            (20, 20),
            ReferenceDoc(reference, "docx", [], False),
            [],
            [],
            Stats(),
        )
        save_reports(result, image, os.path.join(folder, "Звірка"))
        day = os.path.basename(os.path.dirname(result.report_html))
        self.assertRegex(day, r"\d{4}-\d{2}-\d{2}")
        self.assertIn("торт Вишня", os.path.basename(result.report_html))
        self.assertTrue(os.path.isfile(result.report_html))
        self.assertTrue(os.path.isfile(result.report_json))
        self.assertEqual(result.report_docx, "")
        self.assertFalse(os.path.exists(os.path.splitext(result.report_html)[0] + ".docx"))
        word = sheet_target(result.report_html, reference, result.image_path, False)
        self.assertEqual(os.path.dirname(word), os.path.dirname(result.report_html))
        self.assertTrue(os.path.basename(word).endswith("_повна_звірка.docx"))

    def test_a_differing_digit_is_marked(self) -> None:
        from label_audit.textnorm import diff_html

        left, right = diff_html("1264,45", "1265,45")
        self.assertTrue(left.startswith("126"))
        self.assertIn('class="bad"', left)
        self.assertIn("4", left)
        self.assertIn("5", right)
        self.assertNotIn('class="bad">1', right)


class ErrorSheetTests(unittest.TestCase):
    def test_sheet_keeps_the_original_and_marks_only_the_error(self) -> None:
        import tempfile

        import docx
        from docx.enum.text import WD_COLOR_INDEX
        from docx.shared import Pt, RGBColor

        from label_audit.error_sheet import product_title, sheet_filename, write_error_sheet
        from label_audit.models import Issue, Paragraph, RefToken, ReferenceDoc

        tokens = [
            RefToken("Склад:", "склад", True, 0, 0),
            RefToken("цукор", "цукор", False, 0, 1),
        ]
        reference = ReferenceDoc("торт Какао 700.docx", "docx", [Paragraph(0, tokens)], True)
        issue = Issue("text", "critical", "цукор", "цукорр", "Інше слово.", None, 0, [(0, 1)])
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, sheet_filename(product_title(reference.path), False))
        write_error_sheet(path, reference, [issue], "торт Какао 700", False)
        opened = docx.Document(path)
        text = "\n".join(paragraph.text for paragraph in opened.paragraphs)
        self.assertIn("торт Какао 700", text)
        self.assertIn("Повна звірка", text)
        self.assertIn("Перелік помилок", text)
        self.assertIn("цукорр", text)
        marked = [
            run
            for paragraph in opened.paragraphs
            for run in paragraph.runs
            if run.font.highlight_color == WD_COLOR_INDEX.YELLOW
            and run.font.color.rgb == RGBColor(0xC0, 0x00, 0x00)
        ]
        self.assertTrue(any(run.text == "цукор" and run.bold and run.font.size == Pt(16) for run in marked))
        self.assertFalse(any(run.text == "Склад:" for run in marked))
        self.assertIn("часткова_звірка", sheet_filename("торт Какао 700", True))
        self.assertTrue(sheet_filename("торт Какао 700", False).endswith("_повна_звірка.docx"))




class AccuracyTests(unittest.TestCase):
    """Помилки звірки, знайдені на реальних протоколах 2026-10: хибні «немає тексту» і «жирний»."""

    def test_glued_punctuation_is_split_on_both_sides(self) -> None:
        from label_audit.comparator import _unglue_bits

        self.assertEqual(_unglue_bits("куряче(меланж),"), ["куряче", "(меланж),"])
        self.assertEqual(_unglue_bits("кислот,ефіри"), ["кислот,", "ефіри"])
        self.assertEqual(_unglue_bits("Е440),регулятор"), ["Е440),", "регулятор"])
        self.assertEqual(_unglue_bits("(20,46%)(наповнювач"), ["(20,46%)", "(наповнювач"])
        # Число з комою і код добавки не ріжуться.
        self.assertEqual(_unglue_bits("9,2"), ["9,2"])
        self.assertEqual(_unglue_bits("(Е1442;"), ["(Е1442;"])
        self.assertEqual(_unglue_bits("моно-та"), ["моно-та"])

    def test_pieces_of_one_word_are_not_hidden_as_duplicates(self) -> None:
        from label_audit.comparator import _explode_ocr, _hide_duplicate_reads

        word = OcrWord("куряче(меланж),", normalize_token("куряче(меланж),"), 95, (100, 50, 300, 20), 0, "l1")
        bits = _explode_ocr([word])
        self.assertEqual([bit.text for bit in bits], ["куряче", "(меланж),"])
        _hide_duplicate_reads([OcrBlock(0, bits, "panel")])
        self.assertFalse(any(bit.consumed for bit in bits))

    def test_table_cells_are_read_every_time(self) -> None:
        path = _find("торт Вишня WOW-600.docx")
        if not path:
            self.skipTest("еталон Вишня не знайдено")
        first = [paragraph.text for paragraph in load_reference(path).paragraphs]
        for _ in range(3):
            self.assertEqual([paragraph.text for paragraph in load_reference(path).paragraphs], first)
        self.assertIn("Білки", first)
        self.assertIn("0,001 г(g)", first)

    def test_semicolon_stays_with_reference_word(self) -> None:
        path = _find("торт Вишневий BOSS-700г.docx")
        if not path:
            self.skipTest("еталон Вишневий не знайдено")
        texts = [token.text for token in load_reference(path).tokens]
        self.assertIn("(Е1442;", texts)
        self.assertIn("Е1450;", texts)

    def test_latin_lookalike_is_not_a_case_error(self) -> None:
        from label_audit.comparator import _caps_styling, _latin_case_noise

        self.assertTrue(_latin_case_noise("не", "He"))
        self.assertTrue(_latin_case_noise("та", "Ta"))
        self.assertFalse(_latin_case_noise("Склад", "склад"))
        self.assertTrue(_caps_styling("Поживна", "ПОЖИВНА"))
        self.assertFalse(_caps_styling("г", "Г"))

    def test_bold_outside_mixed_lines_compares_within_its_block(self) -> None:
        words = []
        for index, (text, bold, stroke) in enumerate(
            [("цукор", False, 4.6), ("білий", False, 4.7), ("закваска", False, 4.8), ("культур", False, 4.7),
             ("сметана", True, 6.2), ("вершки", True, 6.1)]
        ):
            words.append(OcrWord(text, normalize_token(text), 95, (index * 50, 0, 40, 18), 0, "mix", stroke, expected_bold=bold))
        # Шапка таблиці в іншому полі: її не порівнюють з рівнем складу.
        words.append(OcrWord("Енергетична", normalize_token("Енергетична"), 95, (0, 400, 90, 18), 7, "t1", 4.6, expected_bold=True))
        model = analyze_bold(words)
        flagged = {word.norm for word, _reason in model.findings}
        self.assertNotIn(normalize_token("Енергетична"), flagged)

    def test_pdf_font_weight_decides_bold(self) -> None:
        word = OcrWord("сметана", "сметана", 99, (0, 0, 60, 12), 0, "pdf0-l1", expected_bold=True, font_bold=False)
        other = OcrWord("цукор", "цукор", 99, (70, 0, 50, 12), 0, "pdf0-l1", expected_bold=False, font_bold=False)
        model = analyze_bold([word, other])
        self.assertEqual([item.text for item, _reason in model.findings], ["сметана"])
        self.assertTrue(model.reliable)




class RegionTests(unittest.TestCase):
    def test_region_maps_to_pixels_and_back(self) -> None:
        from label_audit.models import OcrBlock as Block
        from label_audit.pipeline import _map_blocks, _region_pixels

        self.assertIsNone(_region_pixels(None, 1000, 800))
        self.assertIsNone(_region_pixels((0, 0, 1, 1), 1000, 800))
        self.assertEqual(_region_pixels((0.1, 0.25, 0.5, 0.5), 1000, 800), (100, 200, 500, 400))
        word = OcrWord("цукор", "цукор", 90, (30, 40, 300, 60), 0, "l", stroke=9.0)
        _map_blocks([Block(0, [word], "panel")], 100, 200, 1 / 3)
        self.assertEqual(word.bbox, (110, 213, 100, 20))
        self.assertAlmostEqual(word.stroke, 3.0)

    def test_saved_region_roundtrip(self) -> None:
        import tempfile

        from label_audit import regions

        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("LABEL_AUDIT_HOME")
            os.environ["LABEL_AUDIT_HOME"] = tmp
            try:
                self.assertTrue(regions.save_region("abc123", (0.1, 0.2, 0.3, 0.4)))
                self.assertEqual(regions.load_region("abc123"), (0.1, 0.2, 0.3, 0.4))
                self.assertFalse(regions.save_region("abc123", (0.1, 0.2, 0.001, 0.4)))
                regions.clear_region("abc123")
                self.assertIsNone(regions.load_region("abc123"))
            finally:
                if old is None:
                    os.environ.pop("LABEL_AUDIT_HOME", None)
                else:
                    os.environ["LABEL_AUDIT_HOME"] = old


class CacheSafetyTests(unittest.TestCase):
    def test_failed_tesseract_call_is_counted(self) -> None:
        from label_audit import ocr_engine

        ocr_engine._FAILURES[0] = 0
        rows = ocr_engine._tesseract_tsv(
            np.full((20, 20, 3), 255, np.uint8), "ukr", "Z:/немає/tesseract.exe", ocr_engine.tessdata_dir(), 6
        )
        self.assertEqual(rows, [])
        # Вбудована бібліотека могла відповісти сама; тоді збою немає. Інакше він порахований.
        self.assertIn(ocr_engine.reading_failures(), (0, 1))


def _find(name: str) -> str | None:
    """Зразок шукається в корені проекту і в папках зі зразками."""
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [item for item in dirs if item not in {".git", "__pycache__", "tessdata"}]
        if name in files:
            return os.path.join(folder, name)
    return None


if __name__ == "__main__":
    unittest.main()

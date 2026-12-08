"""Еталон: кілька фото → PDF, розпізнаний → Word, перевірка еталона, порівняння двох еталонів."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest

os.environ.setdefault("LABEL_AUDIT_SETTINGS", "SverkaTests")

from label_audit.models import Paragraph, ReferenceDoc, RefToken
from label_audit.reference_check import check_reference, summary, typo_suggestion
from label_audit.reference_diff import compare_references, write_diff_docx
from label_audit.reference_loader import load_reference
from label_audit.reference_tools import (
    _base_name,
    combine_photos,
    corrected_docx_path,
    reference_runs,
    save_reference_docx,
    write_runs_docx,
)

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _doc(paragraphs: list[list[tuple[str, bool]]], has_bold: bool = True, path: str = "ref.docx") -> ReferenceDoc:
    from label_audit.textnorm import normalize_token

    items = []
    for p_index, words in enumerate(paragraphs):
        tokens = [RefToken(text, normalize_token(text), bold, p_index, i) for i, (text, bold) in enumerate(words)]
        items.append(Paragraph(p_index, tokens))
    return ReferenceDoc(path, "docx", items, has_bold)


def _words(text: str, bold: set[str] = frozenset()) -> list[tuple[str, bool]]:
    return [(word, word.strip(",.()") in bold) for word in text.split()]


class ToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp()

    def tearDown(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)


    def test_runs_space_between_bold_words_is_bold_only_inside(self) -> None:
        document = _doc([_words("борошно ПШЕНИЧНЕ ВИЩЕ, цукор", {"ПШЕНИЧНЕ", "ВИЩЕ"})])
        self.assertEqual(reference_runs(document), [[("борошно ", False), ("ПШЕНИЧНЕ ВИЩЕ,", True), (" цукор", False)]])

    def test_names_and_paths(self) -> None:
        self.assertEqual(_base_name("торт Какао 700_p1.jpg"), "торт Какао 700")
        self.assertEqual(_base_name("Торт Вишня_еталон (1).jpg"), "Торт Вишня")
        scan = os.path.join(self.folder, "Торт_еталон.jpg")
        self.assertEqual(os.path.basename(corrected_docx_path(scan)), "Торт.docx")
        write_runs_docx([[("x", False)]], os.path.join(self.folder, "Торт.docx"))
        self.assertEqual(os.path.basename(corrected_docx_path(scan)), "Торт_розпізнано.docx")



class CheckTests(unittest.TestCase):
    def test_allergen_without_highlight(self) -> None:
        document = _doc(
            [
                _words("Склад: борошно ПШЕНИЧНЕ, молоко сухе, ЯЙЦЕ куряче (меланж), молочна кислота,", {"ПШЕНИЧНЕ", "ЯЙЦЕ"}),
                _words("ароматизатори (вершковий, ванільний), глазур «Молоко», сироватка МОЛОЧНА.", {"МОЛОЧНА"}),
                _words("Умови зберігання: молоко не стосується."),
            ]
        )
        found = [f.text for f in check_reference(document) if f.kind == "allergen"]
        self.assertEqual(found, ["молоко"])

    def test_typos_mixed_letters_russian_repeat_ecode(self) -> None:
        document = _doc(
            [
                _words("Склад: цукор цукор, лецетин соєвий, мoлоко, сыр, Е9999, торт MILK MILK, олії"),
            ],
            has_bold=False,
        )
        kinds = {f.kind: f.text for f in check_reference(document)}
        self.assertEqual(kinds.get("repeat"), "цукор цукор,")
        self.assertEqual(kinds.get("typo"), "лецетин")
        self.assertEqual(kinds.get("mixed"), "мoлоко,")
        self.assertEqual(kinds.get("ecode"), "Е9999")
        self.assertNotIn("russian", kinds)  # текст без і/ї/є — може бути російським
        self.assertIsNone(typo_suggestion("олії"))  # закінчення — не описка
        self.assertIn("можлива описка", summary(check_reference(document)))



class DiffTests(unittest.TestCase):
    def test_changes_flags_and_report(self) -> None:
        old = _doc([_words("Склад: борошно ПШЕНИЧНЕ, цукор 10%, МОЛОКО, сіль.", {"ПШЕНИЧНЕ", "МОЛОКО"})], path="old.docx")
        new = _doc([_words("Склад: борошно ПШЕНИЧНЕ, цукор 12%, сіль, ГОРІХИ.", {"ПШЕНИЧНЕ", "ГОРІХИ"})], path="new.docx")
        changes = compare_references(old, new)
        self.assertTrue(
            any(c.kind == "changed" and "10%" in c.before and "12%" in c.after and "число" in c.flags for c in changes)
        )
        self.assertTrue(any("МОЛОКО" in c.before and "алерген" in c.flags for c in changes))
        self.assertTrue(any(c.kind == "added" and "ГОРІХИ" in c.after and "алерген" in c.flags for c in changes))
        self.assertEqual(compare_references(old, old), [])
        folder = tempfile.mkdtemp()
        try:
            path = write_diff_docx(old, new, changes, os.path.join(folder, "diff.docx"), "Тест")
            import docx

            text = "\n".join(p.text for p in docx.Document(path).paragraphs)
            self.assertIn("Зачіпають алергени", text)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_bold_change_is_reported(self) -> None:
        old = _doc([_words("Склад: МОЛОКО сухе", {"МОЛОКО"})])
        new = _doc([_words("Склад: МОЛОКО сухе")])
        self.assertEqual([c.kind for c in compare_references(old, new)], ["bold"])


if __name__ == "__main__":
    unittest.main()

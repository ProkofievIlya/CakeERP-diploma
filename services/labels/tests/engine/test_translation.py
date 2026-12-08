"""Переклад у Word: мова, чистка OCR, таблиця арифметикою, глосарій, моделі, Word."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
import zipfile

os.environ.setdefault("LABEL_AUDIT_SETTINGS", "SverkaTests")

from label_audit.label_text import (
    check_nutrition,
    clean_ocr,
    detect_language,
    join_lines,
    nutrition_units,
    portion_from_text,
)
from label_audit.translator import LabelTranslator, split_sentences




def _imwrite(path, image) -> None:
    """cv2.imwrite не пише в шляхи з кирилицею на Windows (C:\\Users\\Іра\\…) — через imencode."""
    import cv2

    cv2.imencode(os.path.splitext(path)[1] or ".png", image)[1].tofile(path)


def _imread(path):
    import cv2
    import numpy as np

    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


class FakeMachine:
    """Замість моделі: позначає, що пішло в машинний переклад."""

    description = "тестовий перекладач"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def translate(self, texts: list[str]) -> list[str]:
        self.calls.extend(texts)
        return [f"<{t}>" for t in texts]


class SplitModelTests(unittest.TestCase):
    """Модель у Git частинами (GitHub не приймає файли понад 100 МБ): програма склеює їх сама."""

    def test_split_and_join(self) -> None:
        from label_audit.translator import installed_packages, split_large_files

        root = tempfile.mkdtemp()
        home = tempfile.mkdtemp()
        old = os.environ.get("LABEL_AUDIT_HOME")
        os.environ["LABEL_AUDIT_HOME"] = home
        try:
            package_dir = os.path.join(root, "de_en")
            os.makedirs(os.path.join(package_dir, "model"))
            payload = os.urandom(2500)
            with open(os.path.join(package_dir, "model", "model.bin"), "wb") as handle:
                handle.write(payload)
            with open(os.path.join(package_dir, "model", "shared_vocabulary.json"), "w", encoding="utf-8") as handle:
                handle.write("[]")
            with open(os.path.join(package_dir, "sentencepiece.model"), "wb") as handle:
                handle.write(b"sp")
            with open(os.path.join(package_dir, "metadata.json"), "w", encoding="utf-8") as handle:
                json.dump({"from_code": "de", "to_code": "en", "package_version": "1.0"}, handle)
            parts = split_large_files(root, limit=1000)
            self.assertEqual(len(parts), 3)
            self.assertFalse(os.path.exists(os.path.join(package_dir, "model", "model.bin")))
            from unittest import mock

            with mock.patch("label_audit.translator.model_roots", return_value=[root]):
                packages = installed_packages()
            self.assertEqual([(p.from_code, p.to_code) for p in packages], [("de", "en")])
            model_dir = packages[0].model_dir
            self.assertTrue(model_dir.startswith(home))
            with open(os.path.join(model_dir, "model.bin"), "rb") as handle:
                self.assertEqual(handle.read(), payload)
            self.assertTrue(os.path.isfile(os.path.join(model_dir, "shared_vocabulary.json")))
            self.assertEqual(packages[0].model_dir, model_dir)  # вдруге — з готової копії
        finally:
            if old is None:
                os.environ.pop("LABEL_AUDIT_HOME", None)
            else:
                os.environ["LABEL_AUDIT_HOME"] = old
            shutil.rmtree(root, True)
            shutil.rmtree(home, True)


class RealModelsTests(unittest.TestCase):
    """Справжні моделі з репозиторію (частинами) перекладають німецьку й польську українською."""

    def setUp(self) -> None:
        try:
            import ctranslate2  # noqa: F401
            import sentencepiece  # noqa: F401
        except ImportError:
            self.skipTest("немає ctranslate2/sentencepiece")
        from label_audit.translator import installed_packages

        pairs = {(p.from_code, p.to_code) for p in installed_packages()}
        if not {("de", "en"), ("en", "uk")} <= pairs:
            self.skipTest("моделей перекладу немає")

    def test_german_and_polish_to_ukrainian(self) -> None:
        import re

        from label_audit.translator import MachineTranslator

        for language, text in (("de", "Kühl und trocken lagern."), ("pl", "Przechowywać w suchym miejscu.")):
            result = MachineTranslator(language).translate([text])[0]
            self.assertTrue(re.search(r"[а-яіїєґ]{3,}", result.lower()), f"{language}: {text!r} → {result!r}")

    def test_models_work_from_cyrillic_path_with_crlf_vocabulary(self) -> None:
        """Інший ПК: програма в папці з кирилицею й пробілами, Git переписав словник на CRLF."""
        import re
        import shutil
        import tempfile

        from label_audit.translator import MachineTranslator, installed_packages

        by_pair = {(p.from_code, p.to_code): p for p in installed_packages()}
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "Робочий стіл", "Моя програма")
            chain = []
            for pair in (("de", "en"), ("en", "uk")):
                package = by_pair[pair]
                target = os.path.join(root, f"{pair[0]}_{pair[1]}")
                shutil.copytree(package.path, target)
                for folder, _dirs, files in os.walk(target):
                    for name in files:
                        if name.endswith(".txt"):
                            path = os.path.join(folder, name)
                            with open(path, "rb") as handle:
                                data = handle.read().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                            with open(path, "wb") as handle:
                                handle.write(data)
                package = type(package)(package.from_code, package.to_code, target, package.version, package.target_prefix)
                chain.append(package)
            machine = MachineTranslator("de")
            machine.chain = chain
            (text, score), = machine.translate_scored(["Kühl und trocken lagern."])
            self.assertTrue(re.search(r"[а-яіїєґ]{3,}", text.lower()), text)
            self.assertGreater(score, 0.2)
            machine._models = None  # звільнити файли до видалення тимчасової папки


class QualityTests(unittest.TestCase):
    """Якість перекладу, типові фрази з числами, опечатки, бренди, ВЕЛИКІ літери."""

    class Scored:
        def __init__(self, score: float) -> None:
            self.score = score
            self.seen: list[str] = []

        def translate_scored(self, texts):
            self.seen.extend(texts)
            return [("переклад " + t, self.score) for t in texts]

    def test_glossary_patterns_typos_and_quality(self) -> None:
        from label_audit.translator import LabelTranslator, overall_quality

        t = LabelTranslator("de", self.Scored(0.9))
        self.assertEqual(
            t._lookup("Nach dem Auftauen kann das Produkt ungeöffnet in der Verpackung bis zu 14 Tage im Kühlschrank aufbewahrt werden."),
            "після розморожування продукт у нерозкритій упаковці можна зберігати в холодильнику до 14 діб.",
        )
        self.assertEqual(t._lookup("Säuerungsmiittel"), "регулятор кислотності")
        self.assertEqual(t._lookup("KAKAOTORTEMIT KIRSCHEN"), "какао-торт з вишнями")
        block = t.translate_block("storage", "Bei - 18 °C (***Fach) mindestens haltbar bis:")
        self.assertEqual(block.quality, 1.0)
        self.assertIn("-18 °C", block.plain)
        self.assertEqual(overall_quality([block]), 1.0)
        star = t.translate_block("other", "* Eine Portion entspricht einem Stück Torte (=80g).")
        self.assertTrue(star.plain.startswith("* Одна порція"), star.plain)

    def test_caps_go_to_model_in_normal_case_and_brands_transliterated(self) -> None:
        from label_audit.translator import LabelTranslator, transliterate

        machine = self.Scored(0.05)
        t = LabelTranslator("de", machine)
        block = t.translate_block("name", "SCHOKOWOLKE")
        self.assertIn("Schokowolke", machine.seen)
        self.assertEqual(block.plain, "ШОКОВОЛКЕ")
        self.assertEqual(block.weak, ["SCHOKOWOLKE"])
        self.assertEqual(transliterate("NAPOLEON"), "НАПОЛЕОН")
        weak = t.translate_block("other", "Leckere Torte")
        self.assertLess(weak.quality, 0.35)
        self.assertEqual(t.translate_block("other", "190").quality, None)

    def test_preposition_allergen_and_producer(self) -> None:
        from label_audit.translator import LabelTranslator

        t = LabelTranslator("pl", self.Scored(0.9))
        text = "".join(s.text for s in t.translate_list("Składniki: śmietanka 30% (z MLEKA), lecytyny (z SOI)"))
        self.assertIn("30% вершки (МОЛОКО)", text)
        self.assertIn("(СОЯ)", text)
        de = LabelTranslator("de", self.Scored(0.9))
        self.assertEqual(de.translate_block("producer", "Importeur: ACME GmbH, Hamburg").plain, "Імпортер: ACME GmbH, Hamburg")


class NewLanguagesTests(unittest.TestCase):
    def test_detects_baltic_georgian_russian(self) -> None:
        from label_audit.label_text import detect_language

        cases = {
            "lt": "Sudėtis: cukrus, kvietiniai miltai, sviestas. Gali būti riešutų pėdsakų.",
            "lv": "Sastāvdaļas: cukurs, kviešu milti, sviests. Var saturēt riekstu pēdas.",
            "et": "Koostisosad: suhkur, nisujahu, või. Võib sisaldada pähklite jälgi.",
            "ka": "შემადგენლობა: შაქარი, ხორბლის ფქვილი.",
            "ru": "Состав: сахар, мука пшеничная, масло сливочное. Может содержать следы орехов.",
        }
        for code, text in cases.items():
            self.assertEqual(detect_language(text), code, text)

    def test_glossaries_and_russian_same_words(self) -> None:
        from label_audit.translator import LabelTranslator, _checked

        lt = LabelTranslator("lt", QualityTests.Scored(0.9))
        text = "".join(s.text for s in lt.translate_list("Sudėtis: KVIETINIAI MILTAI, cukrus, SVIESTAS"))
        self.assertIn("БОРОШНО ПШЕНИЧНЕ", text)
        self.assertIn("МАСЛО ВЕРШКОВЕ", text)
        self.assertEqual(LabelTranslator("ka", QualityTests.Scored(0.9))._lookup("შაქარი"), "цукор")
        self.assertEqual(_checked("Вода", "Вода", 0.9, "ru")[1], 0.9)
        self.assertLess(_checked("Wasser", "Wasser", 0.9, "de")[1], 0.3)


class OcrJoinTests(unittest.TestCase):
    def test_split_blocks_are_joined_and_colon_head_from_glossary(self) -> None:
        from label_audit.label_text import TextBlock
        from label_audit.translation_docx import merge_split_blocks
        from label_audit.translator import LabelTranslator

        blocks = merge_split_blocks([
            TextBlock("CHOCOLATE", "name", (100, 100, 400, 60)),
            TextBlock("CAKE", "name", (120, 170, 200, 60)),
            TextBlock("Ingredients: sugar,", "ingredients", (100, 300, 500, 40)),
            TextBlock("WHEAT FLOUR, salt.", "name", (100, 350, 500, 40)),
            TextBlock("NAPOLEON", "name", (900, 900, 300, 60)),
            TextBlock("Zutaten: Zucker,", "ingredients", (100, 1000, 500, 40)),
            TextBlock("Kann Spuren von Nüssen enthalten.", "allergens", (100, 1090, 500, 40)),
            TextBlock("WEIZENMEHL, Salz.", "other", (100, 1045, 500, 40)),
        ])
        self.assertEqual([(b.section, b.text) for b in blocks], [
            ("name", "CHOCOLATE CAKE"), ("ingredients", "Ingredients: sugar, WHEAT FLOUR, salt."), ("name", "NAPOLEON"),
            ("ingredients", "Zutaten: Zucker, WEIZENMEHL, Salz."), ("allergens", "Kann Spuren von Nüssen enthalten."),
        ])
        t = LabelTranslator("de", QualityTests.Scored(0.9))
        self.assertEqual(
            t.translate_block("storage", "Mindestens haltbar bis: siehe Deckel.").plain, "Найкраще спожити до: див. на кришці."
        )


class LanguageTests(unittest.TestCase):
    def test_detect(self) -> None:
        self.assertEqual(detect_language("Zutaten: Wasser, Zucker und Mehl. Kann Spuren von Nüssen enthalten."), "de")
        self.assertEqual(detect_language("Składniki: cukier, mąka pszenna, może zawierać orzechy."), "pl")
        self.assertEqual(detect_language("Ingredients: sugar, wheat flour and milk. May contain nuts."), "en")
        self.assertEqual(detect_language("Склад: цукор, борошно пшеничне, яйця. Може містити горіхи."), "uk")
        self.assertEqual(detect_language("Состав: сахар, мука пшеничная, яйца. Может содержать орехи."), "ru")


class CleanupTests(unittest.TestCase):
    def test_hyphen_join_and_junk(self) -> None:
        self.assertEqual(join_lines(["[Sonnenblu-", "menöl, Palmöl]"]), "[Sonnenblumenöl, Palmöl]")
        self.assertEqual(clean_ocr("| Zucker , Mehl © ( Ei )"), "Zucker, Mehl (Ei)")

    def test_nutrition_units(self) -> None:
        cases = {
            "Fett 229 g": "Fett 22 g",
            "5,39": "5,3 g",
            "0,019": "0,01 g",
            "Eiweiß 3,79": "Eiweiß 3,7 g",
            "Fett 16 g": "Fett 16 g",
            "Energie 1253 kJ 299 kcal": "Energie 1253 kJ 299 kcal",
            "davon Zucker 30 g": "davon Zucker 30 g",
        }
        for raw, expected in cases.items():
            self.assertEqual(nutrition_units(raw), expected, raw)

    def test_portion_and_arithmetic(self) -> None:
        self.assertEqual(portion_from_text("Eine Portion entspricht einem Stück Torte (=95g)."), 95.0)
        table = [
            ["Durchschnittliche Nährwerte pro 100 g", "Pro Portion* = 80 g"],
            ["Energie 1772 kJ / 423 kcal", "1417 kJ / 338 kcal"],
            ["davon gesättigte Fettsäuren 49 g", "3,9 g"],
            ["Eiweiß 4,5 g", "3,9 g"],
            ["Salz 0,01 g", "0,01 g"],
        ]
        fixed, notes = check_nutrition(table)
        self.assertEqual(fixed[2][0], "davon gesättigte Fettsäuren 4,9 g")
        self.assertIn("[не сходиться]", fixed[3][0])
        self.assertNotIn("[не сходиться]", fixed[1][0])
        self.assertNotIn("[не сходиться]", fixed[4][0])
        self.assertEqual(len(notes), 2)


class TranslatorTests(unittest.TestCase):
    def test_sentences(self) -> None:
        self.assertEqual(
            split_sentences("Nach dem Auftauen nicht erneut einfrieren. Bei -18 °C lagern. * Eine Portion."),
            ["Nach dem Auftauen nicht erneut einfrieren.", "Bei -18 °C lagern.", "* Eine Portion."],
        )

    def test_ingredients_use_glossary_and_keep_allergens(self) -> None:
        machine = FakeMachine()
        translator = LabelTranslator("de", machine)
        segments = translator.translate_list("Zutaten: Wasser, WEIZENMEHL, 6,8% gezuckerte Kondensmilch (VOLLMILCH, Zucker), Kakaocremfüllung")
        text = "".join(s.text for s in segments)
        self.assertTrue(text.startswith("Склад: вода, ПШЕНИЧНЕ БОРОШНО, 6,8% молоко згущене з цукром (МОЛОКО НЕЗБИРАНЕ, цукор)"), text)
        self.assertIn("начинка з какао-крему", text)
        self.assertEqual(machine.calls, [])
        bold = [s.text for s in segments if s.allergen]
        self.assertEqual(bold, ["ПШЕНИЧНЕ БОРОШНО", "МОЛОКО НЕЗБИРАНЕ"])
        self.assertEqual(translator.allergens["WEIZENMEHL"], "ПШЕНИЧНЕ БОРОШНО")

    def test_unknown_ingredient_goes_to_machine(self) -> None:
        machine = FakeMachine()
        translator = LabelTranslator("de", machine)
        text = "".join(s.text for s in translator.translate_list("Zutaten: Wasser, Quittenmus"))
        self.assertIn("<Quittenmus>", text)
        self.assertEqual(machine.calls, ["Quittenmus"])

    def test_table_cells(self) -> None:
        translator = LabelTranslator("de", FakeMachine())
        out = translator.translate_table([
            ["Durchschnittliche Nährwerte pro 100 g", "Pro Portion = 80 g"],
            ["Energie 1782 kJ / 426 kcal", "1426 kJ / 341 kcal"],
            ["davon gesättigte Fettsäuren 17 g", "13 g [?]"],
        ])
        self.assertEqual(out[0][0], "Середня поживна цінність на 100 г")
        self.assertEqual(out[1][0], "Енергетична цінність 1782 кДж / 426 ккал")
        self.assertEqual(out[1][1], "1426 кДж / 341 ккал")
        self.assertEqual(out[2][0], "З них насичені жирні кислоти 17 г")
        self.assertEqual(out[2][1], "13 г [?]")

    def test_user_glossary_wins(self) -> None:
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old = os.environ.get("LABEL_AUDIT_HOME")
        os.environ["LABEL_AUDIT_HOME"] = home
        self.addCleanup(lambda: os.environ.__setitem__("LABEL_AUDIT_HOME", old) if old else os.environ.pop("LABEL_AUDIT_HOME", None))
        with open(os.path.join(home, "glossary.json"), "w", encoding="utf-8") as handle:
            json.dump({"de": {"zucker": "цукор білий"}}, handle, ensure_ascii=False)
        translator = LabelTranslator("de", FakeMachine())
        self.assertEqual("".join(s.text for s in translator.translate_list("Zucker")), "Цукор білий")


class ModelPackageTests(unittest.TestCase):
    def test_unpack_and_chain(self) -> None:
        from label_audit.translator import TranslationUnavailable, installed_packages, translation_chain, unpack_argosmodel

        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        old = os.environ.get("LABEL_AUDIT_HOME")
        os.environ["LABEL_AUDIT_HOME"] = home
        self.addCleanup(lambda: os.environ.__setitem__("LABEL_AUDIT_HOME", old) if old else os.environ.pop("LABEL_AUDIT_HOME", None))
        target = os.path.join(home, "translation_models")
        os.makedirs(target)
        for src, dst in (("de", "en"), ("en", "uk")):
            archive = os.path.join(home, f"{src}_{dst}.argosmodel")
            with zipfile.ZipFile(archive, "w") as bundle:
                top = f"translate-{src}_{dst}-1_0"
                bundle.writestr(f"{top}/metadata.json", json.dumps({"from_code": src, "to_code": dst, "package_version": "1.0"}))
                bundle.writestr(f"{top}/model/model.bin", b"x")
                bundle.writestr(f"{top}/sentencepiece.model", b"x")
                bundle.writestr("__MACOSX/._junk", b"x")
            unpack_argosmodel(archive, target)
        local = [p for p in installed_packages() if p.path.startswith(target)]
        self.assertEqual(sorted((p.from_code, p.to_code) for p in local), [("de", "en"), ("en", "uk")])
        chain = translation_chain("de", local)
        self.assertEqual([(p.from_code, p.to_code) for p in chain], [("de", "en"), ("en", "uk")])
        self.assertEqual(translation_chain("uk", local), [])
        with self.assertRaises(TranslationUnavailable):
            translation_chain("pl", local)


def _live_text_pdf(path: str) -> str:
    from .test_layout_compare import make_layout

    return make_layout(path)


class DocxTests(unittest.TestCase):
    def test_pdf_text_layer_to_word(self) -> None:
        from docx import Document

        from label_audit.label_text import extract_text
        from label_audit.translation_docx import translate_label, write_docx

        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        pdf = _live_text_pdf(os.path.join(folder, "label.pdf"))
        label = extract_text(pdf)
        self.assertEqual(label.source, "pdf-text")
        self.assertEqual(label.language, "de")
        blocks, translator = translate_label(label, LabelTranslator("de", FakeMachine()))
        path = write_docx(label, blocks, translator, os.path.join(folder, "out.docx"), "Тест")
        document = Document(path)
        text = "\n".join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
        self.assertIn("Zutaten", text)
        self.assertIn("ПШЕНИЧНЕ БОРОШНО", text)
        self.assertIn("Німецька", text)
        bold_runs = [run.text for table in document.tables for row in table.rows for cell in row.cells
                     for paragraph in cell.paragraphs for run in paragraph.runs if run.bold]
        self.assertIn("ПШЕНИЧНЕ БОРОШНО", bold_runs)

    def test_outlined_text_is_read_by_ocr(self) -> None:
        """Растр без текстового шару (як PDF у кривих): блоки й таблиця читаються розпізнаванням."""
        import cv2

        from label_audit.label_text import available_ocr_languages, extract_text
        from label_audit.pdf_layers import load_layout

        if "de" not in available_ocr_languages():
            self.skipTest("немає deu.traineddata")
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        pdf = _live_text_pdf(os.path.join(folder, "label.pdf"))
        png = os.path.join(folder, "label.png")
        _imwrite(png, load_layout(pdf, 400, with_vector=False).full)
        label = extract_text(png)
        self.assertEqual(label.source, "ocr")
        self.assertEqual(label.language, "de")
        joined = " ".join(block.text for block in label.blocks)
        self.assertIn("Zutaten", joined)
        self.assertIn("WEIZENMEHL", joined)
        tables = [block.table for block in label.blocks if block.table]
        self.assertTrue(tables)
        flat = " | ".join(" | ".join(row) for row in tables[0])
        self.assertIn("16 g", flat)
        self.assertIn("0,30 g", flat)


if __name__ == "__main__":
    unittest.main()


class AsciiPathTests(unittest.TestCase):
    def test_ascii_paths_unchanged_and_cyrillic_gets_copy(self) -> None:
        import shutil
        import tempfile
        from unittest import mock

        from label_audit import winpath

        self.assertEqual(winpath.ascii_dir.__wrapped__("C:/plain"), "C:/plain")
        root = tempfile.mkdtemp()
        try:
            source = os.path.join(root, "Іра", "tessdata")
            os.makedirs(source)
            with open(os.path.join(source, "eng.traineddata"), "wb") as handle:
                handle.write(b"x" * 10)
            target_root = os.path.join(root, "ascii")
            with mock.patch.object(winpath.os, "name", "nt"), mock.patch.object(winpath, "_short", lambda p: p), \
                    mock.patch.object(winpath, "_ascii_roots", lambda: [target_root]):
                copy = winpath.ascii_dir.__wrapped__(source)
            self.assertTrue(copy.startswith(target_root), copy)
            self.assertTrue(os.path.isfile(os.path.join(copy, "eng.traineddata")))
        finally:
            shutil.rmtree(root, ignore_errors=True)

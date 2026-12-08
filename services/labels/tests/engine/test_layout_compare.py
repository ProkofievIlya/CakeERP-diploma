"""«Макет у макет»: штрихкоди, пари файлів, звірка й PDF-протокол на згенерованих макетах."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest

os.environ.setdefault("LABEL_AUDIT_SETTINGS", "SverkaTests")

import numpy as np

from label_audit.barcodes import check_digit_ok, find_barcodes
from label_audit.layout_compare import (


    article_keys,
    compare_layouts,
    match_pairs,
    pairs_in_folder,
    pairs_in_folders,
    summary_lines,
)

def _imwrite(path, image) -> None:
    """cv2.imwrite не пише в шляхи з кирилицею на Windows (C:\\Users\\Іра\\…) — через imencode."""
    import cv2

    cv2.imencode(os.path.splitext(path)[1] or ".png", image)[1].tofile(path)


def _imread(path):
    import cv2
    import numpy as np

    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


INGREDIENTS = [
    "Zutaten: Wasser, WEIZENMEHL, Margarine (pflanzliche Öle teilweise gehärtet",
    "[Sonnenblumenöl, Palmöl]), Zucker, 6,8% gezuckerte Kondensmilch (VOLLMILCH,",
    "Zucker, LAKTOSE), BUTTER, Speisesalz. Kann Spuren von HASELNÜSSEN enthalten.",
]
TABLE = [
    ("Energie", "1253 kJ / 299 kcal", "1190 kJ / 284 kcal"),
    ("Fett", "16 g", "15 g"),
    ("Kohlenhydrate", "36 g", "34 g"),
    ("davon Zucker", "16 g", "15 g"),
    ("Eiweiß", "3,7 g", "3,5 g"),
    ("Salz", "0,30 g", "0,29 g"),
]


def _font(bold: bool = False) -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    from label_audit.compare_report import _FONT_CANDIDATES

    name = "T-Bold" if bold else "T-Regular"
    if name not in pdfmetrics.getRegisteredFontNames():
        for regular, heavy in _FONT_CANDIDATES:
            path = heavy if bold else regular
            if os.path.isfile(path):
                pdfmetrics.registerFont(TTFont(name, path))
                break
    return name


def make_layout(
    path: str,
    *,
    ingredients: list[str] | None = None,
    table: list[tuple[str, str, str]] | None = None,
    photo_seed: int = 1,
    background: tuple[float, float, float] = (0.0, 0.64, 0.71),
    ean: str = "4032549053069",
    bold_word: bool = False,
    page_mm: tuple[float, float] = (110.0, 160.0),
    dieline: tuple[float, float, float] = (0.85, 0.1, 0.1),
    defects: list[tuple[float, float, float, tuple[float, float, float]]] | None = None,
) -> str:
    """Векторний макет: фон, назва, фото (растр), склад, таблиця з лініями, EAN-13, лінія висічки."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode import eanbc
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from PIL import Image

    width, height = page_mm[0] * mm, page_mm[1] * mm
    c = canvas.Canvas(path, pagesize=(width, height))
    c.setFillColorRGB(*background)
    c.rect(0, 0, width, height, stroke=0, fill=1)
    regular, bold = _font(False), _font(True)
    c.setFillColorRGB(0.1, 0.1, 0.1)
    c.setFont(bold, 22)
    c.drawString(12 * mm, height - 18 * mm, "NAPOLEON")
    # Фото: шум із заданим зерном — інше зерно, інше фото.
    rng = np.random.default_rng(photo_seed)
    pixels = (rng.random((120, 200, 3)) * 255).astype(np.uint8)
    c.drawImage(ImageReader(Image.fromarray(pixels)), 12 * mm, height - 62 * mm, 86 * mm, 38 * mm)
    c.setFillColorRGB(1, 1, 1)
    c.rect(8 * mm, 8 * mm, width - 16 * mm, 82 * mm, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    y = 84 * mm
    for line in ingredients or INGREDIENTS:
        x = 10 * mm
        for word in line.split(" "):
            font = bold if (bold_word and word.startswith("Margarine")) else regular
            c.setFont(font, 6.5)
            c.drawString(x, y, word)
            x += c.stringWidth(word + " ", font, 6.5)
        y -= 3.2 * mm
    # Таблиця з лініями.
    rows = table or TABLE
    top = 70 * mm
    row_h = 4.2 * mm
    cols = (10 * mm, 50 * mm, 75 * mm, 100 * mm)
    c.setLineWidth(0.4)
    for index in range(len(rows) + 1):
        c.line(cols[0], top - index * row_h, cols[-1], top - index * row_h)
    for x in cols:
        c.line(x, top, x, top - len(rows) * row_h)
    c.setFont(regular, 6.5)
    for index, (label, per100, portion) in enumerate(rows):
        base = top - (index + 1) * row_h + 1.2 * mm
        c.drawString(cols[0] + 1 * mm, base, label)
        c.drawRightString(cols[2] - 1 * mm, base, per100)
        c.drawRightString(cols[3] - 1 * mm, base, portion)
    barcode = eanbc.Ean13BarcodeWidget(ean)
    barcode.barHeight = 14 * mm
    barcode.barWidth = 0.33 * mm
    drawing = Drawing(40 * mm, 20 * mm)
    drawing.add(barcode)
    renderPDF.draw(drawing, c, 60 * mm, 12 * mm)
    c.setStrokeColorRGB(*dieline)
    c.setLineWidth(0.6)
    c.line(0, height - 95 * mm, width, height - 95 * mm)
    # Дрібні дефекти для краш-тесту: (x мм, y мм від низу, діаметр мм, колір RGB).
    for x_mm, y_mm, size_mm, color in defects or []:
        c.setFillColorRGB(*color)
        c.circle(x_mm * mm, y_mm * mm, size_mm * mm / 2, stroke=0, fill=1)
    c.showPage()
    c.save()
    return path


class BarcodeTests(unittest.TestCase):
    def test_check_digit(self) -> None:
        self.assertTrue(check_digit_ok("4032549053069"))
        self.assertFalse(check_digit_ok("4032549053068"))
        self.assertTrue(check_digit_ok("96385074"))

    def test_reads_generated_ean_and_upside_down(self) -> None:
        from label_audit.pdf_layers import load_layout

        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        path = make_layout(os.path.join(folder, "a.pdf"), ean="4032549053120")
        image = load_layout(path, 300, with_vector=False).full
        codes = [b.code for b in find_barcodes(image)]
        self.assertEqual(codes, ["4032549053120"])
        flipped = np.ascontiguousarray(image[::-1, ::-1])
        self.assertEqual([b.code for b in find_barcodes(flipped)], ["4032549053120"])
        sideways = np.ascontiguousarray(np.rot90(image))
        self.assertEqual([b.code for b in find_barcodes(sideways)], ["4032549053120"])


class PairingTests(unittest.TestCase):
    def test_article_keys(self) -> None:
        self.assertIn("91260190", article_keys("9126_0190_ACME_Napoleon_2x95g_NEUE_ABB_vector.pdf"))
        self.assertIn("91710160", article_keys("91710160_ACME_Red_Velvet_2_x_80g_new_picture_vector_1.pdf"))
        self.assertNotIn("95", article_keys("Napoleon_2x95g.pdf"))

    def test_match_pairs_by_article_and_name(self) -> None:
        originals = [
            "/o/9126_0190_ACME_Napoleon_2x95g_vector_view.pdf",
            "/o/91720160_ACME_Praga_vector_view.pdf",
            "/o/Lime_cake_label.pdf",
        ]
        layouts = [
            "/n/91720160_ACME_Praga_neue_Abbildung_vector.pdf",
            "/n/9126_0190_ACME_Napoleon_2x95g_NEUE_ABB_vector.pdf",
            "/n/Lime_cake_label_new.pdf",
            "/n/Unrelated.pdf",
        ]
        pairs, lone_orig, lone_new = match_pairs(originals, layouts)
        as_dict = {os.path.basename(b): os.path.basename(a) for a, b in pairs}
        self.assertEqual(as_dict["91720160_ACME_Praga_neue_Abbildung_vector.pdf"], "91720160_ACME_Praga_vector_view.pdf")
        self.assertEqual(as_dict["9126_0190_ACME_Napoleon_2x95g_NEUE_ABB_vector.pdf"], "9126_0190_ACME_Napoleon_2x95g_vector_view.pdf")
        self.assertEqual(as_dict["Lime_cake_label_new.pdf"], "Lime_cake_label.pdf")
        self.assertEqual([os.path.basename(p) for p in lone_new], ["Unrelated.pdf"])
        self.assertEqual(lone_orig, [])

    def test_folders_and_single_folder(self) -> None:
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        old_dir, new_dir = os.path.join(root, "old"), os.path.join(root, "new")
        os.makedirs(old_dir)
        os.makedirs(new_dir)
        make_layout(os.path.join(old_dir, "9126_0190_Napoleon_view.pdf"))
        make_layout(os.path.join(new_dir, "9126_0190_Napoleon_NEUE.pdf"), photo_seed=2)
        pairs, notes = pairs_in_folders(old_dir, new_dir)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(notes, [])
        # Одна папка з растрами: старіший файл (за датою зміни) — оригінал.
        one = os.path.join(root, "one")
        os.makedirs(one)
        from PIL import Image

        for name, stamp, color in (("12345678_a.png", 1_000_000, 10), ("12345678_b.png", 2_000_000, 20)):
            path = os.path.join(one, name)
            Image.new("RGB", (40, 40), (color, color, color)).save(path)
            os.utime(path, (stamp, stamp))
        Image.new("RGB", (40, 40), (5, 5, 5)).save(os.path.join(one, "99999999_alone.png"))
        pairs, notes = pairs_in_folder(one)
        self.assertEqual([(os.path.basename(a), os.path.basename(b)) for a, b in pairs], [("12345678_a.png", "12345678_b.png")])
        self.assertTrue(any("99999999" in note for note in notes))


class SelectedFilesTests(unittest.TestCase):
    """Одна кнопка: вибрані файли → пари; файл ніколи не звіряється сам із собою."""

    NAMES = (
        "9126 0190_ACME Napoleon 2x95g_NEUE ABB_vector.pdf",
        "9126 0190_ACME Napoleon 2x95g_vector_view.pdf",
        "91710160_ACME Red Velvet 2 x 80g_new_picture_vector 1.pdf",
        "91710160_ACME Red Velvet 2 x 80g_vector_view.pdf",
        "91720160_ACME Praga_neue_Abbildung_vector.pdf",
        "91720160_ACME Praga_vector_view.pdf",
    )

    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp()
        self.files = []
        for name in self.NAMES:
            path = os.path.join(self.folder, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(name)
            self.files.append(path)

    def tearDown(self) -> None:
        shutil.rmtree(self.folder, True)

    def test_acme_names_give_original_first(self) -> None:
        from label_audit.layout_compare import pairs_from_files

        pairs, notes = pairs_from_files(self.files)
        self.assertEqual(len(pairs), 3, notes)
        for original, layout in pairs:
            self.assertIn("vector_view", original)
            self.assertNotEqual(original, layout)

    def test_same_folder_twice_never_pairs_file_with_itself(self) -> None:
        pairs, _notes = pairs_in_folders(self.folder, self.folder)
        self.assertEqual(len(pairs), 3)
        self.assertTrue(all(a != b for a, b in pairs))

    def test_two_files_are_one_pair_and_one_file_is_not(self) -> None:
        from label_audit.layout_compare import pairs_from_files

        pairs, _ = pairs_from_files([self.files[1], self.files[0]])
        self.assertEqual([(os.path.basename(a), os.path.basename(b)) for a, b in pairs], [(self.NAMES[1], self.NAMES[0])])
        pairs, notes = pairs_from_files([self.files[0], self.files[0]])
        self.assertEqual(pairs, [])
        self.assertTrue(notes)


class CompareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.mkdtemp()
        cls.base = make_layout(os.path.join(cls.folder, "base.pdf"))

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.folder, True)

    def variant(self, name: str, **kwargs) -> str:
        return make_layout(os.path.join(self.folder, name), **kwargs)

    def test_identical_layouts_match_fully(self) -> None:
        result = compare_layouts(self.base, self.variant("same.pdf"))
        self.assertTrue(result.layers_separated)
        self.assertTrue(result.text_ok, [r.box for r in result.text_regions])
        self.assertFalse(result.images_changed)
        self.assertIsNone(result.tone)
        self.assertTrue(result.barcodes_ok)
        self.assertEqual(result.verdict, "ЗБІГАЄТЬСЯ ПОВНІСТЮ")

    def test_new_photo_is_reported_separately_and_text_stays_100(self) -> None:
        result = compare_layouts(self.base, self.variant("photo.pdf", photo_seed=7))
        self.assertTrue(result.text_ok, [r.box for r in result.text_regions])
        self.assertTrue(result.images_changed)
        self.assertTrue(result.image_regions)
        titles = [title for _state, title, _detail in summary_lines(result)]
        self.assertTrue(any(title.startswith("Зображення: РІЗНІ") for title in titles))

    def test_one_digit_in_table_is_a_text_difference(self) -> None:
        table = list(TABLE)
        table[3] = ("davon Zucker", "18 g", "15 g")
        result = compare_layouts(self.base, self.variant("digit.pdf", table=table))
        self.assertFalse(result.text_ok)
        self.assertEqual(result.verdict, "РОЗБІЖНОСТІ")

    def test_comma_to_point_is_a_text_difference(self) -> None:
        table = list(TABLE)
        table[4] = ("Eiweiß", "3.7 g", "3,5 g")
        result = compare_layouts(self.base, self.variant("comma.pdf", table=table))
        self.assertFalse(result.text_ok)

    def test_missing_umlaut_is_a_text_difference(self) -> None:
        lines = list(INGREDIENTS)
        lines[2] = lines[2].replace("HASELNÜSSEN", "HASELNUSSEN")
        result = compare_layouts(self.base, self.variant("umlaut.pdf", ingredients=lines))
        self.assertFalse(result.text_ok)

    def test_bold_word_is_a_text_difference(self) -> None:
        result = compare_layouts(self.base, self.variant("bold.pdf", bold_word=True))
        self.assertFalse(result.text_ok)

    def test_background_tone_is_not_a_text_difference(self) -> None:
        result = compare_layouts(self.base, self.variant("tone.pdf", background=(0.0, 0.70, 0.76)))
        self.assertTrue(result.text_ok, [r.box for r in result.text_regions])
        self.assertIsNotNone(result.tone)

    def test_tone_change_does_not_hide_a_text_change(self) -> None:
        lines = list(INGREDIENTS)
        lines[0] = lines[0].replace("Wasser,", "Wasser.")
        result = compare_layouts(self.base, self.variant("tone_text.pdf", background=(0.0, 0.70, 0.76), ingredients=lines))
        self.assertFalse(result.text_ok)

    def test_dieline_color_is_a_line_change_not_text(self) -> None:
        result = compare_layouts(self.base, self.variant("dieline.pdf", dieline=(0.2, 0.1, 0.1)))
        self.assertTrue(result.text_ok, [r.box for r in result.text_regions])
        self.assertTrue(result.line_regions)

    def test_different_barcode_fails(self) -> None:
        result = compare_layouts(self.base, self.variant("ean.pdf", ean="4032549053120"))
        self.assertFalse(result.barcodes_ok)
        self.assertEqual(result.verdict, "РОЗБІЖНОСТІ")

    def test_page_size_mismatch_is_reported(self) -> None:
        result = compare_layouts(self.base, self.variant("size.pdf", page_mm=(112.0, 160.0)))
        self.assertFalse(result.size_match)
        titles = [title for _state, title, _detail in summary_lines(result)]
        self.assertIn("Розмір сторінки: РІЗНИЙ", titles)

    def test_raster_layouts_with_shift_are_aligned(self) -> None:
        import cv2

        from label_audit.pdf_layers import load_layout

        image = load_layout(self.base, 200, with_vector=False).full
        a = os.path.join(self.folder, "scan_a.png")
        b = os.path.join(self.folder, "scan_b.png")
        _imwrite(a, image)
        shifted = np.full_like(image, 255)
        shifted[3:, 2:] = image[:-3, :-2]
        _imwrite(b, shifted)
        result = compare_layouts(a, b, dpi=200)
        self.assertFalse(result.layers_separated)
        self.assertTrue(result.aligned)
        self.assertTrue(result.text_ok, [r.box for r in result.text_regions][:5])

    def test_pdf_report_single_and_batch(self) -> None:
        from label_audit.compare_report import write_pdf

        one = compare_layouts(self.base, self.variant("r1.pdf", photo_seed=3))
        table = list(TABLE)
        table[1] = ("Fett", "17 g", "15 g")
        two = compare_layouts(self.base, self.variant("r2.pdf", table=table))
        single = write_pdf([one], os.path.join(self.folder, "one.pdf"), checked_by="Тест")
        batch = write_pdf([one, two], os.path.join(self.folder, "batch.pdf"), ["Без пари: x.pdf"], "Тест")
        import pypdfium2 as pdfium

        for path, minimum in ((single, 3), (batch, 5)):
            self.assertTrue(os.path.getsize(path) > 10_000)
            document = pdfium.PdfDocument(path)
            try:
                self.assertGreaterEqual(len(document), minimum)
                text = document[0].get_textpage().get_text_range()
            finally:
                document.close()
            self.assertIn("макет у макет", text)
        document = pdfium.PdfDocument(batch)
        try:
            summary = document[0].get_textpage().get_text_range()
        finally:
            document.close()
        self.assertIn("РОЗБІЖНОСТІ", summary)
        self.assertIn("РІЗНІ", summary)
        # PNG-карти поруч із PDF: для однієї пари дві, для пакета — по дві на кожну.
        pngs = sorted(name for name in os.listdir(self.folder) if name.endswith(".png"))
        self.assertIn("one_карта.png", pngs)
        self.assertIn("one_різниця.png", pngs)
        self.assertIn("batch_r2_карта.png", pngs)
        self.assertIn("batch_r1_різниця.png", pngs)

    def test_tiny_erasures_found_by_strict_pass(self) -> None:
        """Краш-тест строгого проходу: дрібні точки й стерті частинки букв 0,06–0,13 мм."""
        from label_audit.pdf_layers import load_layout

        render = load_layout(self.base, 300)
        ink = np.argwhere(render.vector.max(axis=2) < 80)
        mm_px = 25.4 / 300
        height = render.vector.shape[0]
        letters = [
            (c * mm_px, (height - r) * mm_px) for r, c in ink[:: max(1, len(ink) // 400)]
            if 12 < c * mm_px < 98 and 55 < (height - r) * mm_px < 86
        ]
        rng = np.random.default_rng(5)
        cases = []
        for index in range(6):
            x, y = letters[int(rng.integers(len(letters)))]
            cases.append((x, y, (0.08, 0.1, 0.13)[index % 3], (1, 1, 1)))  # стерта частинка букви
            cases.append((float(rng.uniform(15, 95)), float(rng.uniform(32, 52)), 0.06, (0, 0, 0)))  # точка
        found = 0
        for index, defect in enumerate(cases):
            result = compare_layouts(self.base, self.variant(f"tiny{index}.pdf", defects=[defect]))
            found += bool(result.text_regions)
        self.assertGreaterEqual(found, len(cases) - 1, "строгий прохід пропустив дрібні дефекти")


if __name__ == "__main__":
    unittest.main()

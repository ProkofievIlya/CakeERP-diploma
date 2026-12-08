"""«Макет у макет» на двох растрах: різна якість візерунка — не зміна тексту, змінене слово — зміна."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from label_audit.layout_compare import compare_layouts


def _page() -> np.ndarray:
    page = np.full((1800, 1200, 3), (40, 200, 160), np.uint8)
    for row in range(6):
        cv2.putText(
            page, f"Zutaten {row}: Zucker 21 g", (60, 200 + row * 90), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (20, 20, 20), 3
        )
    # «візерунок» 30×30 мм
    for i in range(0, 360, 12):
        cv2.ellipse(page, (800, 1300), (150, 150 - i // 3), i, 0, 300, (20, 20, 20), 6)
    return page


def test_blocky_ornament_is_graphics_and_changed_word_is_text(tmp_path: Path) -> None:
    before = _page()
    after = _page()
    # новий макет: додано малюнок ≈9 мм (одна пляма понад 8 мм) — це графіка, не текст
    cv2.circle(after, (300, 1550), 55, (20, 20, 20), -1)
    cv2.rectangle(after, (60, 560), (700, 610), (40, 200, 160), -1)
    cv2.putText(after, "Zutaten 4: Zucker 31 g", (60, 560 + 40), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (20, 20, 20), 3)
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    cv2.imwrite(str(a), before)
    cv2.imwrite(str(b), after)
    result = compare_layouts(str(a), str(b))
    assert any(r.box[1] < 620 and r.box[1] + r.box[3] > 540 for r in result.text_regions)
    assert not [r for r in result.text_regions if r.box[1] > 1450]
    assert result.image_regions

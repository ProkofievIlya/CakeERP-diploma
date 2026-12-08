"""Нахил тексту: етикетки на друкарському аркуші стоять під 10–20°, склад світлий на темному."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("LABEL_AUDIT_SETTINGS", "SverkaTests")

import cv2
import numpy as np

from label_audit.ocr_engine import _skew_angle


def _text_block(light_on_dark: bool, angle: float) -> np.ndarray:
    background, ink = ((40, 25, 30), (235, 235, 235)) if light_on_dark else ((255, 255, 255), (20, 20, 20))
    image = np.full((900, 1200, 3), background, np.uint8)
    for row in range(16):
        y = 120 + row * 42
        x = 140
        while x < 1060:
            width = int(30 + (x * 7 + row * 13) % 60)
            cv2.rectangle(image, (x, y), (min(x + width, 1060), y + 22), ink, -1)
            x += width + 14
    matrix = cv2.getRotationMatrix2D((600, 450), angle, 1.0)
    return cv2.warpAffine(image, matrix, (1200, 900), borderValue=background)


class SkewTests(unittest.TestCase):
    def test_small_tilt_dark_on_light(self) -> None:
        self.assertAlmostEqual(abs(_skew_angle(_text_block(False, 4.0))), 4.0, delta=0.6)


    def test_straight_text_stays_straight(self) -> None:
        self.assertEqual(_skew_angle(_text_block(False, 0.0)), 0.0)
        self.assertEqual(_skew_angle(_text_block(True, 0.0)), 0.0)


if __name__ == "__main__":
    unittest.main()

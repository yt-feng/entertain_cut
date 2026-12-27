import os
import unittest
from unittest.mock import patch

from timed_media import render


class CreditTest(unittest.TestCase):
    def test_strip_matches_both_layouts(self):
        copy = dict(credit="Source\u3000@sample", notice="Notice", disclosure="Line three\nLine four")
        for portrait, top in ((True, 1754), (False, 1666)):
            with self.subTest(portrait=portrait):
                strip = render.credit_strip(**copy, portrait=portrait)
                self.assertEqual(strip.size, (1080, 1920 - top))
                self.assertEqual(strip.mode, "RGBA")
                layout = render._layout("Title", ["A", "B", "C"], [], **copy, portrait=portrait,
                                        footer="Footer", compact=True)
                self.assertEqual(layout.crop((0, top, 1080, 1920)).tobytes(), strip.tobytes())
                for i in range(4):
                    self.assertIsNotNone(strip.crop((0, 9 + 18 * i, 1080, 21 + 18 * i)).getbbox())
                self.assertIsNone(strip.crop((0, 84, 1080, strip.height)).getbbox())

    def test_mask_and_spacing(self):
        with patch.dict(os.environ, {"MEDIA_MASK_TERMS": "omit"}):
            self.assertEqual(render.mask_text("A\u3000omit", preserve_spacing=True), "A\u3000**")
            self.assertEqual(render.mask_text("A\u3000omit"), "A **")

    def test_long_source_keeps_other_rows_and_margins(self):
        short = render.credit_strip("Source", "Notice", "Details")
        long = render.credit_strip("W" * 80, "Notice", "Details")
        self.assertEqual(short.crop((0, 28, 1080, 166)).tobytes(), long.crop((0, 28, 1080, 166)).tobytes())
        left, _, right, _ = long.getbbox()
        self.assertGreaterEqual(left, 51)
        self.assertLessEqual(right, 1029)
        with self.assertRaises(ValueError):
            render.credit_strip("Source", "Notice", "One\nTwo\nThree")

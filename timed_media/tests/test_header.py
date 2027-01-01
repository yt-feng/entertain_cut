import unittest

from timed_media import render


class HeaderTest(unittest.TestCase):
    def test_title_ink_clears_player_controls_and_side_crop(self):
        for portrait in (True, False):
            for title in ("Qy", "A42 \u6d4b\u8bd5 Sample", "\u5b57" * 35, "W" * 35, "A**j"):
                with self.subTest(portrait=portrait, title=title):
                    frame = render._layout(title, ["One", "Two", "Three"], ["Sample"], "Ref",
                                           portrait=portrait, footer="Footer", notice="", disclosure="")
                    # Status bar, then the left and right navigation controls.
                    self.assertIsNone(frame.crop((0, 0, 1080, 150)).getbbox())
                    for x in (0, 860):
                        self.assertIsNone(frame.crop((x, 150, x + 220, 215)).getbbox())
                    # Exclude the decorative rule and the footage boundary.
                    band = frame.crop((0, 200, 1080, 331))
                    left, top, right, bottom = band.getbbox()
                    self.assertGreaterEqual(200 + top, 232)
                    self.assertLessEqual(200 + bottom, 312)
                    self.assertLessEqual(abs(left + right - 1080), 1)
                    # A 20:9 display at full bleed crops 108 pixels on each side.
                    self.assertGreaterEqual(left, 112)
                    self.assertLessEqual(right, 968)
                    if portrait and "Sample" in title:
                        colors = {c[:3] for _, c in band.getcolors(1080 * 131)}
                        self.assertIn(render.CYAN, colors)
                        self.assertIn(render.WHITE, colors)
                    if portrait:
                        self.assertIsNone(frame.crop((0, 334, 1080, 1526)).getbbox())
                    else:
                        self.assertIsNotNone(frame.crop((0, 355, 1080, 680)).getbbox())
                        self.assertIsNone(frame.crop((0, 698, 1080, 1306)).getbbox())

    def test_portrait_preserves_caption_position(self):
        self.assertEqual(render.PORTRAIT_TOP + render.PORTRAIT_H, 1526)
        self.assertEqual(render.PORTRAIT_STRIP, 1532)
        self.assertEqual(render.PORTRAIT_H % 8, 0)

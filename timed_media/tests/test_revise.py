import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from timed_media import build, render, revise


@unittest.skipUnless(os.getenv("CHECK_RENDER") == "1", "Hosted render test")
class RevisionTest(unittest.TestCase):
    def test_replace_credits(self):
        with TemporaryDirectory() as tmp:
            src, dst, field = (Path(tmp) / name for name in ("in.mp4", "out.mp4", "field.mp4"))
            subprocess.run([
                *render.FFMPEG, "-f", "lavfi", "-i", "color=white:s=1080x1920:r=30000/1001",
                "-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.5",
                "-c:v", "libx264", "-c:a", "aac", str(src),
            ], check=True)
            original = build.probe(src)
            for portrait, top in ((True, 1754), (False, 1666)):
                with self.subTest(portrait=portrait):
                    revise.replace_credits(src, dst, field, portrait=portrait, credit="Source",
                                           notice="Example", disclosure="First line\nSecond line")
                    build.verify(original, build.probe(dst))
                    pixels = subprocess.check_output([
                        *render.FFMPEG, "-i", str(dst), "-frames:v", "1", "-an",
                        "-pix_fmt", "gray", "-f", "rawvideo", "-",
                    ])
                    # Both the last untouched row and the clear area below the
                    # new text should be free from remnants of the other band.
                    self.assertGreater(min(pixels[:(top - 2) * render.W]), 230)
                    self.assertLess(max(pixels[(top + 100) * render.W:]), 120)
                    self.assertGreater(max(pixels[top * render.W:(top + 90) * render.W]), 90)

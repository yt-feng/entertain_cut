"""Offline checks of the layout and a short end-to-end render."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import ImageChops

from tools import media_render as tech


COPY = {
    "title": "机器人为何停步",
    "deck": ["面对一扇玻璃门", "它看到了「两条路」", "这次 AI 会怎么选"],
    "highlights": ["「两条路」", "AI"],
    "credit": "原作  ·  测试作者  ·  示例平台",
}


class MediaRenderTests(unittest.TestCase):
    def test_title_deck_brand_and_open_video_window(self):
        header = tech._header(**COPY)
        self.assertEqual(header.size, (1080, 1920))
        self.assertIsNone(header.crop((0, 698, 1080, 1306)).getbbox())
        for top, bottom in [(119, 260), (314, 412), (415, 509), (510, 609),
                            (1590, 1662), (1670, 1737), (1741, 1787), (1788, 1839)]:
            with self.subTest(top=top):
                self.assertIsNotNone(header.crop((0, top, 1080, bottom)).getbbox())
        pixels = np.asarray(header)
        self.assertTrue(np.any(np.all(pixels[415:610, :, :3] == tech.CYAN, axis=2)))
        self.assertFalse(pixels[:, 1048:, 3][120:610].any())
        with self.assertRaises(ValueError):
            tech._header(**{**COPY, "credit": ""})
        with self.assertRaises(ValueError):
            tech._header(**{**COPY, "deck": ["一行"]})

    @patch.dict(os.environ, MEDIA_MASK_TERMS="标记")
    def test_mask_only_visual_copy_and_keyword(self):
        original = {"text": "测试标记", "keyword": "标记", "start": 0, "end": 1}
        self.assertEqual(tech._timeline([original], 30), [(30, "测试**", "**")])
        self.assertEqual(original["text"], "测试标记")
        image = tech._caption(original["text"], original["keyword"])
        expected = tech._caption("测试**", "**")
        self.assertIsNone(ImageChops.difference(image, expected).getbbox())
        self.assertTrue(np.any(np.all(np.asarray(image)[:, :, :3] == tech.YELLOW, axis=2)))
        with patch.dict(os.environ, MEDIA_MASK_TERMS="甲词，乙词，丙词"):
            self.assertEqual(tech.mask_text("甲词 乙词 丙词"), "** ** **")

    def test_timeline_bridges_short_pauses_and_preserves_silence(self):
        cues = [
            {"text": "开头", "keyword": "头", "start": 0.1, "end": 0.8},
            {"text": "中间", "keyword": "", "start": 1, "end": 2},
            {"text": "结尾", "keyword": "", "start": 3, "end": 3.8},
        ]
        self.assertEqual(tech._timeline(cues, 120), [
            (3, "", ""), (27, "开头", "头"), (30, "中间", ""),
            (30, "", ""), (30, "结尾", ""),
        ])
        self.assertEqual(tech._timeline([], 30), [(30, "", "")])

    def test_long_caption_fits_without_losing_text(self):
        text = "为什么一台机器人遇到了透明玻璃门会停住，换一台装上深度相机就能找到正确的路？"
        pages = tech._caption_pages(230, text, "透明玻璃门")
        self.assertGreater(len(pages), 1)
        self.assertEqual("".join(line for _, line, _ in pages), text)
        self.assertEqual(sum(frames for frames, _, _ in pages), 230)
        self.assertTrue(any("透明玻璃门" in line for _, line, _ in pages))
        for _, line, _ in pages:
            self.assertLessEqual(tech._font(53).getlength(line), 974)

    def test_short_vertical_source_loop_and_audio_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "试片 with spaces"
            directory.mkdir()
            source, audio = directory / "portrait.mp4", directory / "narration.wav"
            output = directory / "成片.mp4"
            subprocess.run([
                *tech.FFMPEG, "-f", "lavfi", "-i",
                "color=navy:s=180x320:r=30:d=0.6,"
                "drawbox=x=0:y=0:w=iw:h=24:c=red:t=fill,"
                "drawbox=x=0:y=296:w=iw:h=24:c=lime:t=fill",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
            ], check=True)
            subprocess.run([
                *tech.FFMPEG, "-f", "lavfi", "-i", "sine=frequency=600:duration=1.6",
                "-c:a", "pcm_s16le", str(audio),
            ], check=True)
            tech.render(source, audio, output, **COPY, cues=[
                {"text": "玻璃门", "keyword": "门", "start": 0.08, "end": 0.63},
                {"text": "机器人", "keyword": "机器", "start": 0.8, "end": 1.5},
            ])
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json",
                str(output),
            ]))
            video, sound = info["streams"]
            self.assertEqual((video["width"], video["height"]), (1080, 1920))
            self.assertEqual(video["avg_frame_rate"], "30/1")
            self.assertEqual((video["codec_name"], sound["codec_name"]), ("h264", "aac"))
            self.assertAlmostEqual(float(info["format"]["duration"]), 1.6, delta=0.06)
            self.assertAlmostEqual(float(sound["duration"]), 1.6, delta=0.06)
            # Inspect a frame after the original ends. Both extreme edges of the
            # portrait source must remain visible, and the keyword must be yellow.
            raw = subprocess.check_output([
                *tech.FFMPEG, "-ss", "1.2", "-i", str(output), "-frames:v", "1",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ])
            pixels = np.frombuffer(raw, dtype=np.uint8).reshape(1920, 1080, 3)
            self.assertGreater(int(pixels[718, 540, 0]), 190)
            self.assertGreater(int(pixels[1286, 540, 1]), 190)
            r, g, b = pixels[1354:1501].transpose(2, 0, 1)
            self.assertGreater(np.count_nonzero((r > 205) & (g > 155) & (b < 125)), 150)


if __name__ == "__main__":
    unittest.main()

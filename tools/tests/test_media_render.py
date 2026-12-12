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
    def test_original_caption_boundaries_and_phone_rotation(self):
        cues = [
            {"text": "开头", "keyword": "头", "start": 0.073, "end": 0.572},
            {"text": "结尾", "keyword": "", "start": 0.635, "end": 0.942},
        ]
        self.assertEqual(tech._timeline(cues, 1000, rate=1000, bridge=False), [
            (73, "", ""), (499, "开头", "头"), (63, "", ""),
            (307, "结尾", ""), (58, "", ""),
        ])
        self.assertTrue(tech._is_portrait({
            "width": 320, "height": 180, "side_data_list": [{"rotation": -90}]
        }))
        self.assertFalse(tech._is_portrait({
            "width": 240, "height": 250, "sample_aspect_ratio": "4:3"
        }))

    def test_original_layout_no_implicit_voice_disclosure(self):
        for portrait in (True, False):
            header = tech._layout(**COPY, portrait=portrait, notice="", disclosure="", footer="测试栏目")
            top, height = (166, 1360) if portrait else (698, 608)
            self.assertIsNone(header.crop((0, top, 1080, top + height)).getbbox())
            footer_end = 1810 if portrait else 1745
            self.assertIsNone(header.crop((0, footer_end, 1080, 1920)).getbbox())

    def test_original_landscape_copies_aac(self):
        self._check_original(portrait=False, codec="aac")

    def test_original_portrait_transcodes_pcm(self):
        self._check_original(portrait=True, codec="pcm_s16le")

    def _check_original(self, *, portrait: bool, codec: str):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "原始 画面.mov"
            output = Path(tmp) / "output.mp4"
            width, height = (180, 320) if portrait else (320, 180)
            subprocess.run([
                *tech.FFMPEG, "-f", "lavfi", "-i",
                f"color=navy:s={width}x{height}:r=25:d=1,"
                "drawbox=x=0:y=0:w=iw:h=18:c=red:t=fill,"
                f"drawbox=x=0:y={height - 18}:w=iw:h=18:c=lime:t=fill",
                "-f", "lavfi", "-i", "sine=frequency=825:sample_rate=48000:duration=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", codec, str(source),
            ], check=True)
            tech.render_original(
                source, output, **COPY, notice="测试说明", disclosure="原声中文字幕", footer="测试栏目",
                cues=[{"text": "测试画面", "keyword": "测试", "start": 0.1, "end": 0.5},
                      {"text": "第二行", "keyword": "行", "start": 0.7, "end": 0.9}],
            )
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(output),
            ]))
            video, sound = info["streams"]
            self.assertEqual((video["width"], video["height"]), (1080, 1920))
            self.assertEqual((video["codec_name"], sound["codec_name"]), ("h264", "aac"))
            self.assertEqual(int(video["nb_frames"]), 25)
            self.assertAlmostEqual(float(info["format"]["duration"]), 1, delta=0.04)
            self.assertAlmostEqual(float(sound["duration"]), 1, delta=0.025)

            def audio_bytes(path, args):
                return subprocess.check_output([
                    *tech.FFMPEG, "-i", str(path), "-map", "0:a:0", *args, "pipe:1"
                ])

            if codec == "aac":
                args = ["-c:a", "copy", "-f", "hash", "-hash", "sha256"]
                self.assertEqual(audio_bytes(source, args), audio_bytes(output, args))
            else:
                original, encoded = [
                    np.frombuffer(audio_bytes(path, ["-f", "f32le"]), dtype="<f4")
                    for path in (source, output)
                ]
                n = min(len(original), len(encoded))
                self.assertGreater(np.corrcoef(original[:n], encoded[:n])[0, 1], 0.98)

            top, bottom, strip = (166, 1526, 1532) if portrait else (698, 1306, 1354)
            # The untranslated pause is shorter than the legacy caption-bridging limit.
            for moment, expect_yellow in [("0.24", True), ("0.60", False)]:
                raw = subprocess.check_output([
                    *tech.FFMPEG, "-ss", moment, "-i", str(output), "-frames:v", "1",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
                ])
                pixels = np.frombuffer(raw, dtype=np.uint8).reshape(1920, 1080, 3)
                self.assertGreater(int(pixels[top + 18, 540, 0]), 190)
                self.assertGreater(int(pixels[bottom - 18, 540, 1]), 190)
                r, g, b = pixels[strip:strip + 147].transpose(2, 0, 1)
                yellow = np.count_nonzero((r > 205) & (g > 155) & (b < 125))
                self.assertEqual(yellow > 150, expect_yellow)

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

"""Offline voice tests. No calls to either synthesis service."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import wave

import numpy as np

from tools import media_voice as voice


LINES = [
    {"text": "手机断网，AI 还能用吗？", "keyword": "断网"},
    {"text": "试试离线语音转写。", "keyword": "语音转写"},
    {"text": "然后再看看识别结果。", "keyword": "识别结果"},
]


def tone(centiseconds=100):
    t = np.arange(centiseconds * voice.HOP) / voice.RATE
    return (0.23 * np.sin(2 * np.pi * 230 * t)).astype("f")


def pair():
    return np.concatenate([tone(), np.zeros(24 * voice.HOP, dtype="f"), tone()])


class MediaVoiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name) / "news.wav"
        sleep = mock.patch.object(voice.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_pair_uses_one_take_and_real_pause_with_original_caption_text(self):
        with mock.patch.object(voice, "_request", side_effect=[pair(), tone(85)]) as request:
            cues = voice.synthesize(LINES, self.output)
        self.assertEqual(request.call_count, 2)
        self.assertIn("A I", request.call_args_list[0].args[1])
        self.assertEqual([{k: cue[k] for k in ("text", "keyword")} for cue in cues], LINES)
        with wave.open(str(self.output), "rb") as stream:
            self.assertEqual((stream.getnchannels(), stream.getsampwidth(), stream.getframerate()),
                             (1, 2, voice.RATE))
            samples = np.frombuffer(stream.readframes(stream.getnframes()), "<i2") / 32768
        self.assertAlmostEqual(cues[0]["start"], 0.05)
        self.assertAlmostEqual(cues[1]["start"] - cues[0]["end"], 0.20)
        self.assertAlmostEqual(cues[2]["start"] - cues[1]["end"], 0.21)
        self.assertLess(cues[-1]["end"], len(samples) / voice.RATE)
        self.assertLessEqual(np.max(np.abs(samples)), 0.80)
        for cue in cues:
            start, end = [round(cue[k] * voice.RATE) for k in ("start", "end")]
            self.assertGreater(np.sqrt(np.mean(samples[start:end] ** 2)), 0.08)
        for a, b in zip(cues, cues[1:]):
            self.assertFalse(samples[round(a["end"] * voice.RATE):round(b["start"] * voice.RATE)].any())

    def test_unbroken_take_is_replaced_using_measured_individual_lengths(self):
        with mock.patch.object(voice, "_request", side_effect=[tone(200), tone(75), tone(130)]) as request:
            a, b = voice.synthesize(LINES[:2], self.output)
        self.assertEqual(request.call_count, 3)
        self.assertAlmostEqual(a["end"] - a["start"], 0.75)
        self.assertAlmostEqual(b["end"] - b["start"], 1.30)
        self.assertAlmostEqual(b["start"] - a["end"], 0.30)

    def test_provider_switch_restarts_whole_story_and_does_not_log_diagnostics(self):
        failure = subprocess.TimeoutExpired("sensitive_provider_detail", 20)
        records = [pair(), failure, failure, pair(), tone()]
        logs = io.StringIO()
        with mock.patch.object(voice, "_request", side_effect=records) as request, redirect_stdout(logs):
            cues = voice.synthesize(LINES, self.output)
        self.assertEqual([call.args[0] for call in request.call_args_list],
                         ["jianying", "jianying", "jianying", "edge", "edge"])
        self.assertEqual(request.call_args_list[0].args[1], request.call_args_list[3].args[1])
        self.assertNotIn("sensitive_provider_detail", logs.getvalue())
        self.assertEqual(len(cues), 3)

    def test_silent_providers_fail_without_overwriting_an_existing_file(self):
        self.output.write_bytes(b"previous clip")
        with mock.patch.object(voice, "_request", return_value=np.zeros(voice.RATE)) as request:
            with self.assertRaisesRegex(RuntimeError, "narration unavailable"):
                voice.synthesize(LINES, self.output)
        self.assertEqual(request.call_count, 4)
        self.assertEqual(self.output.read_bytes(), b"previous clip")

    def test_invalid_lines_are_rejected_before_synthesis(self):
        with mock.patch.object(voice, "_request") as request:
            for invalid in ([], [{"text": " "}], [{"keyword": "only"}], LINES * 21):
                with self.subTest(lines=len(invalid)), self.assertRaises(ValueError):
                    voice.synthesize(invalid, self.output)
            request.assert_not_called()


if __name__ == "__main__":
    unittest.main()

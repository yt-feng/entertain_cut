"""Exercise timing and output validation without remote requests or decoding."""
import json
import os
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from timed_media import caption


class CaptionTests(unittest.TestCase):
    windows = [(0, 1.6, "first passage"), (2.5, 5., "next passage")]
    row = dict(duration=5., title="A test", handle="author", media=["private"])
    cfg = dict(url="https://", model="test", script="[a-z]", prompt="Translate.")
    accepted = dict(accept=True, title="A simple test", highlight="test",
                    deck=["first", "second", "third"], lines=[["line one", "one"], ["line two", "two"]])

    def test_group_keeps_source_timing_and_pauses(self):
        words = [(0, .5, "A"), (.5, 1.3, " sentence."), (3, 4, " Another"), (4, 5, " one.")]
        grouped = caption._group(words, 5.)
        self.assertEqual([g[2] for g in grouped], ["A sentence.", "Another one."])
        self.assertLess(grouped[0][1], 2)
        self.assertEqual(grouped[1][:2], (3., 5.))

    def test_unknown_or_rejected_content(self):
        self.assertIsNone(caption._decode(dict(accept=False), self.windows, "speech", self.cfg))
        with patch.object(caption, "_speech", return_value=[]), patch.object(caption, "_screen", return_value=[]):
            self.assertIsNone(caption.prepare(Path("sample"), self.row, self.cfg, ""))

    def test_speech_count_and_substrings(self):
        result = caption._decode(self.accepted, self.windows, "speech", self.cfg)
        self.assertEqual(result["cues"][1], dict(start=2.5, end=5., text="line two", keyword="two"))
        for changes in (dict(accept="yes"), dict(highlight="missing"), dict(lines=[["text", "text"]]),
                        dict(lines=[["text", "bad"], ["text", "text"]]), dict(deck=[])):
            with self.assertRaises(ValueError):
                caption._decode({**self.accepted, **changes}, self.windows, "speech", self.cfg)

    def test_screen_cannot_shift_or_overlap(self):
        lines = [[0, 0, "line one", "one"], [1, 1, "line two", "two"]]
        data = dict(self.accepted, lines=lines)
        result = caption._decode(data, self.windows, "screen", self.cfg)
        self.assertEqual(result["cues"][-1]["end"], 5.)
        for start, stop in ((0, 1), (1, 2), (1, 0), (True, 1)):
            lines[1][:2] = [start, stop]
            with self.assertRaises(ValueError):
                caption._decode(data, self.windows, "screen", self.cfg)

    @patch("timed_media.caption.time.sleep")
    @patch("httpx.post")
    def test_retry_and_minimal_evidence(self, post, sleep):
        content = {"choices": [{"message": {"content": json.dumps(self.accepted)}}]}
        post.side_effect = [SimpleNamespace(status_code=429),
                            SimpleNamespace(status_code=200, json=lambda: {}),
                            SimpleNamespace(status_code=200, json=lambda: content)]
        with patch.object(caption, "_speech", return_value=self.windows):
            result = caption.prepare(Path("example"), self.row, self.cfg, "sample")
        self.assertEqual(result["title"], self.accepted["title"])
        self.assertEqual(sleep.call_count, 2)
        self.assertNotIn("private", json.dumps(post.call_args.kwargs["json"]))

    @staticmethod
    def response(data, reason="stop"):
        choice = {"finish_reason": reason, "message": {"content": json.dumps(data)}}
        return SimpleNamespace(status_code=200, json=lambda: {"choices": [choice]})

    @patch("timed_media.caption.time.sleep")
    @patch("httpx.post")
    def test_correction_is_specific_and_never_echoes_provider_text(self, post, sleep):
        bad = dict(self.accepted, lines=[["line one", "unexpected keyword"], ["line two", "two"]])
        post.side_effect = [self.response(bad), self.response(self.accepted)]
        result = caption._translate(self.row, self.cfg, "sample", "speech", self.windows)
        self.assertEqual(len(result["cues"]), 2)
        prompt = post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertIn("Copy each keyword exactly", prompt)
        self.assertNotIn("line one", prompt)
        self.assertNotIn("unexpected keyword", prompt)
        self.assertIn("exactly 2", prompt)
        self.assertIn("42 per translation", prompt)

    @patch("timed_media.caption.time.sleep")
    @patch("httpx.post")
    def test_truncation_retries_within_limit_and_respects_rejection(self, post, sleep):
        cfg = dict(self.cfg, options={"max_tokens": 2048})
        post.side_effect = [self.response(self.accepted, "length"), self.response({"accept": False})]
        self.assertIsNone(caption._translate(self.row, cfg, "sample", "speech", self.windows))
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], 2048)

    @patch("timed_media.caption.time.sleep")
    @patch("httpx.post")
    def test_invalid_captions_still_fail_after_bounded_retries(self, post, sleep):
        post.return_value = self.response(dict(self.accepted, title="x" * 36))
        with self.assertRaisesRegex(RuntimeError, "^caption_invalid$"):
            caption._translate(self.row, self.cfg, "sample", "speech", self.windows)
        self.assertEqual(post.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("httpx.post")
    def test_credentials_failure_is_not_retried(self, post):
        post.return_value = SimpleNamespace(status_code=401)
        with self.assertRaisesRegex(RuntimeError, "^caption_auth$"):
            caption._translate(self.row, self.cfg, "sample", "screen", self.windows)
        self.assertEqual(post.call_count, 1)

    def test_translation_stage(self):
        stages = []
        with patch.object(caption, "_speech", return_value=self.windows), \
             patch.object(caption, "_translate", return_value=None):
            caption.prepare(Path("sample.mp4"), self.row, self.cfg, "test", progress=stages.append)
        self.assertEqual(stages, ["translation"])

    def test_speech_parameters(self):
        import numpy as np
        from unittest.mock import Mock
        model = Mock()
        model.transcribe.return_value = ([], None)
        pcm = np.array([-32768, 0, 16384, 32767], dtype="<i2").tobytes()
        with patch.object(caption, "_model", return_value=model), \
             patch.object(subprocess, "check_output", return_value=pcm):
            self.assertEqual(caption._speech(Path("audio"), {"language": "en", "asr": ["example"]},
                                             10, lambda stage: None), [])
        samples = model.transcribe.call_args.args[0]
        self.assertEqual(samples.dtype, np.float32)
        self.assertEqual(samples.tolist(), [-1., 0., .5, 32767 / 32768])
        opts = model.transcribe.call_args.kwargs
        self.assertFalse(opts["vad_filter"])
        self.assertTrue(opts["word_timestamps"])
        self.assertEqual(opts["beam_size"], 2)

    @unittest.skipUnless(os.getenv("CHECK_SPEECH") == "1", "Hosted recognition test")
    def test_decode_fixture(self):
        with TemporaryDirectory() as tmp:
            audio = Path(tmp) / "speech.wav"
            subprocess.run(["espeak-ng", "-v", "en-us", "-s", "145", "-w", str(audio),
                            "The quick brown fox jumps over the lazy dog. The weather is clear today."],
                           check=True, timeout=10)
            rows = caption._speech(audio, dict(language="en", asr=["base.en","base"]), 12, lambda v: None)
            self.assertTrue(rows)
            self.assertTrue(all(0 <= a < b <= 12 and t for a, b, t in rows))

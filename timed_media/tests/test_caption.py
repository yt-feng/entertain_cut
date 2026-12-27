"""Exercise timing and output validation without remote requests or decoding."""
import json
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

    @patch("httpx.post")
    def test_credentials_failure_is_not_retried(self, post):
        post.return_value = SimpleNamespace(status_code=401)
        with self.assertRaisesRegex(RuntimeError, "^caption_auth$"):
            caption._translate(self.row, self.cfg, "sample", "screen", self.windows)
        self.assertEqual(post.call_count, 1)

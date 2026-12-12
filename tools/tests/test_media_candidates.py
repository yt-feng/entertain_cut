"""Offline checks for a preview search."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_candidates as search


class CandidateTest(unittest.TestCase):
    cfg = dict(terms=["example"], groups={"example":"example"}, skip="blocked",
               likes=40, comments=2, window=50, ratio=.05, max_fans=5000)

    def test_counts(self):
        for x in ("--", "1.3万+", "不可见", -1, True, None, 3.5):
            self.assertIsNone(search.count(x))
        self.assertEqual(search.count("5000"), 5000)
        self.assertEqual(search.profile_count({"data":{"user":{"uid":"12","follower_count":34}}}, {"uid":12}), 34)
        self.assertIsNone(search.profile_count({"data":{"user":{"uid":"11","follower_count":34}}}, {"uid":12}))

    def test_gates(self):
        self.assertIsNone(search.topic("other #example", self.cfg))
        self.assertIsNone(search.topic("example #blocked", self.cfg))
        self.assertEqual(search.topic("EXAMPLE", self.cfg), "example")
        item = {"like_count":250,"comment_count":2}
        for x in (None, 0, 5001):
            self.assertFalse(search.valid(item, x, self.cfg))
        self.assertTrue(search.valid(item, 5000, self.cfg))
        self.assertFalse(search.valid({**item, "like_count":249}, 5000, self.cfg))
        self.assertFalse(search.valid({**item, "comment_count":1}, 5000, self.cfg))

    def test_freshness_duplicates_and_export(self):
        sample = dict(aweme_id="10000000001", author=dict(nickname="test", follower_count=2000),
                      create_time=499_998, desc="Example demo", statistics=dict(digg_count=505,comment_count=20),
                      video=dict(play_addr=dict(url_list=["https://example.com/example.mp4?extra=value"]),
                                 duration=20500))
        rows = [sample, dict(sample, aweme_id="10000000002", create_time=500_001),
                dict(sample, aweme_id="10000000003", create_time=100_000),
                dict(sample, aweme_id="10000000004"), sample]
        result = dict(data={"records":rows}, request_count=1, endpoint="video_v2")
        report = {}
        with patch.object(search.time, "time", return_value=500_000), patch.object(
                search.dy,"request_tikhub_search", return_value=result):
            self.assertEqual(len(search.find(None, self.cfg, report)), 1)
        self.assertEqual(report["counts"]["recent"], 2)
        self.assertNotIn("extra=value", str(report))
        self.assertEqual(report["candidates"][0]["fans"], 2000)

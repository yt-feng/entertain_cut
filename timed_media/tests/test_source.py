"""Offline feed parser and transfer checks."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from timed_media import source


def sample(identifier="12345678", handle="abc", followers=123, **changes):
    row = dict(item_id=identifier, author=dict(unique_id=handle, uid="123", follower_count=followers),
               region="AA", desc="a sample clip", create_time=int(time.time()) - 10,
               video=dict(duration=15000, play_addr=dict(url_list=["https://media/a"])),
               statistics=dict(digg_count=900, comment_count=20, play_count=25000))
    return {**row, **changes}


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(search_url="https://feed/a", profile_url="https://feed/b",
                        country_url="https://feed/c", post_url="https://public/{handle}/{id}",
                        id_field="item_id", media_hosts=["media"], groups=[["one"], ["two"]],
                        countries=["AA", "BB"], search_regions=["AA"], max_days=3,
                        min_duration=3, max_duration=60, max_fans=2000, min_views=5000,
                        likes=200, comments=1, ratio=.3, max_profiles=5, max_accounts=3,
                        fallback={"min_views": 1000}, max_bytes=2000, page_size=10,
                        allow="sample", skip="skip", own="own", language="[a-z]")
        self.calls = []
        self.posts = [sample()]
        self.account = dict(username="abc", country="AA", user_id="123")
        self.profile = dict(unique_id="abc", follower_count=50)

    def respond(self, req):
        self.calls.append(req.url)
        if req.url.path == "/a":
            data = self.posts
        elif req.url.path == "/b":
            data = self.profile
        else:
            data = self.account
        return httpx.Response(200, json={"data": data})

    def candidates(self, attempt=0, ids=(), handles=()):
        client = httpx.Client(transport=httpx.MockTransport(self.respond))
        with patch.object(source.httpx, "Client", return_value=client):
            return list(source.discover(self.cfg, "unused", attempt, ids, handles))

    def test_search_excludes_embeds_and_unsupported_types(self):
        for name in ("is_repost", "is_ads", "duet_from_id", "stitch_from_id", "forward_item"):
            row = sample(**{name: 1}, nested=sample("22222222"))
            self.assertEqual(list(source._parse(row, self.cfg)), [])
        self.posts = [sample(video=None), sample(desc="unrelated"), sample(desc="skip sample"),
                      sample(region="CC"), sample(create_time=10), sample(followers=9000),
                      sample(video=dict(duration=16000, bit_rate=[None], play_addr=None))]
        self.assertEqual(self.candidates(), [])
        self.assertEqual(len(self.calls), 1)

    def test_country_and_identity_are_independently_confirmed(self):
        self.assertEqual(self.candidates()[0]["country"], "AA")
        for change in (dict(country="BB"), dict(country=""), dict(user_id="999"),
                       dict(username="other"), dict(user_id="", username="")):
            with patch.dict(self.account, change):
                self.assertFalse(self.candidates())

    def test_missing_follower_count_needs_confirmed_profile(self):
        self.posts = [sample(followers=None)]
        self.assertEqual(self.candidates()[0]["fans"], 50)
        for value in (True, -2, "unknown", None, 0, 3000):
            self.profile["follower_count"] = value
            self.assertFalse(self.candidates())

    def test_exclusions_rank_and_duplicate_author(self):
        self.posts = [sample(followers=800), sample("22222222"), sample("33333333", "other")]
        self.assertEqual([r["id"] for r in self.candidates(handles={"OTHER"})], ["22222222"])
        self.assertEqual(sum(q.path == "/c" for q in self.calls), 1)
        self.assertFalse(self.candidates(ids={"22222222", "12345678"}, handles={"other"}))

    def test_second_attempt_keeps_account_requirements(self):
        self.posts[0]["statistics"]["play_count"] = 3000
        self.assertFalse(self.candidates())
        self.assertEqual(self.candidates(1)[0]["url"], "https://public/abc/12345678")
        self.assertEqual(self.calls[1].params["keyword"], "two")
        self.assertEqual(self.cfg["min_views"], 5000)

    def test_recovery_rotates_groups_and_pages_with_repeated_regions(self):
        self.cfg["search_regions"] = ["AA", "AA", "BB"]
        self.posts = []
        for attempt in range(8):
            self.candidates(attempt)
        self.assertEqual(
            [(url.params["keyword"], url.params["region"], int(url.params["offset"]))
             for url in self.calls],
            [("one", "AA", 0), ("two", "AA", 0),
             ("one", "AA", 10), ("two", "BB", 0),
             ("one", "BB", 0), ("two", "AA", 10),
             ("one", "AA", 20), ("two", "AA", 20)])

    def test_equal_group_and_region_counts_reach_every_pair(self):
        self.cfg["search_regions"] = ["AA", "BB"]
        self.assertEqual([source._search_window(self.cfg, i) for i in range(5)],
                         [(["one"], "AA", 0), (["two"], "BB", 0),
                          (["one"], "BB", 0), (["two"], "AA", 0),
                          (["one"], "AA", 10)])

    def test_transfer_blocks_host_escape_and_truncation(self):
        def respond(req):
            self.assertNotIn("authorization", req.headers)
            self.assertEqual(req.url.host, "media")
            if req.url.path == "/a":
                return httpx.Response(302, headers={"location": "https://external/b"})
            return httpx.Response(200, content=b"x" * (3000 if req.url.path == "/b" else 150))

        def transfer(links):
            client = httpx.Client(transport=httpx.MockTransport(respond))
            with patch.object(source.httpx, "Client", return_value=client), patch.object(source, "_probe", return_value=True):
                return source.fetch({"media": links}, destination, self.cfg)

        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "out.mp4"
            self.assertFalse(transfer(["https://notmedia/a", "http://media/a", "https://private@media/a",
                                       "https://media/a", "https://media/b"]))
            self.assertFalse(destination.exists())
            self.assertTrue(transfer(["https://media/b", "https://media/c"]))
            self.assertEqual(destination.stat().st_size, 150)

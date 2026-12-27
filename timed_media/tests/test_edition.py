import hashlib
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from timed_media import build, edition, render
from timed_media.storage import StorageError


class MemoryStore:
    def __init__(self):
        self.files = {}

    def read(self, day, name):
        return self.files.get((day, name))

    def put(self, day, name, data, *, overwrite=False):
        if not overwrite and (day, name) in self.files:
            raise StorageError("Already exists")
        self.files[day, name] = data if isinstance(data, bytes) else data.read_bytes()

    def list(self, day):
        return {k: len(v) for (d, k), v in self.files.items() if d == day}

    def ensure(self, day):
        pass


class EditionTest(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(ledger="manifest.json", target=2, prefix="Sample", lookback=1, source={},
                        rounds=2, limit_seconds=30, budget=10)
        self.store = MemoryStore()
        self.day = "2025-02-01"
        self.status = edition._read(self.store, self.cfg, self.day)

    @staticmethod
    def item(i):
        return dict(id=str(i), original=str(i), handle="user" + str(i), title="Title " + str(i),
                    size=3, sha256=hashlib.sha256(b"abc").hexdigest())

    def add(self, i):
        edition._publish(self.store, self.cfg, self.status, self.item(i), b"abc")

    def test_idempotent(self):
        self.add(1)
        self.add(2)
        with patch("timed_media.source.discover") as search:
            edition.produce(self.store, self.cfg, self.day, "key", "key")
        search.assert_not_called()
        self.assertEqual(len(self.store.list(self.day)), 3)

    def test_history_and_resumption(self):
        self.add(1)
        self.status["items"][0]["verified"] = False
        edition._save(self.store, self.cfg, self.status)
        with patch("timed_media.source.discover", return_value=iter([self.item(2)])), \
             patch("timed_media.build.compile_item", return_value=(self.item(2), b"abc")):
            edition.produce(self.store, self.cfg, self.day, "key", "key")
        self.assertEqual(edition._history(self.store, self.cfg, dict(day="2025-02-02", items=[]))[0], {"1", "2"})
        state = edition.reconcile(self.store, self.cfg, self.day, audit=True)
        self.assertTrue(all(i["verified"] for i in state["items"]))
        self.assertEqual(len(state["items"]), 2)

    def test_missing_slot(self):
        self.add(1)
        self.add(2)
        del self.store.files[self.day, "Sample_01_Title 1.mp4"]
        state = edition.reconcile(self.store, self.cfg, self.day)
        self.assertEqual(edition._filename(self.cfg, state, "Test"), "Sample_01_Test.mp4")

    def test_untracked_file_never_replaced(self):
        self.store.put(self.day, "Sample_01_x.mp4", b"existing")
        with self.assertRaises(StorageError):
            edition.reconcile(self.store, self.cfg, self.day)

    def test_corruption(self):
        self.add(1)
        self.store.files[self.day, self.status["items"][0]["name"]] = b"xyz"
        with self.assertRaises(StorageError):
            edition.reconcile(self.store, self.cfg, self.day, audit=True)

    def test_incomplete(self):
        with patch("timed_media.source.discover", return_value=iter([])):
            with self.assertRaises(edition.Incomplete):
                edition.produce(self.store, self.cfg, self.day, "key", "key")

    def test_isolated_empty_transfer(self):
        with TemporaryDirectory() as root:
            cfg = dict(source={}, caption={}, style={})
            item = build.compile_item(Path(root), {"media": []}, cfg, "unused", set(), progress=lambda v: None)
            self.assertIsNone(item)

    def test_next_item_after_timeout(self):
        rows = [self.item(i) for i in range(1, 4)]
        results = [TimeoutError("transfer"), (self.item(2), b"abc"), (self.item(3), b"abc")]
        with patch("timed_media.source.discover", return_value=iter(rows)), \
             patch("timed_media.build.compile_item", side_effect=results):
            edition.produce(self.store, self.cfg, self.day, "key", "key")
        state = edition.reconcile(self.store, self.cfg, self.day, audit=True)
        self.assertEqual([x["id"] for x in state["items"]], ["2", "3"])
        self.assertNotIn("progress", state)

    def test_readonly_audit(self):
        self.add(1)
        del self.store.files[self.day, "Sample_01_Title 1.mp4"]
        before = self.store.files.copy()
        edition.reconcile(self.store, self.cfg, self.day, audit=True)
        self.assertEqual(before, self.store.files)

    def test_track_checks(self):
        data = dict(width=1080, height=1920, duration=21, frames=500, audio="sample", start=0.)
        build.verify(data, data)
        for changes in (dict(audio="new"), dict(frames=501), dict(duration=22), dict(width=720), dict(start=1)):
            with self.assertRaises(ValueError):
                build.verify(data, dict(data, **changes))

    @unittest.skipUnless(os.getenv("CHECK_RENDER") == "1", "Hosted render test")
    def test_compile(self):
        with TemporaryDirectory() as d:
            src, dst = Path(d)/"input.mp4", Path(d)/"output.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=360x640:r=25",
                            "-f","lavfi","-i","sine=frequency=330","-t","1","-c:v","libx264","-c:a","aac",
                            str(src)], check=True)
            render.render_original(src, dst, title="Sample", deck=[], highlights=["Sample"], credit="Source",
                                   cues=[dict(start=0, end=.85, text="Hello", keyword="Hello")],
                                   notice="", disclosure="", footer="Preview")
            build.verify(build.probe(src), build.probe(dst))

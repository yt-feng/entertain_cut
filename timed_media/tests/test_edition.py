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

    def test_failed_transfer_is_retryable(self):
        with TemporaryDirectory() as root:
            cfg = dict(source={}, caption={}, style={})
            with self.assertRaisesRegex(RuntimeError, "^transfer_failed$"):
                build.compile_item(Path(root), {"media": []}, cfg, "unused", set(), progress=lambda v: None)

    def test_rejections_expire_and_transient_errors_do_not_follow_them(self):
        rows = [self.item(i) for i in range(1, 4)]
        results = [None, RuntimeError("transfer_failed"), RuntimeError("caption_invalid")]
        with patch("timed_media.source.discover", return_value=iter(rows)), \
             patch("timed_media.build.compile_item", side_effect=results), \
             self.assertRaises(edition.Incomplete):
            edition.produce(self.store, self.cfg, self.day, "key", "key")
        state = edition._read(self.store, self.cfg, self.day)
        self.assertEqual(state["rejected"], ["1"])
        self.assertEqual(state["progress"]["stopped_by"], "rounds")
        self.assertEqual(state["progress"]["errors"], {"transfer_failed": 1, "caption_invalid": 1})
        for day, excluded in [(self.day, {"1"}), ("2025-02-02", {"1"}), ("2025-02-03", set())]:
            current = edition._read(self.store, self.cfg, day)
            self.assertEqual(edition._history(self.store, self.cfg, current)[0], excluded)

    def test_shortfall_resumes_without_reprocessing_or_overwriting(self):
        self.add(1)
        self.cfg["budget"] = 1
        rows = [self.item(2), self.item(3)]
        with patch("timed_media.source.discover", return_value=rows) as search, \
             patch("timed_media.build.compile_item", side_effect=[None, (self.item(3), b"abc")]) as compile_item:
            with self.assertRaises(edition.Incomplete):
                edition.produce(self.store, self.cfg, self.day, "key", "key")
            state = edition._read(self.store, self.cfg, self.day)
            self.assertEqual(state["progress"]["stopped_by"], "budget")
            self.assertEqual(state["progress"]["processed"], 1)
            edition.produce(self.store, self.cfg, self.day, "key", "key")
            self.assertEqual([call.args[2] for call in search.call_args_list], [0, 1])
            self.assertEqual([call.args[1]["id"] for call in compile_item.call_args_list], ["2", "3"])
        state = edition.reconcile(self.store, self.cfg, self.day, audit=True)
        self.assertEqual([row["id"] for row in state["items"]], ["1", "3"])
        self.assertNotIn("progress", state)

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

    def test_recover_interrupted_replacement(self):
        self.add(1)
        row = self.status["items"][0]
        new = b"new contents"
        row["pending_revision"] = dict(size=len(new), tracks={}, revision="r",
                                       sha256=hashlib.sha256(new).hexdigest())
        for content in (b"abc", new, b"xyz", None):
            with self.subTest(content=content):
                edition._save(self.store, self.cfg, self.status)
                key = self.day, row["name"]
                if content is None:
                    del self.store.files[key]
                else:
                    self.store.files[key] = content
                if content not in (b"abc", new):
                    with self.assertRaises(StorageError):
                        edition.reconcile(self.store, self.cfg, self.day)
                    continue
                edition.reconcile(self.store, self.cfg, self.day)
                saved = edition._read(self.store, self.cfg, self.day)["items"][0]
                self.assertNotIn("pending_revision", saved)
                self.assertEqual(saved["sha256"], hashlib.sha256(content).hexdigest())
                self.assertEqual(saved.get("revision") == "r", content == new)

    def test_revision_scope_and_replay(self):
        self.add(1)
        self.add(2)
        self.cfg["style"] = dict(credit="Ref @{handle}", compact=True)
        tracks = dict(width=1080, height=1920, duration=10, frames=300, audio="sound", start=0.)
        inputs = {}
        for row in self.status["items"]:
            row["tracks"] = tracks
            inputs[row["id"]] = dict(portrait=True, sha256=row["sha256"], handle=row["handle"])
        edition._save(self.store, self.cfg, self.status)
        plan = dict(day=self.day, inputs=inputs)
        args = self.store, self.cfg, self.day
        before = self.store.files.copy()
        with self.assertRaises(ValueError):
            edition.revise_edition(*args, dict(plan, day="2020-01-01"))
        with self.assertRaises(edition.Incomplete):
            edition.revise_edition(*args, dict(plan, inputs={}))
        def replace(source, output, field, **style):
            output.write_bytes(style["credit"].encode())
        with patch("timed_media.revise.replace_credits", side_effect=replace) as render_call, \
             patch("timed_media.build.probe", return_value=tracks) as probe:
            with patch.dict(inputs["2"], {"sha256": "stale"}), self.assertRaises(StorageError):
                edition.revise_edition(*args, plan)
            probe.side_effect = [tracks, dict(tracks, audio="wrong")]
            with self.assertRaises(ValueError):
                edition.revise_edition(*args, plan)
            self.assertEqual(self.store.files, before)
            probe.side_effect = None
            edition.revise_edition(*args, plan)
            render_call.reset_mock()
            edition.revise_edition(*args, plan)
            render_call.assert_not_called()
        for row in edition.reconcile(*args, audit=True)["items"]:
            self.assertEqual(self.store.read(self.day, row["name"]), ("Ref @" + row["handle"]).encode())

    @unittest.skipUnless(os.getenv("CHECK_RENDER") == "1", "Hosted render test")
    def test_compile(self):
        with TemporaryDirectory() as d:
            src, dst = Path(d)/"input.mp4", Path(d)/"output.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=360x640:r=25",
                            "-f","lavfi","-i","sine=frequency=330","-t","1","-c:v","libx264","-c:a","aac",
                            str(src)], check=True)
            render.render_original(src, dst, title="Sample", deck=[], highlights=["Sample"], credit="Source",
                                   cues=[dict(start=0, end=.85, text="Hello", keyword="Hello")],
                                   notice="Example", disclosure="One\nTwo", footer="Preview", compact=True)
            build.verify(build.probe(src), build.probe(dst))
            # Check the encoded frame as well as the transparent layout. The
            # title must be below the controls and above the original footage.
            frame = subprocess.check_output([
                *render.FFMPEG, "-i", str(dst), "-frames:v", "1", "-an",
                "-pix_fmt", "gray", "-f", "rawvideo", "-",
            ])
            self.assertLess(max(frame[:150 * render.W]), 150)
            self.assertLess(max(frame[200 * render.W:225 * render.W]), 150)
            self.assertGreater(max(frame[232 * render.W:312 * render.W]), 200)
            self.assertLess(max(frame[316 * render.W:330 * render.W]), 150)

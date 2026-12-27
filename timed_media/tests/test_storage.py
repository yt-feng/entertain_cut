"""Offline coverage for date-partitioned deliveries."""
from pathlib import Path
from unittest import TestCase, mock
from urllib.parse import quote
from xml.etree import ElementTree as ET

import httpx

from timed_media.storage import Delivery, StorageError


DAY = "2031-02-03"
GROUP = "A + B"
LABEL = "Café #1"
BASE = "/dav/" + LABEL
DIRECTORY = f"{BASE}/{DAY}/{GROUP}/"


class StorageTests(TestCase):
    def setUp(self):
        self.dirs = {BASE + "/"}
        self.objects = {}
        self.requests = []
        self.modes = []
        self.errors = []
        client = httpx.Client
        self.dispatch = self.route
        transport = httpx.MockTransport(lambda req: self.dispatch(req))
        factory = mock.patch("timed_media.storage.httpx.Client",
                             side_effect=lambda **kw: client(transport=transport, **kw))
        factory.start()
        self.addCleanup(factory.stop)
        sleeper = mock.patch("timed_media.storage.time.sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)
        self.cfg = dict(root=LABEL, day_first=True, collection=GROUP, base_url="https://example/dav")
        self.store = Delivery(self.cfg, "test", "test")
        self.addCleanup(self.store.close)

    def route(self, request):
        self.requests.append(request)
        method, path = request.method, request.url.path
        if self.errors:
            return httpx.Response(self.errors.pop(0), headers={"Retry-After": "9"})
        if method == "MKCOL":
            if path in self.dirs:
                return httpx.Response(405)
            self.assertIn(path.rstrip("/").rpartition("/")[0] + "/", self.dirs)
            self.dirs.add(path)
            return httpx.Response(201)
        if method == "GET":
            if path in self.objects:
                return httpx.Response(200, content=self.objects[path])
            return httpx.Response(404)
        if method == "PUT":
            mode = self.modes.pop(0) if self.modes else "ok"
            if mode == "busy":
                return httpx.Response(503)
            if mode == "race":
                self.objects[path] = b"other"
            if path in self.objects and request.headers.get("If-None-Match") == "*":
                return httpx.Response(412)
            self.assertEqual(len(request.content), int(request.headers["Content-Length"]))
            self.objects[path] = request.content
            if mode == "lost":
                raise httpx.ReadTimeout("private diagnostic")
            if mode == "short":
                self.objects[path] = request.content[:-1]
            return httpx.Response(201)
        self.assertEqual(method, "PROPFIND")
        self.assertEqual(request.headers["Depth"], "1")
        if path not in self.dirs:
            return httpx.Response(404)
        root = ET.Element("{DAV:}multistatus")
        for key in (*self.dirs, *self.objects):
            if not key.startswith(path):
                continue
            item = ET.SubElement(root, "{DAV:}response")
            ET.SubElement(item, "{DAV:}href").text = quote(key)
            stat = ET.SubElement(item, "{DAV:}propstat")
            ET.SubElement(stat, "{DAV:}status").text = "HTTP/1.1 200 OK"
            prop = ET.SubElement(stat, "{DAV:}prop")
            if key in self.objects:
                ET.SubElement(prop, "{DAV:}getcontentlength").text = str(len(self.objects[key]))
            else:
                ET.SubElement(ET.SubElement(prop, "{DAV:}resourcetype"), "{DAV:}collection")
        return httpx.Response(207, content=ET.tostring(root))

    def test_partitioning_and_encoded_paths(self):
        self.assertEqual(self.store.list(DAY), {})
        self.assertIsNone(self.store.read(DAY, "_state.json"))
        self.store.ensure(DAY)
        self.store.ensure(DAY)
        self.assertIn(DIRECTORY, self.dirs)
        self.assertIn(b"Caf%C3%A9%20%231", self.requests[-1].url.raw_path)
        self.assertIn(b"A%20%2B%20B", self.requests[-1].url.raw_path)
        self.dirs.update({BASE + "/other/", BASE + "/2031-02-01/"})
        self.assertEqual(self.store.list_days(), ["2031-02-01", DAY])
        self.objects[DIRECTORY + "nested/unrelated"] = b"hello"
        self.assertEqual(self.store.list(DAY), {})

    def test_conditional_put_and_state_replacement(self):
        self.store.ensure(DAY)
        self.store.put(DAY, "_state.json", b"first")
        self.store.put(DAY, "_state.json", b"first")
        with self.assertRaises(StorageError):
            self.store.put(DAY, "_state.json", b"other")
        self.assertEqual(self.store.read(DAY, "_state.json"), b"first")
        self.store.put(DAY, "_state.json", b"other", overwrite=True)
        self.assertEqual(self.store.read(DAY, "_state.json"), b"other")
        self.assertEqual(sum(req.method == "PUT" for req in self.requests), 2)

    def test_transient_upload_verifies_before_retry(self):
        self.store.ensure(DAY)
        self.modes.extend(["busy", "lost"])
        self.store.put(DAY, "sample.bin", Path(__file__))
        self.assertEqual(self.store.list(DAY), {"sample.bin": Path(__file__).stat().st_size})
        self.assertEqual(sum(req.method == "PUT" for req in self.requests), 2)
        self.assertEqual(self.objects[DIRECTORY + "sample.bin"], Path(__file__).read_bytes())

    def test_short_upload_and_conflicting_create(self):
        self.store.ensure(DAY)
        self.modes.extend(["short", "race"])
        with self.assertRaises(StorageError):
            self.store.put(DAY, "sample", b"first")
        with self.assertRaises(StorageError):
            self.store.put(DAY, "raced", b"first")
        self.assertEqual(self.objects[DIRECTORY + "raced"], b"other")

    def test_status_handling_is_bounded(self):
        self.errors.extend([429, 403])
        with self.assertRaisesRegex(StorageError, "^GET status 403$"):
            self.store.read(DAY, "private")
        self.sleep.assert_called_once_with(9)
        self.errors.extend([503] * 7)
        with self.assertRaisesRegex(StorageError, "^PROPFIND retries exhausted$"):
            self.store.list(DAY)
        self.assertEqual(len(self.errors), 3)

    def test_invalid_partitions_are_rejected_before_requests(self):
        for name in ("..", "nested/path", "bad\\path"):
            with self.assertRaises(ValueError):
                self.store.put(DAY, name, b"")
        with self.assertRaises(ValueError):
            self.store.ensure("2031-02-30")
        self.assertFalse(self.requests)

    def test_redirects_do_not_share_authentication(self):
        self.store._read_hosts.add(".example")
        calls = []

        def redirect(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(302, headers={"Location": "https://cdn.example/item"})
            return httpx.Response(200, content=b"data")

        self.dispatch = redirect
        self.assertEqual(self.store.read(DAY, "_state.json"), b"data")
        self.assertIn("Authorization", calls[0].headers)
        self.assertNotIn("Authorization", calls[1].headers)

    def test_untrusted_redirects_fail_closed(self):
        for dest in ["http://example/item", "https://other/item", "https://user@example/item"]:
            self.dispatch = lambda request: httpx.Response(302, headers={"Location": dest})
            with self.assertRaisesRegex(StorageError, "Untrusted download redirect"):
                self.store.read(DAY, "_state.json")

    def test_missing_mount_prefix(self):
        root = ET.Element("{DAV:}multistatus")
        for path in (DIRECTORY, DIRECTORY + "item", DIRECTORY + "other/item", "/other/item2"):
            resp = ET.SubElement(root, "{DAV:}response")
            ET.SubElement(resp, "{DAV:}href").text = quote(path.removeprefix("/dav"))
            stat = ET.SubElement(resp, "{DAV:}propstat")
            prop = ET.SubElement(stat, "{DAV:}prop")
            ET.SubElement(prop, "{DAV:}getcontentlength").text = "8"
        self.dispatch = lambda request: httpx.Response(207, content=ET.tostring(root))
        self.assertEqual(self.store.list(DAY), {"item": 8})

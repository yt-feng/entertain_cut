"""Deliver files to date-partitioned WebDAV collections."""
from __future__ import annotations

import time
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
from xml.etree import ElementTree as ET

import httpx


class StorageError(RuntimeError):
    """Operation and status only, without credentials, URLs or response bodies."""


def _segment(name: str) -> str:
    if not name or name in {".", ".."} or any(c in name for c in ("/", "\\", "\x00", "\r", "\n")):
        raise ValueError("Invalid path segment")
    return quote(name, safe="")


def _date(value: str) -> str:
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError("Invalid date partition")


def _parse(url: str, content: bytes, prefix: str = "") -> dict[str, int | None]:
    """Return one level of names. Collections have no size and unknown sizes are -1."""
    try:
        xml = ET.fromstring(content)
    except ET.ParseError:
        raise StorageError("Invalid collection response") from None
    if xml.tag != "{DAV:}multistatus" or not xml.findall("{DAV:}response"):
        raise StorageError("Missing collection response")
    parent = unquote(urlsplit(url).path).rstrip("/")
    # Some servers omit the mount path in absolute hrefs.
    accepted = {parent, parent.removeprefix(prefix)}
    entries = {}
    for response in xml.findall("{DAV:}response"):
        href = response.findtext("{DAV:}href")
        if not href:
            raise StorageError("Missing resource identifier")
        path = unquote(urlsplit(urljoin(url, href)).path)
        base, _, name = path.rstrip("/").rpartition("/")
        if base not in accepted or not name or name in {".", ".."}:
            continue
        collection = path.endswith("/")
        size = -1
        for item in response.findall("{DAV:}propstat"):
            status = item.findtext("{DAV:}status", "")
            if status and " 200 " not in status + " ":
                continue
            prop = item.find("{DAV:}prop")
            if prop is None:
                continue
            collection |= prop.find("{DAV:}resourcetype/{DAV:}collection") is not None
            length = prop.findtext("{DAV:}getcontentlength", "").strip()
            if length.isdecimal():
                size = int(length)
        entries[name] = None if collection else size
    return entries


def _pause(attempt: int, response: httpx.Response | None = None) -> None:
    delay = min(30, 2 ** attempt)
    if response is not None:
        seconds = response.headers.get("Retry-After", "").strip()
        if seconds.isdecimal():
            delay = min(90, max(delay, int(seconds)))
    time.sleep(delay)


class Delivery:
    def __init__(self, cfg: dict, user: str, password: str):
        endpoint = cfg["base_url"].rstrip("/")
        parts = urlsplit(endpoint)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.query or parts.fragment or not user or not password):
            raise ValueError("Invalid storage configuration")
        root = "/".join(_segment(s) for s in cfg["root"].strip("/").split("/"))
        self._root = f"{endpoint}/{root}/"
        self._prefix = unquote(parts.path).rstrip("/")
        self._read_hosts = {parts.hostname.lower(), *(host.lower() for host in cfg.get("read_hosts", []))}
        self._collection = _segment(cfg["collection"])
        self._day_first = cfg.get("day_first", False)
        self._attempts = min(5, max(1, int(cfg.get("attempts", 4))))
        timeout = httpx.Timeout(120, connect=20, write=300)
        self._client = httpx.Client(auth=(user, password), follow_redirects=False, timeout=timeout)
        self._downloads = httpx.Client(follow_redirects=False, timeout=timeout)

    def close(self) -> None:
        self._client.close()
        self._downloads.close()

    def _directories(self, day: str) -> tuple[str, str]:
        keys = (_date(day), self._collection)
        first, second = keys if self._day_first else keys[::-1]
        parent = self._root + first + "/"
        return parent, parent + second + "/"

    def _request(self, method: str, url: str, *, download: bool = False, **kwargs) -> httpx.Response:
        """Retries are safe for reads and collection creation. Check PUTs separately."""
        client = self._downloads if download else self._client
        for i in range(self._attempts):
            try:
                result = client.request(method, url, **kwargs)
            except httpx.InvalidURL:
                raise StorageError("Invalid storage URL") from None
            except httpx.HTTPError:
                result = None
            if result is not None and result.status_code not in {
                408, 423, 425, 429, 500, 502, 503, 504
            }:
                return result
            if i + 1 < self._attempts:
                _pause(i, result)
        raise StorageError(f"{method} retries exhausted")

    def ensure(self, day: str) -> None:
        for path in self._directories(day):
            result = self._request("MKCOL", path)
            if result.status_code not in (200, 201, 204, 405):
                raise StorageError(f"MKCOL status {result.status_code}")

    def _entries(self, url: str) -> dict[str, int | None]:
        result = self._request("PROPFIND", url, headers={"Depth": "1"})
        if result.status_code == 404:
            return {}
        if result.status_code not in (200, 207):
            raise StorageError(f"PROPFIND status {result.status_code}")
        return _parse(url, result.content, self._prefix)

    def list_days(self) -> list[str]:
        """When date is the outer key, there can be other collections on that date."""
        url = self._root if self._day_first else self._root + self._collection + "/"
        dates = []
        for name, size in self._entries(url).items():
            if size is None:
                try:
                    dates.append(_date(name))
                except ValueError:
                    continue
        return sorted(dates)

    def list(self, day: str) -> dict[str, int]:
        entries = self._entries(self._directories(day)[1])
        return {name: size for name, size in entries.items() if size is not None}

    def read(self, day: str, name: str) -> bytes | None:
        url = self._directories(day)[1] + _segment(name)
        for hop in range(4):
            result = self._request("GET", url, download=hop > 0)
            if result.status_code == 404 and hop == 0:
                return None
            if result.status_code == 200:
                return result.content
            if not result.has_redirect_location:
                raise StorageError(f"GET status {result.status_code}")
            try:
                target = result.url.join(result.headers["Location"])
            except (ValueError, httpx.InvalidURL):
                raise StorageError("Invalid download redirect") from None
            allowed = any(target.host == host or (host.startswith(".") and target.host.endswith(host))
                          for host in self._read_hosts)
            if not allowed or target.scheme != "https" or target.userinfo or target.port not in (443, None):
                raise StorageError("Untrusted download redirect")
            url = str(target)
        raise StorageError("Too many download redirects")

    def put(self, day: str, name: str, data: bytes | Path, *, overwrite: bool = False) -> None:
        """Conditionally create a file. Verify server state before repeating any PUT."""
        directory = self._directories(day)[1]
        url = directory + _segment(name)
        size = len(data) if isinstance(data, bytes) else data.stat().st_size
        headers = {"Content-Length": str(size), "Content-Type": "application/octet-stream"}
        if not overwrite:
            headers["If-None-Match"] = "*"
            existing = self._entries(directory)
            if name in existing:
                if existing[name] == size and self.read(day, name) == (
                    data if isinstance(data, bytes) else data.read_bytes()
                ):
                    return
                raise StorageError("Destination already occupied")
        for i in range(self._attempts):
            with nullcontext(data) if isinstance(data, bytes) else data.open("rb") as body:
                try:
                    result = self._client.put(url, headers=headers, content=body)
                except httpx.HTTPError:
                    result = None
            status = result.status_code if result is not None else 0
            if status not in {0, 200, 201, 204, 408, 412, 423, 425, 429, 500, 502, 503, 504}:
                raise StorageError(f"PUT status {status}")
            if status not in {200, 201, 204}:
                _pause(i, result)
            files = self._entries(directory)
            if files.get(name) == size:
                if isinstance(data, bytes):
                    if self.read(day, name) == data:
                        return
                elif status in {200, 201, 204} or self.read(day, name) == data.read_bytes():
                    return
            if name in files and not overwrite:
                raise StorageError("Stored file verification failed")
            if i + 1 < self._attempts and status in {200, 201, 204}:
                _pause(i)
        raise StorageError("PUT verification retries exhausted")

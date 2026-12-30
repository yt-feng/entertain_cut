"""Publish a date-partitioned edition with resumable, verified transfers."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time
from zoneinfo import ZoneInfo

from .storage import Delivery, StorageError


class Incomplete(RuntimeError):
    pass


def _date(cfg):
    return datetime.now(ZoneInfo(cfg["zone"])).date().isoformat()


def _read(store, cfg, day):
    raw = store.read(day, cfg["ledger"])
    if raw is None:
        return {"day": day, "items": [], "round": 0, "rejected": []}
    data = json.loads(raw)
    if (data.get("day") != day or not isinstance(data.get("items"), list)
            or not isinstance(data.get("round"), int)):
        raise StorageError("Unrecognized index")
    return data


def _save(store, cfg, status):
    value = json.dumps(status, ensure_ascii=False, indent=2).encode()
    store.put(status["day"], cfg["ledger"], value, overwrite=True)


def _confirm(store, day, row):
    data = store.read(day, row["name"])
    if not data or hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise StorageError("Readback mismatch")
    return data


def _resolve_revision(store, day, row):
    """A lost response may leave either the prior or updated file on the server."""
    pending = row.pop("pending_revision")
    data = store.read(day, row["name"])
    digest = hashlib.sha256(data or b"").hexdigest()
    if data and digest == pending["sha256"]:
        row.update({k: pending[k] for k in ("size", "sha256", "tracks", "revision")})
    elif not data or digest != row["sha256"]:
        raise StorageError("Unrecognized revision")


def reconcile(store, cfg, day, *, audit=False):
    """Reconcile an upload interrupted on either side of a successful PUT."""
    status = _read(store, cfg, day)
    files = store.list(day)
    used, handles, digests, names = set(), set(), set(), set()
    keep = []
    changed = False
    for item in status["items"]:
        name = item["name"]
        handle = item["handle"].casefold()
        if "pending_revision" in item:
            _resolve_revision(store, day, item)
            changed = True
        if name not in files:
            changed = True
            continue
        if (not name.startswith(cfg["prefix"] + "_") or not name.endswith(".mp4")
                or files[name] != item["size"] or item["size"] <= 0
                or item["id"] in used or item["original"] in digests
                or handle in handles or name in names):
            raise StorageError("Invalid stored edition")
        if not item.get("verified") or audit:
            _confirm(store, day, item)
            if not item.get("verified"):
                changed = True
                item["verified"] = True
        keep.append(item)
        used.add(item["id"])
        digests.add(item["original"])
        handles.add(handle)
        names.add(name)
    if len(keep) > cfg["target"] or any(
        f.startswith(cfg["prefix"] + "_") and f.endswith(".mp4") and f not in names for f in files
    ):
        raise StorageError("Untracked file or overfull edition")
    status["items"] = keep
    if changed and not audit:
        _save(store, cfg, status)
    return status


def _history(store, cfg, status):
    used = set(cfg.get("exclude", ()))
    known = set()
    day = date.fromisoformat(status["day"])
    for i in range(cfg["lookback"] + 1):
        data = status if not i else _read(store, cfg, (day - timedelta(days=i)).isoformat())
        used.update(data.get("rejected", ()))
        for row in data["items"]:
            used.add(row["id"])
            known.add(row["original"])
    return used, known


def _filename(cfg, status, title):
    title = re.sub(r'[/\\<>:"|?*\x00-\x1f]', "", title).strip(" .")[:45]
    for index in range(1, cfg["target"] + 1):
        prefix = f'{cfg["prefix"]}_{index:02d}_'
        if not any(row["name"].startswith(prefix) for row in status["items"]):
            return prefix + title + ".mp4"
    raise StorageError("No available slot")


def _publish(store, cfg, status, item, path):
    """Write intent before the file, so an ambiguous response never causes a duplicate."""
    item["name"] = _filename(cfg, status, item["title"])
    item["verified"] = False
    status["items"].append(item)
    _save(store, cfg, status)
    store.put(status["day"], item["name"], path)
    _confirm(store, status["day"], item)
    item["verified"] = True
    _save(store, cfg, status)


def revise_edition(store, cfg, day, plan):
    """Update only explicitly selected, verified files. Never select new media."""
    from . import build, revise

    if plan.get("day") != day or not cfg["style"].get("compact"):
        raise ValueError("Invalid revision request")
    status = reconcile(store, cfg, day)
    inputs = plan["inputs"]
    if len(status["items"]) != cfg["target"] or set(inputs) != {r["id"] for r in status["items"]}:
        raise Incomplete("Revision input mismatch")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        updates = []
        for index, row in enumerate(status["items"]):
            spec = inputs[row["id"]]
            style = build.credit_style(cfg, row)
            revision = hashlib.sha256(json.dumps([spec, style], sort_keys=True).encode()).hexdigest()
            if row.get("revision") == revision:
                _confirm(store, day, row)
                continue
            if (row["sha256"] != spec["sha256"] or not isinstance(spec["portrait"], bool)
                    or row["handle"] != spec["handle"]):
                raise StorageError("Unexpected revision input")
            src, dst = root / "source.mp4", root / f"{index}.mp4"
            src.write_bytes(_confirm(store, day, row))
            revise.replace_credits(src, dst, root / "field.mp4", portrait=spec["portrait"], **style)
            tracks = build.probe(dst)
            build.verify(row["tracks"], tracks)
            updates.append((row, dst, dict(tracks=tracks, size=dst.stat().st_size,
                                           sha256=build.checksum(dst), revision=revision)))

        # Finish rendering and validating the whole set before the first replacement.
        for row, path, replacement in updates:
            _confirm(store, day, row)
            row["pending_revision"] = replacement
            _save(store, cfg, status)
            store.put(day, row["name"], path, overwrite=True)
            _confirm(store, day, dict(row, **replacement))
            row.update(row.pop("pending_revision"))
            _save(store, cfg, status)


def produce(store, cfg, day, feed_key, caption_key):
    from . import build, source

    status = reconcile(store, cfg, day)
    if len(status["items"]) == cfg["target"]:
        return
    store.ensure(day)
    used, known = _history(store, cfg, status)
    handles = {r["handle"].casefold() for r in status["items"]}
    deadline = time.monotonic() + cfg["limit_seconds"]
    attempted = 0
    errors = Counter()
    saved_at = 0
    def progress(stage, **numbers):
        nonlocal saved_at
        now = time.monotonic()
        snapshot = status.setdefault("progress", {})
        snapshot.update(stage=stage, processed=attempted, errors=dict(errors), **numbers)
        if now - saved_at >= 25:
            saved_at = now
            snapshot["timestamp"] = int(time.time())
            _save(store, cfg, status)

    for _ in range(cfg["rounds"]):
        if attempted >= cfg["budget"] or time.monotonic() >= deadline:
            break
        attempt = status["round"]
        status["round"] += 1
        status["progress"] = {}
        saved_at = 0
        progress("search")
        for row in source.discover(cfg["source"], feed_key, attempt, used, handles, progress=progress):
            if attempted >= cfg["budget"] or time.monotonic() >= deadline:
                break
            handle = row["handle"].casefold()
            if handle in handles or row["id"] in used:
                continue
            used.add(row["id"])
            attempted += 1
            with TemporaryDirectory() as root:
                try:
                    result = build.compile_item(Path(root), row, cfg, caption_key, known, progress=progress)
                except StorageError:
                    raise
                except Exception as exc:
                    if str(exc) in {"caption_auth", "caption_model"}:
                        raise
                    code = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                    if not re.fullmatch("[a-zA-Z_]{1,32}", code):
                        code = "worker_error"
                    errors[code] += 1
                    if code == "caption_service" and errors[code] >= 3:
                        raise
                    continue
                if not result:
                    status["rejected"].append(row["id"])
                    continue
                item, output = result
                if any(v["title"] == item["title"] for v in status["items"]):
                    continue
                status["progress"].update(stage="upload", timestamp=int(time.time()))
                if len(status["items"]) + 1 == cfg["target"]:
                    status.pop("progress", None)
                _publish(store, cfg, status, item, output)
                handles.add(handle)
                known.add(item["original"])
            if len(status["items"]) >= cfg["target"]:
                return
    # The last checkpoint can precede the last item, especially on a short failure.
    stop = ("budget" if attempted >= cfg["budget"] else
            "deadline" if time.monotonic() >= deadline else "rounds")
    status.setdefault("progress", {}).update(stage="incomplete", stopped_by=stop,
                                            processed=attempted, errors=dict(errors),
                                            timestamp=int(time.time()))
    _save(store, cfg, status)
    if errors:
        raise Incomplete("Processing error", errors.most_common(1)[0][0])
    raise Incomplete("No eligible items" if not attempted else "Insufficient accepted items")


def run(operation):
    cfg = json.loads(os.environ.pop("MEDIA_PROFILE"))
    username, password = (os.environ.pop(k).strip() for k in ("STORE_USER", "STORE_PASSWORD"))
    feed_key, caption_key = (os.environ.pop(k, "").strip() for k in ("FEED_KEY", "CAPTION_KEY"))
    if not 0 < cfg["target"] <= 20:
        raise ValueError("Invalid edition size")
    day = os.environ.get("PARTITION") or _date(cfg)
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("Invalid partition")
    with closing(Delivery(cfg["storage"], username, password)) as store:
        if operation == "publish":
            if not feed_key or not caption_key:
                raise ValueError("Missing provider credentials")
            produce(store, cfg, day, feed_key, caption_key)
        elif operation == "revise":
            revise_edition(store, cfg, day, json.loads(os.environ.pop("REVISION_PLAN")))
        status = reconcile(store, cfg, day, audit=operation == "audit")
        complete = len(status["items"]) == cfg["target"]
        if operation == "check":
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                print("required=" + str(not complete).lower(), file=f)
                print("partition=" + day, file=f)
        elif operation not in {"publish", "audit", "verify", "revise"} or not complete:
            raise Incomplete("Incomplete edition")


if __name__ == "__main__":
    try:
        run(sys.argv[1])
    except Exception as exc:
        # Never expose input text, endpoints, credentials or paths in build logs.
        code = type(exc).__name__
        if isinstance(exc, (Incomplete, StorageError)):
            code = re.sub("[^A-Za-z0-9 _]", "", str(exc))[:70]
        elif str(exc) in {"feed_auth", "caption_auth", "caption_model", "caption_service"}:
            code = str(exc)
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            print("reason=" + code, file=f)
        sys.exit(1)

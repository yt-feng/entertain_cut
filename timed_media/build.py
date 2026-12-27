"""Compile and validate an original-audio, captioned video."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import subprocess

from . import caption, render, source


def checksum(data):
    if isinstance(data, bytes):
        return hashlib.sha256(data).hexdigest()
    with data.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def probe(path):
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_streams",
        "-show_format", "-of", "json", str(path)], timeout=30)
    info = json.loads(raw)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    duration = float(info["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0 or audio["codec_name"] != "aac":
        raise ValueError("Unsupported input")
    digest = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", str(path),
        "-map", "0:a:0", "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-"], timeout=90)
    return dict(duration=duration, frames=int(video["nb_frames"]),
                width=video["width"], height=video["height"],
                start=float(audio.get("start_time", 0)), audio=digest.decode().strip())


def verify(original, compiled):
    if (compiled["width"], compiled["height"]) != (render.W, render.H):
        raise ValueError("Invalid dimensions")
    if (abs(compiled["duration"] - original["duration"]) > .12
            or abs(compiled["start"] - original["start"]) > .04
            or compiled["frames"] != original["frames"]
            or compiled["audio"] != original["audio"]):
        raise ValueError("Track mismatch")


def compile_item(root: Path, row, cfg, api_key, known):
    raw = root / "input.mp4"
    output = root / "output.mp4"
    if not source.fetch(row, raw, cfg["source"]):
        return None
    digest = checksum(raw)
    if digest in known:
        return None
    original = probe(raw)
    row["duration"] = original["duration"]
    if original["frames"] <= 0 or min(original["width"], original["height"]) < 320:
        return None
    layout = caption.prepare(raw, row, cfg["caption"], api_key)
    if not layout or not layout["cues"]:
        return None
    style = dict(cfg["style"])
    style["credit"] = style["credit"].format(handle=row["handle"])
    render.render_original(raw, output, **layout, **style)
    compiled = probe(output)
    verify(original, compiled)
    item = {k: row[k] for k in (
        "id", "handle", "url", "country", "post_region", "created",
        "fans", "likes", "comments", "views", "shares"
    )}
    item.update(title=layout["title"], cues=layout["cues"], original=digest,
                tracks=compiled, size=output.stat().st_size, sha256=checksum(output))
    return item, output

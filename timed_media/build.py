"""Compile and validate an original-audio, captioned video."""
from __future__ import annotations

import hashlib
import json
import math
import os
import signal
import sys
import time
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


def credit_style(cfg, row):
    style = dict(cfg["style"])
    style["credit"] = style["credit"].format(handle=row["handle"].lstrip("@"))
    return style


def _compile(root: Path, row, cfg, api_key, known):
    raw = root / "input.mp4"
    output = root / "output.mp4"
    step = root / "stage"
    step.write_text("transfer")
    if not source.fetch(row, raw, cfg["source"]):
        # An unavailable download says nothing about the material itself.
        raise RuntimeError("transfer_failed")
    digest = checksum(raw)
    if digest in known:
        return None
    original = probe(raw)
    row["duration"] = original["duration"]
    if original["frames"] <= 0 or min(original["width"], original["height"]) < 320:
        return None
    step.write_text("captions")
    layout = caption.prepare(raw, row, cfg["caption"], api_key, progress=step.write_text)
    if not layout or not layout["cues"]:
        return None
    step.write_text("render")
    render.render_original(raw, output, **layout, **credit_style(cfg, row))
    compiled = probe(output)
    verify(original, compiled)
    item = {k: row[k] for k in (
        "id", "handle", "url", "country", "post_region", "created",
        "fans", "likes", "comments", "views", "shares"
    )}
    item.update(title=layout["title"], cues=layout["cues"], original=digest,
                tracks=compiled, size=output.stat().st_size, sha256=checksum(output))
    return item, output


def compile_item(root, row, cfg, api_key, known, *, progress):
    """Bound each input independently, including native decoders and their children."""
    req = dict(root=str(root), row=row, cfg={k: cfg[k] for k in ("source", "caption", "style")},
               api_key=api_key, known=list(known))
    started = time.monotonic()
    limits = {"transfer": 80, "captions": 30, "model": 95, "speech": 90,
              "screen": 75, "translation": 120, "render": 360}
    stage = "transfer"
    with subprocess.Popen([sys.executable, "-m", "timed_media.build"],
                          stdin=subprocess.PIPE, start_new_session=True,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        try:
            child.stdin.write(json.dumps(req).encode())
            child.stdin.close()
            while child.poll() is None:
                marker = root / "stage"
                value = marker.read_text() if marker.exists() else ""
                if value in limits and value != stage:
                    started = time.monotonic()
                    stage = value
                progress(stage)
                if time.monotonic() - started > limits[stage]:
                    raise RuntimeError("timeout_" + stage)
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
        result = root / "result.json"
        if child.returncode or not result.exists():
            raise RuntimeError("build_worker")
        data = json.loads(result.read_text())
        if data.get("error"):
            raise RuntimeError(data["error"])
        if data.get("item"):
            return data["item"], root / "output.mp4"
        return None


def _worker():
    request = json.load(sys.stdin)
    root = request["root"] = Path(request["root"])
    try:
        item = _compile(**request)
        result = {"item": item[0] if item else None}
    except Exception as exc:
        diagnostic = str(exc)
        allowed = {"caption_auth", "caption_service", "caption_model", "caption_invalid",
                   "caption_input", "transfer_failed"}
        result = {"error": diagnostic if diagnostic in allowed else type(exc).__name__}
    (root / "result.json").write_text(json.dumps(result))


if __name__ == "__main__":
    _worker()

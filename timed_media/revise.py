"""Replace the credit area of an existing framed video."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import render


def replace_credits(source: Path, output: Path, field: Path, *, portrait: bool,
                    credit: str, notice: str, disclosure: str, **unused) -> None:
    """Keep the existing cut and copy the original audio packets unchanged."""
    video = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0",
        "-show_streams", "-of", "json", str(source),
    ], timeout=30))["streams"][0]
    if (video["width"], video["height"]) != (render.W, render.H):
        raise ValueError("Unexpected frame dimensions")
    duration = render._duration(source, "v:0")
    frames = int(video["nb_frames"])
    strip = render.credit_strip(credit, notice, disclosure, portrait=portrait)
    top = render.H - strip.height

    # Share the animated background across an edition. A short first clip
    # must not truncate the cycle for subsequent longer clips.
    cycle = min(20.0, duration)
    if not field.exists() or render._duration(field, "v:0") + 1e-6 < cycle:
        render._backdrop(field, cycle)

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        static, result = Path(tmp) / "credits.png", Path(tmp) / "output.mp4"
        strip.save(static)
        graph = (
            f"[1:v]scale={render.W}:{render.H}:flags=bicubic,setsar=1,"
            f"crop={render.W}:{strip.height}:0:{top}[background];"
            "[background][2:v]overlay=0:0:format=yuv420[credits];"
            f"[0:v:0][credits]overlay=0:{top}:format=yuv420,trim=end_frame={frames}[out]"
        )
        subprocess.run([
            *render.FFMPEG, "-filter_complex_threads", "1", "-threads", "2",
            "-protocol_whitelist", "file", "-i", str(source),
            "-stream_loop", "-1", "-t", f"{duration:.6f}", "-i", str(field), "-i", str(static),
            "-filter_complex", graph, "-map", "[out]", "-map", "0:a:0", "-map_metadata", "-1",
            "-fps_mode:v", "passthrough", "-enc_time_base:v", video["time_base"],
            "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "14",
            "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(result),
        ], check=True, timeout=480)
        result.replace(output)

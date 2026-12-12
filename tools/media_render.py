"""Render the vertical layout with Pillow, NumPy and FFmpeg."""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1080, 1920, 30
TOP, WINDOW_H, STRIP = 698, 608, 1354
PORTRAIT_TOP, PORTRAIT_H, PORTRAIT_STRIP = 166, 1360, 1532
WHITE, LIGHT = (245, 249, 251), (222, 236, 242)
CYAN, YELLOW, MUTED = (153, 230, 222), (255, 213, 74), (177, 195, 206)
FFMPEG = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]


def mask_text(value: str) -> str:
    """Mask only the displayed text. Leave narration and input metadata untouched."""
    extra = os.getenv("MEDIA_MASK_TERMS", "")
    words = {*re.split(r"[,，、\s]+", extra)}
    text = " ".join(value.split())
    for word in sorted(filter(None, words), key=len, reverse=True):
        text = text.replace(word, "**")
    return text


@lru_cache(maxsize=160)
def _font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    weight = "Bold" if bold else "Regular"
    paths = [
        os.getenv(f"KC_CJK_{weight.upper()}_FONT"),
        f"/usr/share/fonts/opentype/noto/NotoSansCJK-{weight}.ttc",
        f"/usr/share/fonts/truetype/noto/NotoSansCJK-{weight}.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
    ]
    for path in paths:
        if path and Path(path).is_file():
            index = 2 if "NotoSansCJK" in path and path.endswith(".ttc") else 0
            if "Hiragino Sans GB" in path and bold:
                index = 1
            return ImageFont.truetype(path, size, index=index)
    raise FileNotFoundError(f"Install fonts-noto-cjk or set KC_CJK_{weight.upper()}_FONT")


def _fit(lines: list[str], size: int, width: int, *, bold: bool = True):
    for current in range(size, 19, -1):
        font = _font(current, bold)
        if all(font.getlength(s) <= width for s in lines):
            return font
    raise ValueError("Copy exceeds the available line width even at 20 px")


def _rich_line(draw, x, y, text, font, keywords, normal, accent, *, subtitle=False):
    # Keep Latin names together and center asterisks optically, as in the reference.
    hits = {word for word in keywords if word and word in text}
    pattern = "|".join(map(re.escape, sorted(hits, key=len, reverse=True)))
    parts = re.split(f"({pattern})", text) if pattern else [text]
    prefix = ""
    for part in parts:
        color = accent if part in hits else normal
        for run in re.findall(r"\*+|[^*]+", part):
            shift = round(font.size * 0.15) if run.startswith("*") else 0
            draw.text(
                (x + font.getlength(prefix), y + shift), run, font=font, anchor="ls",
                fill=color, stroke_width=int(subtitle), stroke_fill=(7, 17, 26, 185),
            )
            prefix += run


def _header(title: str, deck: list[str], highlights: list[str], credit: str) -> Image.Image:
    return _layout(
        title, deck, highlights, credit, portrait=False,
        footer=os.environ.get("MEDIA_FOOTER", "关注更多动态"),
        notice=os.environ.get("MEDIA_NOTICE", "免责声明  本片为解说，相关观点仅供参考。"),
        disclosure="中文配音由 AI 辅助制作。",
    )


def _layout(title: str, deck: list[str], highlights: list[str], credit: str, *,
            portrait: bool, footer: str, notice: str, disclosure: str) -> Image.Image:
    title = mask_text(title)
    deck = [mask_text(line) for line in deck]
    credit = mask_text(credit)
    if not title or not credit or (not portrait and (len(deck) != 3 or not all(deck))):
        raise ValueError("Expected a title, three deck lines and a source credit")
    keys = [mask_text(term) for term in highlights]
    image = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(image)
    ruler = 32 if portrait else 87
    d.line((52, ruler, 1029, ruler), fill=(129, 183, 189, 72), width=2)
    for i, height in enumerate((9, 19, 29, 19, 10)):
        x = 53 + 9 * i
        d.rounded_rectangle((x, ruler - height / 2, x + 3, ruler + height / 2),
                            radius=1.4, fill=(116, 221, 211))
    if portrait:
        # Give the original phone recording the space normally used for the deck.
        top, bottom, divider = PORTRAIT_TOP, PORTRAIT_TOP + PORTRAIT_H, 1681
        baselines, sizes = (1739, 1788, 1830, 1868), (43, 30, 28, 28)
        _rich_line(d, 45, 134, title, _fit([title], 84, 993), keys, WHITE, CYAN)
    else:
        top, bottom, divider = TOP, TOP + WINDOW_H, 1575
        baselines, sizes = (1648, 1720, 1775, 1820), (49, 34, 32, 32)
        _rich_line(d, 45, 236, title, _fit([title], 110, 993), [], WHITE, WHITE)
        d.line((55, 288, 127, 288), fill=(121, 225, 211), width=5)
        deck_font = _fit(deck, 76, 980)
        for y, line in zip((397, 491, 585), deck):
            _rich_line(d, 55, y, line, deck_font, keys, LIGHT, CYAN)

    # The rules sit outside the footage. No type is drawn over a product demo.
    d.rectangle((0, top - 3, W - 1, top - 1), fill=(99, 155, 163, 200))
    d.rectangle((0, bottom, W - 1, bottom + 2), fill=(89, 144, 150, 190))
    d.line((56, divider, 1024, divider), fill=(145, 187, 195, 125), width=2)
    d.line((56, divider, 138, divider), fill=(139, 223, 210), width=4)
    d.text((W / 2, baselines[0]), footer, font=_fit([footer], sizes[0], 970), anchor="ms", fill=WHITE)
    for text, baseline, size, color in zip(
        (credit, notice, disclosure), baselines[1:], sizes[1:], ((215, 226, 234), MUTED, MUTED)
    ):
        if text:
            d.text((55, baseline), text, font=_fit([text], size, 971, bold=False), anchor="ls", fill=color)
    return image


def _caption(text: str, keyword: str) -> Image.Image:
    image = Image.new("RGBA", (W, 147))
    text = mask_text(text)
    if text:
        font = _fit([text], 72, 974)
        _rich_line(ImageDraw.Draw(image), (W - font.getlength(text)) / 2, 102,
                   text, font, [mask_text(keyword)], WHITE, YELLOW, subtitle=True)
    return image


def _caption_pages(length: int, text: str, keyword: str):
    """Split long spoken lines at word boundaries, keeping the highlighted term together."""
    text, keyword = mask_text(text), mask_text(keyword)
    font = _font(53)
    if font.getlength(text) <= 974:
        return [(length, text, keyword)]
    key_pattern = f"{re.escape(keyword)}|" if keyword else ""
    tokens = re.findall(key_pattern + r"[A-Za-z0-9]+(?:[-.][A-Za-z0-9]+)*|\*\*|.", text)
    widths = [font.getlength(token) for token in tokens]
    pages = []
    while sum(widths) > 974:
        target = sum(widths) / math.ceil(sum(widths) / 974)
        candidates = []
        width = 0
        for index, token in enumerate(tokens[:-1], 1):
            width += widths[index - 1]
            if width > 974:
                break
            score = abs(width - target) - 100 * (token in "。，、！？；： ")
            score += 150 * (tokens[index] in "。，、！？；：")
            candidates.append((score, index))
        cut = min(candidates)[1] if candidates else 1
        pages.append("".join(tokens[:cut]))
        tokens, widths = tokens[cut:], widths[cut:]
    if tokens:
        pages.append("".join(tokens))
    if len(pages) > length:
        return [(length, text, keyword)]
    weights = np.array([font.getlength(page) for page in pages])
    ends = np.rint(np.cumsum(weights) * length / weights.sum()).astype(int)
    starts = [0, *ends[:-1]]
    return [(end - start, page, keyword) for start, end, page in zip(starts, ends, pages)
            if end > start]


def _timeline(cues: list[dict], frames: int, *, rate: int = FPS,
              bridge: bool = True) -> list[tuple[int, str, str]]:
    """Produce caption cards in timebase ticks. Only narration may fill short pauses."""
    entries = []
    for cue in cues:
        start = max(0, round(float(cue["start"]) * rate))
        end = min(frames, round(float(cue["end"]) * rate))
        if start < end:
            entries.append((start, end, cue["text"], cue.get("keyword") or ""))
    entries.sort(key=lambda entry: entry[0])
    cards = []
    cursor = 0
    for i, (start, end, text, keyword) in enumerate(entries):
        next_start = entries[i + 1][0] if i + 1 < len(entries) else frames
        if next_start < end or (bridge and next_start - end <= round(0.35 * rate)):
            end = next_start
        if start > cursor:
            cards.append((start - cursor, "", ""))
        if end > start:
            cards.extend(_caption_pages(end - start, text, keyword))
        cursor = end
    if cursor < frames:
        cards.append((frames - cursor, "", ""))
    return cards


def _captions(work: Path, cues: list[dict], frames: int, *, rate: int = FPS,
              bridge: bool = True) -> Path:
    # A single variable-duration image stream avoids one FFmpeg input per sentence.
    script = ["ffconcat version 1.0"]
    timeline = _timeline(cues, frames, rate=rate, bridge=bridge)
    for index, (length, text, keyword) in enumerate(timeline):
        name = f"cue{index:04d}.png"
        _caption(text, keyword).save(work / name)
        script.extend([f"file '{name}'", f"option framerate {rate}", f"duration {length / rate:.9f}"])
    script.extend([f"file '{name}'", f"option framerate {rate}"])
    path = work / "subtitles.ffconcat"
    path.write_text("\n".join(script) + "\n", encoding="utf-8")
    return path


def _edge(distance, lo, hi):
    v = np.clip((distance - lo) / (hi - lo), 0, 1)
    return 1 - v * v * (3 - 2 * v)


def _line(value):
    return np.abs(value - np.rint(value))


def _field_frames(count: int, cycle: int):
    """CPU version of the original two-family moving contour field, at half scale."""
    x = (np.arange(W // 2, dtype=np.float32)[None, :] + 0.5) / (W // 2)
    y = (np.arange(H // 2, dtype=np.float32)[:, None] + 0.5) / (H // 2)
    dx, dy = _line(x * W / 72) * 72, _line((y * H + 12) / 72) * 72
    grid = _edge(np.minimum(dx, dy), 0.15, 1.05) * (0.28 + 0.72 * abs(2 * x - 1) ** 1.25)
    dots = _edge(np.hypot(dx, dy), 0.45, 1.42)
    grain = (np.random.default_rng(27).random(grid.shape, dtype=np.float32) - 0.5) * 2.4
    static = [base + grid * g + dots * p + grain
              for base, g, p in zip((7.5, 15.5, 26), (3, 6, 8), (11, 19, 20))]
    ax, bx = (x - 1.07) * 1.04, (x + 0.22) * 1.13
    for frame in range(count):
        phase = math.tau * frame / cycle
        s, c = math.sin(phase), math.cos(phase)
        glow = np.exp(-3 * (((x - 0.92 - 0.11 * c) * 1.4) ** 2 + ((y - 0.31 - 0.07 * s) * 2) ** 2))
        lilac = np.exp(-4 * (((x - 0.19 - 0.12 * s) * 1.15) ** 2 + ((y - 0.85 - 0.07 * c) * 2.2) ** 2))

        ay = (y - 0.19) * 1.83 + 0.142 * np.sin(ax * 3.52 + 0.58 * s) + 0.053 * np.cos(ax * 7.1 + 0.63 * c)
        v = np.hypot((ax + 0.047 * np.sin(5.8 * ay + 0.69 * c)) * 0.89, ay * 1.05)
        band = np.exp(-((v - 0.35) / 0.245) ** 2)
        highlight = 0.52 + 0.48 * np.cos(9.7 * v - 4.5 * x + 3.2 * y + 1.59 * s)
        teal = band * _edge(_line(v * 45.8), 0.027, 0.097) * (0.36 + 0.64 * highlight)
        haze = band * np.maximum(0, highlight - 0.25)

        by = (y - 0.83) * 2.22 + 0.12 * np.sin(3.9 * bx + 0.69 * c) + 0.037 * np.sin(8 * bx + 0.73 * s)
        v2 = np.hypot(bx, by * 0.95)
        highlight2 = 0.5 + 0.5 * np.cos(3 * x + 8 * y + 1.2 * math.sin(phase + 0.7))
        violet = np.exp(-((v2 - 0.54) / 0.27) ** 2) * _edge(_line(v2 * 39.7), 0.025, 0.087)
        violet *= 0.38 + 0.62 * highlight2

        rgb = np.empty((*grid.shape, 3), dtype=np.uint8)
        for channel, (a, b, d, e, f) in enumerate(((5, 11, 22, 2, 39), (20, 7, 58, 5, 42), (25, 21, 61, 6, 72))):
            rgb[:, :, channel] = static[channel] + a * glow + b * lilac + d * teal + e * haze + f * violet
        yield rgb


def _backdrop(path: Path, duration: float, *, full_length: bool = False) -> None:
    rate = 15
    cycle = rate * 20
    count = max(1, math.ceil(duration * rate))
    if not full_length:
        count = min(cycle, count)
    cmd = [
        *FFMPEG, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W // 2}x{H // 2}",
        "-r", str(rate), "-i", "pipe:0", "-an", "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "12", "-pix_fmt", "yuv420p", "-threads", "2", str(path),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as process:
        with process.stdin as stream:
            for rgb in _field_frames(count, cycle):
                stream.write(rgb.tobytes())
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, cmd)


def _duration(path: Path, selector: str) -> float:
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", selector,
        "-show_entries", "stream=duration:format=duration", "-of", "json", str(path),
    ]))
    streams = info.get("streams") or []
    if not streams:
        raise ValueError(f"Missing {selector} stream in {path.name}")
    for record in (streams[0], info.get("format", {})):
        try:
            duration = float(record.get("duration", ""))
        except (TypeError, ValueError):
            continue
        if math.isfinite(duration) and duration > 0:
            return duration
    raise ValueError(f"Unknown {selector} duration for {path.name}")


def render(source: Path, audio: Path, output: Path, *, title: str, deck: list[str],
           highlights: list[str], credit: str, cues: list[dict]) -> None:
    """Fit the entire source frame, mix in no original audio, and end with the narration."""
    duration = _duration(audio, "a:0")
    ratio = duration / _duration(source, "v:0")
    # Stretch a slightly short clip. Loop a much shorter one at its native speed.
    speed_factor = ratio if 1 < ratio <= 1.2 else 1
    frames = max(1, math.ceil(duration * FPS))
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".preview-", dir=output.parent) as tmp:
        work = Path(tmp)
        static, field, result = work / "static.png", work / "field.mp4", work / "result.mp4"
        _header(title, deck, highlights, credit).save(static)
        subtitles = _captions(work, cues, frames)
        _backdrop(field, duration)
        graph = (
            f"[0:v]fps={FPS},scale={W}:{H}:flags=bicubic,setsar=1[bg];"
            "[bg][3:v]overlay=0:0[brand];"
            f"[1:v]setpts={speed_factor:.9f}*(PTS-STARTPTS),fps={FPS},"
            "scale=trunc(iw*sar/2)*2:ih,setsar=1,split=2[fill][source];"
            "[fill]scale=270:152:force_original_aspect_ratio=increase,crop=270:152,"
            f"gblur=sigma=10,eq=brightness=-0.18:saturation=0.65,scale={W}:{WINDOW_H},setsar=1[blur];"
            f"[source]scale={W}:{WINDOW_H}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            "setsar=1[fit];"
            "[blur][fit]overlay=(W-w)/2:(H-h)/2[window];"
            f"[brand][window]overlay=0:{TOP}[main];"
            f"[main][4:v]overlay=0:{STRIP}:format=yuv420[out]"
        )
        subprocess.run([
            *FFMPEG, "-filter_complex_threads", "1",
            "-stream_loop", "-1", "-i", str(field),
            "-stream_loop", "-1", "-threads", "2", "-i", str(source),
            "-i", str(audio), "-i", str(static), "-f", "concat", "-safe", "0", "-i", str(subtitles),
            "-filter_complex", graph, "-map", "[out]", "-map", "2:a:0",
            "-t", f"{duration:.9f}", "-map_metadata", "-1",
            "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-ar", "48000",
            "-b:a", "192k", "-movflags", "+faststart", str(result),
        ], check=True)
        result.replace(output)


def _is_portrait(video: dict) -> bool:
    """Use the displayed dimensions, including phone rotation and non-square pixels."""
    sar = video.get("sample_aspect_ratio", "")
    num, _, den = sar.partition(":")
    ratio = int(num) / int(den) if num.isdigit() and den.isdigit() and int(den) else 1
    width, height = int(video["width"]) * (ratio or 1), int(video["height"])
    rotation = next((side["rotation"] for side in video.get("side_data_list", []) if "rotation" in side),
                    video.get("tags", {}).get("rotate", 0))
    if round(float(rotation) / 90) % 2:
        width, height = height, width
    return height >= width


def render_original(source: Path, output: Path, *, title: str, deck: list[str],
                    highlights: list[str], credit: str, cues: list[dict],
                    notice: str, disclosure: str, footer: str) -> None:
    """Add a frame and translated subtitles on the original video and audio timeline."""
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(source),
    ]))
    streams = probe.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    if not video or not audio:
        raise ValueError("Original-sound rendering requires both source video and source audio")
    portrait = _is_portrait(video)
    top, height, strip = ((PORTRAIT_TOP, PORTRAIT_H, PORTRAIT_STRIP) if portrait
                          else (TOP, WINDOW_H, STRIP))
    bottom = top + height
    duration = _duration(source, "v:0")
    audio_args = ["-c:a", "copy"]
    if audio["codec_name"] != "aac":
        bitrate = max(192, min(512, int(audio.get("channels", 2)) * 128))
        audio_args = ["-c:a", "aac", "-b:a", f"{bitrate}k"]

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".subtitled-", dir=output.parent) as tmp:
        work = Path(tmp)
        static, field, result = work / "static.png", work / "field.mp4", work / "result.mp4"
        _layout(title, deck, highlights, credit, portrait=portrait, notice=notice,
                disclosure=disclosure, footer=footer).save(static)
        # Use millisecond timestamps independently of the frame rate. Do not extend
        # captions into silence, including short pauses between adjacent utterances.
        subtitles = _captions(work, cues, max(1, math.ceil(duration * 1000)), rate=1000, bridge=False)
        _backdrop(field, duration, full_length=True)

        # A final ffconcat image can signal a frame at EOF. End on the
        # source video boundary without shortening the copied audio stream.
        end = (f"end_frame={int(video['nb_frames'])}" if str(video.get("nb_frames", "")).isdigit()
               else f"duration={duration:.9f}")
        graph = (
            f"[0:{video['index']}]scale=trunc(iw*sar/2)*2:ih,setsar=1,split=2[fill][source];"
            f"[fill]scale=270:{height // 4}:force_original_aspect_ratio=increase,"
            f"crop=270:{height // 4},gblur=sigma=10,eq=brightness=-0.18:saturation=0.65,"
            f"scale={W}:{height},setsar=1[blur];"
            f"[source]scale={W}:{height}:force_original_aspect_ratio=decrease:"
            "force_divisible_by=2:flags=lanczos,setsar=1[fit];"
            f"[blur][fit]overlay=(W-w)/2:(H-h)/2,pad={W}:{H}:0:{top}[canvas];"
            f"[1:v]scale={W}:{H}:flags=bicubic,setsar=1,split=2[upper][lower];"
            f"[upper]crop={W}:{top}:0:0[head];"
            f"[lower]crop={W}:{H - bottom}:0:{bottom}[foot];"
            "[canvas][head]overlay=0:0[withhead];"
            f"[withhead][foot]overlay=0:{bottom}[framed];"
            "[framed][2:v]overlay=0:0[branded];"
            f"[branded][3:v]overlay=0:{strip}:format=yuv420,trim={end}[out]"
        )
        subprocess.run([
            *FFMPEG, "-filter_complex_threads", "1", "-threads", "2", "-i", str(source),
            "-i", str(field), "-i", str(static), "-f", "concat", "-safe", "0", "-i", str(subtitles),
            "-filter_complex", graph, "-map", "[out]", "-map", f"0:{audio['index']}",
            "-map_metadata", "-1", "-fps_mode:v", "passthrough", "-enc_time_base:v", video["time_base"],
            "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p", *audio_args, "-movflags", "+faststart", str(result),
        ], check=True)
        result.replace(output)

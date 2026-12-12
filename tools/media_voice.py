#!/usr/bin/env python3
"""Mandarin narration and sample-aligned captions for vertical video.

The Actions runner needs ffmpeg, numpy, websocket-client and edge-tts.
Each provider gets a fresh take of the entire script to avoid changing
speakers partway through a story. No pitch shifting or time stretching.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np


RATE = 48_000
HOP = RATE // 100  # 10 ms
PROVIDERS = ("jianying", "edge")
INITIALS = re.compile(r"(?<![A-Za-z])(AI|GPT|GPU|CPU|NPU|LLM|VR|AR|USB)(?![A-Za-z])")


def _spoken(text: str) -> str:
    # Give the synthesizer pronunciation hints without changing the captions.
    return INITIALS.sub(lambda m: " ".join(m[0]), text).strip()


def _request(provider: str, text: str, work: Path) -> np.ndarray:
    """Render and decode one short take. Keep all provider diagnostics private."""
    if provider == "jianying":
        path = work / "take.ogg"
        command = [
            sys.executable, str(Path(__file__).with_name("machine_voice_tts.py")),
            "jianying", "--speaker", "BV001_fast_streaming", "--timeout", "10",
            f"--text={text}", "--output", str(path),
        ]
    else:
        path = work / "take.mp3"
        command = [
            "edge-tts", "--voice", "zh-CN-XiaoxiaoNeural",
            f"--text={text}", "--write-media", str(path),
        ]
    path.unlink(missing_ok=True)
    subprocess.run(command, check=True, timeout=20, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    decoded = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-t", "25",
         "-af", "highpass=f=67", "-ar", str(RATE), "-ac", "1", "-f", "f32le", "-"],
        check=True, timeout=8, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    return np.frombuffer(decoded.stdout, dtype="<f4")


def _levels(audio: np.ndarray) -> np.ndarray:
    frames = audio[:len(audio) // HOP * HOP].reshape(-1, HOP)
    return np.sqrt(np.mean(frames ** 2, axis=1))


def _prepare(audio: np.ndarray) -> np.ndarray:
    """Trim only the outer silence and set a common gain across a natural take."""
    if not RATE * 0.30 <= len(audio) < 25 * RATE or not np.isfinite(audio).all():
        raise ValueError("Invalid voice recording")
    levels = _levels(audio)
    active = np.flatnonzero(levels > max(0.00065, levels.max() * 0.012))
    if len(active) < 16 or levels.max() < 0.005:
        raise ValueError("Silent or truncated voice recording")
    clip = audio[max(0, active[0] - 2) * HOP:(active[-1] + 6) * HOP].copy()
    voiced = levels[levels > max(0.0014, np.percentile(levels, 85) * 0.115)]
    rms = np.sqrt(np.mean(voiced ** 2))
    clip *= min(10 ** (-19.6 / 20) / rms, 0.79 / np.max(np.abs(clip)))
    # Short fades protect the joins without cutting off unvoiced syllables.
    fade = np.linspace(0, 1, RATE // 250)
    clip[:len(fade)] *= fade
    clip[-len(fade):] *= fade[::-1]
    return clip


def _pause(audio: np.ndarray, first: str, second: str) -> tuple[int, int] | None:
    """Locate a real breath between two clauses, never cut through speech."""
    energy = _levels(audio)
    quiet = energy < max(0.001, energy.max() * 0.011)
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False])).reshape(-1, 2)
    weights = [max(1, sum(c.isalnum() for c in s)) for s in (first, second)]
    expected = len(energy) * weights[0] / sum(weights)
    # A short internal stop in a consonant is not a subtitle boundary.
    options = [
        (a, b) for a, b in edges
        if b - a >= 8 and a >= 35 and len(energy) - b >= 35
        and abs((a + b) / 2 - expected) <= min(90, len(energy) * 0.18)
    ]
    if not options:
        return None
    a, b = min(options, key=lambda p: abs(sum(p) / 2 - expected) - min(35, p[1] - p[0]))
    return int((a + 2) * HOP), int((b - 2) * HOP)


def _rest(phrase: str) -> np.ndarray:
    gap = 30 if phrase[-1] in "！？?!" else 12 if phrase[-1] in "，、," else 21
    return np.zeros(gap * HOP, dtype=np.float32)


def _take_script(
    lines: list[dict], provider: str, work: Path, deadline: float,
) -> tuple[np.ndarray, list[dict]]:
    """Read neighboring captions together and keep the actual recorded pause."""
    # One retry per script for a transient disconnect. With no clear breath,
    # record the two sentences individually and use their measured lengths.
    retries = 1

    def take(text: str) -> np.ndarray:
        nonlocal retries
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("Voice recording deadline reached")
            try:
                return _prepare(_request(provider, text, work))
            except (subprocess.SubprocessError, ValueError, OSError):
                if not retries:
                    raise
                retries -= 1
                time.sleep(0.6)

    chunks = [np.zeros(5 * HOP, dtype=np.float32)]
    position = len(chunks[0])
    cues = []
    for index in range(0, len(lines), 2):
        group = lines[index:index + 2]
        phrases = [_spoken(line["text"]) for line in group]
        for i, phrase in enumerate(phrases):
            if phrase[-1] not in "，。；！？：、…,.!?;:”』」":
                phrases[i] += "，" if i + 1 < len(group) else "。"
        clip = take("".join(phrases))
        spans = [(0, len(clip))]
        if len(group) == 2:
            boundary = _pause(clip, *phrases)
            if boundary:
                left, right = boundary
            else:
                first, second = map(take, phrases)
                rest = _rest(phrases[0])
                left, right = len(first), len(first) + len(rest)
                clip = np.concatenate((first, rest, second))
            spans = [(0, left), (right, len(clip))]
        for line, (start, end) in zip(group, spans, strict=True):
            cues.append({**line, "start": (position + start) / RATE, "end": (position + end) / RATE})
        rest = _rest(phrases[-1])
        chunks.extend((clip, rest))
        position += len(clip) + len(rest)
    return np.concatenate(chunks), cues


def synthesize(lines: list[dict], output: Path) -> list[dict]:
    """Write one mono PCM16 WAV atomically and return the matching caption cues."""
    if not lines or len(lines) > 60 or output.suffix.lower() != ".wav":
        raise ValueError("Expected 1–60 caption lines and a .wav output")
    script = []
    for line in lines:
        text = line.get("text") if isinstance(line, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 48:
            raise ValueError("Each caption needs a short, non-empty text")
        script.append({"text": text, "keyword": str(line.get("keyword") or "")})

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kc_voice_", dir=output.parent) as folder:
        work = Path(folder)
        for provider in PROVIDERS:
            try:
                audio, cues = _take_script(script, provider, work, time.monotonic() + 120)
            except (subprocess.SubprocessError, OSError, ValueError) as error:
                print(f"[voice] {provider} failed ({type(error).__name__})", flush=True)
                continue
            path = work / "voice.wav"
            with wave.open(str(path), "wb") as stream:
                stream.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                stream.writeframes(np.rint(audio * 32767).astype("<i2").tobytes())
            path.replace(output)
            print(f"[voice] {provider} recorded {len(cues)} lines, {len(audio) / RATE:.2f}s")
            return cues
    raise RuntimeError("Mandarin narration unavailable from both providers")

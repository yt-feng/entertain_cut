"""Original instrumental underscore for a spoken clip."""

from pathlib import Path
import wave

import numpy as np


RATE = 48_000
# Bass and inner voices in D major, with a separate two-bar cadence.
CHANGES = (
    (38, (54, 57, 61, 64)), (45, (52, 57, 59, 61)),
    (47, (54, 57, 61, 62)), (43, (54, 57, 59, 62)),
    (42, (52, 57, 62, 66)), (40, (55, 59, 62, 66)),
    (43, (55, 57, 59, 62)), (45, (52, 57, 59, 64)),
)
CADENCE = ((45, (52, 55, 59, 61)), (38, (54, 57, 62, 64)))
# Eighth-note offsets and chord tones for the answering figures.
FIGURES = (
    ((0, 1), (3, 3), (6, 2)), ((1, 1), (4, 0)),
    ((0, 2), (3, 1), (5, 0)), ((2, 0), (6, 1)),
    ((0, 2), (2, 1), (5, 0)), ((1, 0), (4, 1), (7, 2)),
)


def _smooth(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def _score(size: int) -> np.ndarray:
    bars = max(2, round(size / RATE * 106 / 240))
    beat = size / RATE / (bars * 4)
    track = np.zeros((size, 2), dtype=np.float32)
    rng = np.random.default_rng(size)

    def note(at, length, pitch, gain, pan, layer):
        start = round(at * beat * RATE)
        part = track[start:start + round(length * beat * RATE)]
        t = np.arange(len(part), dtype=np.float32) / RATE
        angle = 2 * np.pi * 440 * 2 ** ((pitch - 69) / 12) * t
        if layer == "pad":
            # Slow beating and overlapping releases carry the harmony.
            drift = 0.24 * np.sin(2.2 * t + rng.uniform(0, 6))
            sound = np.sin(angle + drift) + 0.36 * np.sin(0.998 * angle + 0.4)
            sound *= _smooth(t / (0.55 * beat)) * _smooth((length - t / beat) / 0.85)
        elif layer == "bass":
            sound = np.sin(angle) + 0.38 * np.sin(2 * angle) + 0.14 * np.sin(3 * angle)
            sound *= _smooth(t / 0.018) * np.exp(-3.9 * t / (length * beat))
        else:
            # Soft electric keys with a brief glassy attack.
            sound = np.sin(angle + 0.29 * np.exp(-9 * t) * np.sin(angle * 2.01))
            sound *= _smooth(t / 0.011) * np.exp(-4.3 * t / (length * beat))
        sound *= gain * _smooth((length * beat - t) / 0.06)
        part[:, 0] += sound * np.sqrt(1 - pan)
        part[:, 1] += sound * np.sqrt(1 + pan)

    for i in range(bars):
        root, chord = CHANGES[i % len(CHANGES)] if i < bars - 2 else CADENCE[i - bars]
        at = i * 4
        for pitch, pan in zip(chord, (-0.48, 0.32, 0.48, -0.32)):
            note(at, 4.8, pitch, 0.115, pan, "pad")
        closing = i == bars - 1
        note(at, 3.8 if closing else 2.2, root, 0.31, 0, "bass")
        if not closing and i % 4 != 3:
            note(at + (2.5 if i % 2 else 2), 1.35, root, 0.19, 0, "bass")
        figure = ((0, 2),) if closing else FIGURES[i % len(FIGURES)]
        for step, index in figure:
            note(at + step / 2, 3.5 if closing else 1.65, chord[index] + 12,
                 rng.uniform(0.18, 0.26), rng.uniform(-0.34, 0.34), "keys")

    delay = round(0.75 * beat * RATE)
    if 0 < delay < size:
        track[delay:] += 0.125 * track[:-delay, ::-1]
    return track


def mix(voice: Path, output: Path, cues: list[dict]) -> None:
    """Keep narration centered and write exactly the input frame count."""
    with wave.open(str(voice), "rb") as reader:
        if (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) != (RATE, 1, 2):
            raise ValueError("Expected 48 kHz mono PCM16 voice")
        dry = np.frombuffer(reader.readframes(reader.getnframes()), "<i2").astype("f") / 32768

    hop = RATE // 100
    blocks = np.pad(dry, (0, -len(dry) % hop)).reshape(-1, hop)
    rms = np.sqrt(np.mean(blocks ** 2, axis=1))
    active = rms > 0.009
    if not active.any():
        raise ValueError("Missing audible narration")
    # Protect consonants in advance. Let music rise gently between sentences.
    depth = active.astype(float)
    for cue in cues:
        start = max(0, round(cue["start"] * 100) - 5)
        end = max(0, round(cue["end"] * 100) + 3)
        depth[start:end] = np.maximum(depth[start:end], 0.82)
    window = np.hanning(27)
    depth = np.convolve(np.pad(depth, 13, mode="edge"), window / window.sum(), mode="valid")
    reference = min(0.115, np.sqrt(np.mean(rms[active] ** 2)))
    target = reference * 10 ** ((-13.5 - 5.5 * depth) / 20)
    bed = _score(len(dry))
    gain = np.interp(np.arange(len(dry)), np.arange(len(target)) * hop, target).astype("f")
    gain /= max(1e-6, np.sqrt(np.mean(bed ** 2)))
    t = np.arange(len(dry), dtype=np.float32) / RATE
    gain *= _smooth(t / 0.11) * _smooth(t[::-1] / 0.84)
    bed *= gain[:, None]
    # Leave the original voice untouched, even on unusually strong peaks.
    room = np.maximum(0, 0.945 - np.abs(dry))
    mixed = dry[:, None] + np.clip(bed, -room[:, None], room[:, None])
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as writer:
        writer.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        writer.writeframes(np.rint(mixed * 32768).astype("<i2").tobytes())

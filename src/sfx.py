"""ショート動画の効果音。標準ライブラリだけで合成する（素材の利用規約を気にしなくてよい）。

声のじゃまをしないよう、声より小さく短くする（参考にした「かぷぷ」の目安は声の4〜8dB下）。
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path
from typing import Callable

RATE = 48000

#: 動きの型ごとの音。無いものは pop
BY_ACT = {"attack": "hit", "block": "hit", "stop": "thud", "launch": "chime", "fix": "chime",
          "leak": "alert", "ask": "alert", "up": "rise", "down": "fall", "fast": "whoosh"}


def _decay(t: float, length: float, power: float = 2.0) -> float:
    return max(0.0, 1 - t / length) ** power


def _sweep(f0: float, f1: float, length: float, power: float = 2.0) -> Callable[[float], float]:
    def wave_at(t: float) -> float:
        phase = 2 * math.pi * (f0 * t + (f1 - f0) * t * t / (2 * length))
        return math.sin(phase) * _decay(t, length, power)
    return wave_at


def _noise(length: float, seed: int, smooth: float, *, swell: bool = False) -> Callable[[float], float]:
    rng = random.Random(seed)
    last = [0.0]

    def wave_at(t: float) -> float:
        last[0] += (rng.uniform(-1, 1) - last[0]) * smooth
        env = math.sin(math.pi * min(1.0, t / length)) if swell else _decay(t, length, 3)
        return last[0] * env
    return wave_at


def _notes(freqs: list[float], step: float, length: float) -> Callable[[float], float]:
    def wave_at(t: float) -> float:
        return sum(math.sin(2 * math.pi * f * (t - i * step)) * _decay(t - i * step, length - i * step)
                   for i, f in enumerate(freqs) if t >= i * step) / len(freqs)
    return wave_at


def _mix(*parts: tuple[Callable[[float], float], float]) -> Callable[[float], float]:
    return lambda t: sum(f(t) * gain for f, gain in parts)


def _sounds() -> dict[str, tuple[float, Callable[[float], float]]]:
    return {
        "pop": (0.09, _sweep(520, 1150, 0.09)),
        "whoosh": (0.28, _mix((_noise(0.28, 1, 0.25, swell=True), 2.2))),
        "hit": (0.24, _mix((_sweep(210, 60, 0.24), 0.9), (_noise(0.12, 2, 0.6), 0.7))),
        "thud": (0.26, _mix((_sweep(150, 45, 0.26), 1.0), (_noise(0.05, 3, 0.5), 0.5))),
        "chime": (0.42, _notes([1046.5, 1318.5, 1568.0], 0.06, 0.42)),
        "alert": (0.24, _notes([880.0, 698.5], 0.1, 0.24)),
        "rise": (0.3, _sweep(330, 990, 0.3, 1.2)),
        "fall": (0.3, _sweep(880, 260, 0.3, 1.2)),
    }


def write_sounds(folder: Path, *, level: float = 0.13) -> dict[str, Path]:
    """効果音の WAV を作る。`level` は山の高さ（1 が最大）。どの音も同じ高さにそろえる。"""
    out = {}
    for name, (length, wave_at) in _sounds().items():
        data = [wave_at(i / RATE) for i in range(int(length * RATE))]
        peak = max(abs(x) for x in data) or 1.0
        path = folder / f"sfx-{name}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(b"".join(struct.pack("<h", int(x / peak * level * 32767)) for x in data))
        out[name] = path
    return out


def cues_for(beats) -> list[tuple[str, float]]:
    """場面の列から、鳴らす音と時刻を決める。純粋関数。

    場面の頭は「ヒュッ」、文が変わって絵が替わるところは、その絵の動きに合う音。
    """
    out: list[tuple[str, float]] = []
    for b in beats:
        out.append(("whoosh", b.start))
        for j, visual in enumerate(b.data.get("visuals") or []):
            if j < len(b.marks):
                # 攻撃と停止は、当たる・押される瞬間（動きは templates/short.css）に合わせる
                late = {"attack": 0.7, "stop": 0.6}.get(visual["act"], 0.12)
                out.append((BY_ACT.get(visual["act"], "pop"), b.start + (b.marks[j] if j else 0.0) + late))
    return out

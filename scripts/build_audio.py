"""ショート動画の効果音と BGM を合成して `assets/audio/` に置く（手元で1回だけ動かす）。

    python scripts/build_audio.py            # 全部作り直す
    python scripts/build_audio.py pop bgm-ai # 名前を選んで作る

素材サイトの音は再配布が制限され、公開リポジトリに置けないので、全部ここで作る。標準ライブラリと ffmpeg だけ。
- 効果音は「芯・空気・余韻」を重ねて残響を付ける（1つの波を鳴らすだけだと安っぽい）
- 大きさは全部 BASE_LUFS にそろえて書き出す（効果音は瞬間の最大、BGM は全体）
- BGM も効果音も、ハ長調／イ短調の白鍵だけで作る。どこで重なっても濁らない
"""

from __future__ import annotations

import math
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

RATE = 48000
OUT = Path(__file__).resolve().parents[1] / "assets" / "audio"
TAU = 2 * math.pi
BASE_LUFS = -18.0   # src/sfx.py と同じ値


def hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def blank(seconds: float) -> list[float]:
    return [0.0] * int(seconds * RATE)


def add(dst: list[float], src: list[float], at: float = 0.0, gain: float = 1.0) -> None:
    i0 = int(at * RATE)
    for i, x in enumerate(src[:max(0, len(dst) - i0)], i0):
        dst[i] += x * gain


# ---- 音の部品 ----------------------------------------------------------------

def sweep(length: float, f0: float, f1: float, *, curve: float = 18.0, decay: float = 8.0,
          drive: float = 1.0) -> list[float]:
    """高さが f0 から f1 へ落ち着く音（太鼓の芯・泡の音）。"""
    out, phase = [], 0.0
    for i in range(int(length * RATE)):
        t = i / RATE
        phase += TAU * (f1 + (f0 - f1) * math.exp(-t * curve)) / RATE
        env = math.exp(-t * decay) * min(1.0, t / 0.002) * min(1.0, (length - t) / 0.01)
        out.append(math.tanh(math.sin(phase) * drive) * env)
    return out


def air(length: float, freq, *, width: float = 0.5, env=None, seed: int = 1, high: bool = False) -> list[float]:
    """雑音を、動く帯域フィルターに通す（風切り音・拍手・シンバル）。freq(u)・env(u) の u は 0〜1。"""
    rng = random.Random(seed)
    low = band = 0.0
    n = int(length * RATE)
    out = []
    for i in range(n):
        u = i / n
        f = 2 * math.sin(math.pi * min(9000.0, freq(u)) / RATE)
        low += f * band
        top = rng.uniform(-1, 1) - low - width * band
        band += f * top
        out.append((top if high else band) * env(u))
    return out


def mallet(midi: float, length: float = 0.7, *, bright: float = 0.35, bend: float = 0.0) -> list[float]:
    """木琴。基音＋4倍音＋打つ音。"""
    f, out, phase = hz(midi), [], 0.0
    rng = random.Random(int(midi * 10))
    for i in range(int(length * RATE)):
        t = i / RATE
        phase += TAU * f * (1 + bend * min(1.0, t / 0.12)) / RATE
        out.append((math.sin(phase) * math.exp(-t * 6.5)
                    + bright * math.sin(phase * 3.98) * math.exp(-t * 22)
                    + 0.12 * math.sin(phase * 9.6) * math.exp(-t * 60)
                    + rng.uniform(-.2, .2) * math.exp(-t * 500)) * min(1.0, t / 0.001) * min(1.0, (length - t) / 0.02))
    return out


def bell(midi: float, length: float = 1.2, *, depth: float = 1.6) -> list[float]:
    """鈴（FM）。きらっとした余韻。"""
    w, out = TAU * hz(midi), []
    for i in range(int(length * RATE)):
        t = i / RATE
        mod = depth * math.exp(-t * 7) * math.sin(w * 3.5 * t)
        out.append((math.sin(w * t + mod) * math.exp(-t * 4.5) + 0.3 * math.sin(w * 2.003 * t) * math.exp(-t * 6))
                   * min(1.0, t / 0.002) * min(1.0, (length - t) / 0.05))
    return out


def keys(midi: float, length: float) -> list[float]:
    """エレピ（FM）。BGM の和音。"""
    w, out = TAU * hz(midi), []
    for i in range(int(length * RATE)):
        t = i / RATE
        body = math.sin(w * t + 0.9 * math.exp(-t * 4) * math.sin(w * t))
        tine = 0.12 * math.sin(w * t + 0.8 * math.sin(w * 14 * t)) * math.exp(-t * 18)
        out.append((body + tine) * math.exp(-t * 2.2) * min(1.0, t / 0.004) * min(1.0, (length - t) / 0.03))
    return out


def _table(partials: list[float]) -> list[float]:
    return [sum(a * math.sin(TAU * k * i / 2048) for k, a in enumerate(partials, 1)) for i in range(2048)]


SAW = _table([1 / k * math.exp(-k / 7) for k in range(1, 16)])
ROUND = _table([1, 0.35, 0.16, 0.06])


def osc(table: list[float], midi: float, length: float, *, attack: float = 0.004, release: float = 0.04,
        decay: float = 0.0, detune: float = 0.0) -> list[float]:
    step = hz(midi) * 2 ** (detune / 1200) * 2048 / RATE
    pos, out = (midi * 37) % 2048, []
    for i in range(int(length * RATE)):
        t = i / RATE
        pos = (pos + step) % 2048
        out.append(table[int(pos)] * math.exp(-t * decay) * min(1.0, t / attack) * min(1.0, (length - t) / release))
    return out


def room(dry: list[float], *, wet: float = 0.25, seconds: float = 0.5) -> tuple[list[float], list[float]]:
    """残響を付けて左右に広げる（くし形フィルター4本＋全域通過2本を左右で長さを変える）。"""
    n = len(dry) + int(seconds * RATE)
    sides = []
    for shift in (0, 31):
        total = [0.0] * n
        for size in (1687, 1931, 2269, 2533):
            size += shift
            back = 10 ** (-3 * size / RATE / max(seconds, 0.05))
            buf, damp, p = [0.0] * size, 0.0, 0
            for i in range(n):
                y = buf[p]
                damp += (y - damp) * 0.55
                buf[p] = (dry[i] if i < len(dry) else 0.0) + damp * back
                total[i] += y * 0.25
                p = p + 1 if p + 1 < size else 0
        for size in (347 + shift, 113 + shift):
            buf, p = [0.0] * size, 0
            for i in range(n):
                y = buf[p] - 0.6 * total[i]
                buf[p] = total[i] + 0.6 * y
                total[i] = y
                p = p + 1 if p + 1 < size else 0
        fade = int(0.08 * RATE)
        sides.append([((dry[i] if i < len(dry) else 0.0) + total[i] * wet) * min(1.0, (n - i) / fade)
                      for i in range(n)])
    return sides[0], sides[1]


def layer(length: float, *parts: tuple[list[float], float, float]) -> list[float]:
    out = blank(length)
    for src, at, gain in parts:
        add(out, src, at, gain)
    return out


# ---- 効果音 ------------------------------------------------------------------

def _hump(u: float) -> float:
    return math.sin(math.pi * u ** 0.7) ** 2


def _fall(power: float):
    return lambda u: (1 - u) ** power


def _whoosh(length: float, low: float, high: float, seed: int, peak: float = 0.5):
    """風切り。音の明るさが山なりに動き、左から右へ抜ける。"""
    def freq(u):
        return low + (high - low) * math.exp(-((u - peak) / 0.24) ** 2)
    mono = layer(length, (air(length, freq, width=0.7, env=_hump, seed=seed), 0, 1.0),
                 (air(length, lambda u: freq(u) * 0.3, width=0.9, env=_hump, seed=seed + 1), 0, 0.8))
    left, right = room(mono, wet=0.3, seconds=0.3)
    n = len(left)
    return ([x * math.cos(0.25 * math.pi + (i / n - 0.4) * 0.9) * 1.4 for i, x in enumerate(left)],
            [x * math.sin(0.25 * math.pi + (i / n - 0.4) * 0.9) * 1.4 for i, x in enumerate(right)])


def _pop(midi: float):
    return room(layer(0.28, (sweep(0.13, hz(midi) * 0.55, hz(midi), curve=45, decay=26), 0, 1.0),
                      (mallet(midi + 12, 0.25, bright=0.2), 0.012, 0.35),
                      (air(0.02, lambda u: 3500, width=0.9, env=_fall(2), seed=4), 0, 0.2)), wet=0.18, seconds=0.25)


def _run(notes: list[float], step: float, voice, gain: float = 0.7, tail: float = 0.8, wet: float = 0.35):
    return room(layer(len(notes) * step + tail, *((voice(n), i * step, gain) for i, n in enumerate(notes))),
                wet=wet, seconds=0.6)


def _hit():
    return room(layer(0.5, (sweep(0.4, 260, 52, curve=26, decay=9, drive=2.4), 0, 0.9),
                      (air(0.16, lambda u: 2600 - 1500 * u, width=0.8, env=_fall(3), seed=7), 0, 0.75),
                      (air(0.05, lambda u: 6000, width=0.9, env=_fall(2), seed=8), 0, 0.45),
                      (bell(57, 0.4, depth=4), 0, 0.14)), wet=0.35, seconds=0.45)


def _zap():
    """稲妻が飛んで当たる。"""
    length, phase, out, rng = 0.42, 0.0, [], random.Random(5)
    flick = 1.0
    for i in range(int(length * RATE)):
        t = i / RATE
        if i % 420 == 0:
            flick = rng.uniform(0.35, 1.0)
        phase += TAU * (240 + 1900 * math.exp(-t * 9)) / RATE
        out.append(math.sin(phase + 2.6 * math.sin(phase * 1.51)) * flick * math.exp(-t * 5.5) * min(1.0, t / 0.004))
    hit_l, hit_r = _hit()
    left, right = room(out, wet=0.25, seconds=0.3)
    return (layer(1.1, (left, 0, 0.32), (hit_l, 0.26, 1.0)), layer(1.1, (right, 0, 0.32), (hit_r, 0.26, 1.0)))


def _stamp():
    return room(layer(0.4, (sweep(0.3, 170, 62, curve=30, decay=13, drive=2), 0, 1.0),
                      (air(0.07, lambda u: 1500, width=0.8, env=_fall(3), seed=11), 0, 0.8),
                      (air(0.1, lambda u: 480, width=0.6, env=_fall(2), seed=12), 0.004, 0.6)), wet=0.28, seconds=0.35)


def _alarm():
    """不穏な「デデン」。電子音のピーピーにしない。"""
    def stab(n):
        return layer(0.55, (osc(SAW, n, 0.5, decay=7), 0, 0.5), (osc(SAW, n, 0.5, decay=7, detune=9), 0, 0.5),
                     (osc(ROUND, n - 12, 0.5, decay=6), 0, 0.8), (mallet(n + 12, 0.5), 0, 0.35))
    return room(layer(0.85, (stab(57), 0, 0.5), (stab(60), 0, 0.3), (stab(52), 0.15, 0.7), (stab(59), 0.15, 0.4)),
                wet=0.35, seconds=0.5)


def _dash():
    left, right = _whoosh(0.34, 700, 6500, 21, 0.35)
    ping = room(mallet(88, 0.3, bend=0.12), wet=0.3, seconds=0.3)
    return layer(0.8, (left, 0, 1.0), (ping[0], 0.1, 0.12)), layer(0.8, (right, 0, 1.0), (ping[1], 0.1, 0.12))


SOUNDS = {
    "whoosh-1": lambda: _whoosh(0.42, 350, 3600, 1),
    "whoosh-2": lambda: _whoosh(0.36, 500, 5000, 2, 0.6),
    "whoosh-3": lambda: _whoosh(0.48, 260, 2700, 3, 0.4),
    "pop-1": lambda: _pop(72), "pop-2": lambda: _pop(76), "pop-3": lambda: _pop(79),
    "zap": _zap,
    "stamp": _stamp,
    "alarm": _alarm,
    "chime-1": lambda: _run([84, 88, 91, 96], 0.065, lambda n: bell(n, 1.0), 0.4),
    "chime-2": lambda: _run([79, 84, 88, 93], 0.065, lambda n: bell(n, 1.0), 0.4),
    "fix": lambda: _run([79, 79, 84], 0.085, lambda n: layer(0.8, (bell(n, 0.8), 0, 0.5), (mallet(n, 0.6), 0, 0.6))),
    "ask": lambda: _run([76, 81], 0.12, lambda n: mallet(n, 0.6, bend=0.03 if n == 81 else 0.0), 0.8),
    "rise": lambda: _run([67, 69, 72, 74, 76, 79, 84], 0.045, lambda n: mallet(n, 0.5), 0.6),
    "fall": lambda: _run([81, 79, 76, 74, 72, 69, 64], 0.05, lambda n: mallet(n, 0.5), 0.6),
    "dash": _dash,
}


# ---- BGM ---------------------------------------------------------------------

F, G, AM, EM, C, DM = (53, 57, 60, 64), (55, 59, 62, 67), (57, 60, 64, 67), (52, 59, 62, 67), (48, 60, 64, 67), (50, 57, 60, 65)

#: 4小節ぶんの旋律（16分音符の位置, 音の高さ）。声のじゃまをしないよう、音は少なく
TUNES = {
    # 今日のトップ: 勢いのある短調寄り
    "top": dict(bpm=132, chords=[F, G, EM, AM], comp="stab", bass="drive", lead="mallet",
                tune=[(0, 76), (3, 76), (6, 79), (10, 76), (16, 74), (19, 74), (22, 76), (26, 79),
                      (32, 79), (35, 76), (38, 74), (42, 71), (48, 72), (54, 69), (58, 72), (60, 74)]),
    # くらし: 明るく弾む
    "life": dict(bpm=124, chords=[C, G, AM, F], comp="bounce", bass="bounce", lead="mallet",
                 tune=[(0, 79), (4, 76), (6, 79), (12, 84), (18, 83), (22, 79), (26, 74),
                       (32, 76), (36, 72), (38, 76), (44, 81), (50, 81), (54, 79), (58, 76), (60, 74)]),
    # セキュリティ: 忍び足
    "security": dict(bpm=120, chords=[AM, F, DM, EM], comp="stab", bass="sneak", lead="bell",
                     tune=[(0, 69), (3, 72), (6, 76), (12, 74), (16, 72), (22, 69),
                           (32, 74), (35, 77), (38, 76), (44, 74), (48, 71), (54, 74), (60, 76)]),
    # AI: きらきらした分散和音
    "ai": dict(bpm=128, chords=[F, G, AM, C], comp="arp", bass="drive", lead="bell",
               tune=[(0, 84), (8, 83), (12, 79), (16, 81), (24, 79), (32, 76), (40, 79), (44, 81), (48, 79), (56, 76)]),
    # 開発・そのほか: 軽いファンク
    "dev": dict(bpm=122, chords=[DM, G, C, AM], comp="funk", bass="funk", lead="mallet",
                tune=[(2, 77), (3, 76), (6, 74), (10, 72), (18, 74), (19, 76), (22, 79), (26, 74),
                      (34, 76), (35, 74), (38, 72), (42, 67), (50, 69), (54, 72), (58, 74), (59, 76)]),
}
COMP = {"stab": [0, 3, 6, 10, 14], "bounce": [2, 6, 10, 14], "funk": [0, 3, 7, 10, 13], "arp": []}
BASS = {"drive": [(s, 12 if s % 4 == 2 else 0) for s in range(0, 16, 2)],
        "bounce": [(0, 0), (4, 12), (6, 0), (8, 7), (12, 12), (14, 7)],
        "sneak": [(0, 0), (3, 0), (6, 12), (10, 7), (12, 0)],
        "funk": [(0, 0), (3, 0), (5, 12), (8, 0), (10, 7), (11, 12), (14, 10)]}


def bgm(bpm: int, chords: list, comp: str, bass: str, lead: str, tune: list) -> tuple[list[float], list[float]]:
    """16小節。つなぎ目なく繰り返せるように、末尾からはみ出した余韻は頭に回す。"""
    beat16 = 60 / bpm / 4
    n = round(16 * 16 * beat16 * RATE)
    left, right, pump = [0.0] * n, [0.0] * n, [0.0] * n
    cache: dict = {}

    def put(key, make, step: float, gain: float, pan: float = 0.0, *, wet: float = 0.0, ducked: bool = False) -> None:
        if key not in cache:
            mono = make()
            cache[key] = room(mono, wet=wet, seconds=0.7) if wet else (mono, mono)
        a, b = cache[key]
        i0 = round(step * beat16 * RATE)
        gl, gr = gain * (1 - max(0, pan)), gain * (1 + min(0, pan))
        for i in range(len(a)):
            k = (i0 + i) % n
            g = 1.0 - 0.55 * pump[k] if ducked else 1.0
            left[k] += a[i] * gl * g
            right[k] += b[i] * gr * g

    kicks = [bar * 16 + s for bar in range(16) if bar != 8
             for s in ((0, 8) if bass in ("sneak", "bounce") else (0, 4, 8, 12))]
    for k in kicks:                       # 太鼓の瞬間だけ和音と低音を引っ込める（音がぶつからず、弾む）
        i0 = round(k * beat16 * RATE)
        for i in range(int(0.16 * RATE)):
            if i0 + i < n:
                pump[i0 + i] = max(pump[i0 + i], (1 - i / (0.16 * RATE)) ** 1.5)

    for bar in range(16):
        base, chord = bar * 16, chords[bar % 4]
        lift = bar >= 8                   # 後半は音を足して盛り上げる
        if comp == "arp":
            for s in range(0, 16, 2 if not lift else 1):
                note = chord[(s * 3 // 2) % 4] + (24 if s % 3 == 0 else 12)
                put(("arp", note), lambda: osc(SAW, note, 0.22, decay=14), base + s, 0.085, 0.45 * math.sin(s), wet=0.5, ducked=True)
            for note in chord:
                put(("pad", note), lambda: layer(16 * beat16, (osc(SAW, note + 12, 16 * beat16, attack=0.1, release=0.15, detune=-7), 0, 0.5),
                                                 (osc(SAW, note + 12, 16 * beat16, attack=0.1, release=0.15, detune=8), 0, 0.5)),
                    base, 0.05, 0.3 if note % 2 else -0.3, wet=0.4, ducked=True)
        for j, s in enumerate(COMP[comp]):
            for note in chord[1:]:
                put(("comp", note), lambda: keys(note + 12 if note < 60 else note, 0.34), base + s, 0.11 if j else 0.14,
                    0.25 if note % 2 else -0.25, wet=0.3, ducked=True)
        for s, up in BASS[bass]:
            note = chord[0] - 12 + up
            put(("bass", note), lambda: [math.tanh(x * 1.3) for x in osc(ROUND, note, 0.24, decay=5)], base + s, 0.23, ducked=True)
        if bar >= 4 and bar != 8:         # 旋律は2巡目から
            for s, note in tune:
                if s // 16 == bar % 4:
                    make = (lambda: bell(note, 0.9)) if lead == "bell" else (lambda: mallet(note, 0.6))
                    put((lead, note), make, base + s % 16, 0.19 if lead == "mallet" else 0.125, 0.15, wet=0.4)
        # 打楽器
        for s in range(16):
            if s % 2 == 0 or lift:
                put(("hat", s % 4 == 2), lambda: air(0.12 if s % 4 == 2 else 0.04, lambda u: 8500, width=1.0, env=_fall(4), seed=31, high=True),
                    base + s, 0.14 if s % 4 == 2 else 0.075, -0.2)
        if bar != 8:
            for s in (4, 12):
                put("clap", lambda: layer(0.25, *((air(0.18, lambda u: 1700, width=0.6, env=_fall(5), seed=41 + k), k * 0.011, 0.6) for k in range(3))),
                    base + s, 0.16, wet=0.35)
        if bar in (7, 15):                # 区切りの前の「タタタタ」
            for s, g in ((10, 0.06), (12, 0.08), (13, 0.1), (14, 0.12), (15, 0.15)):
                put("snare", lambda: layer(0.16, (air(0.14, lambda u: 2600, width=0.8, env=_fall(3), seed=51), 0, 0.8),
                                           (sweep(0.1, 260, 180, decay=24), 0, 0.6)), base + s, g)
    for k in kicks:
        put("kick", lambda: sweep(0.26, 190, 47, curve=32, decay=11, drive=1.8), k, 0.42)
    put("crash", lambda: air(1.4, lambda u: 7000, width=1.0, env=_fall(4), seed=61, high=True), 0, 0.05, wet=0.3)
    put("crash", lambda: [], 9 * 16, 0.07)
    return left, right


# ---- 書き出し ----------------------------------------------------------------

def save(name: str, sides: tuple[list[float], list[float]], *, kbps: int) -> Path:
    peak = max(max(map(abs, s)) for s in sides) or 1.0
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "x.wav"
        with wave.open(str(raw), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(b"".join(struct.pack("<hh", int(a / peak * 26000), int(b / peak * 26000)) for a, b in zip(*sides)))
        out = OUT / f"{name}.ogg"
        # 短い音は 0.4 秒の測定の窓に足りないので、前後に無音を付けて測る
        log = subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-i", str(raw), "-af",
                              "adelay=500|500,apad=pad_dur=0.5,ebur128", "-f", "null", "-"],
                             capture_output=True, text=True, encoding="utf-8", check=True).stderr
        loud = (float(re.findall(r"I: +(-?[\d.]+) LUFS", log)[-1]) if name.startswith("bgm-")
                else max(float(x) for x in re.findall(r"M: *(-?[\d.]+)", log)))
        subprocess.run([shutil.which("ffmpeg"), "-y", "-loglevel", "error", "-i", str(raw),
                        "-af", f"volume={BASE_LUFS - loud:.2f}dB", "-c:a", "libopus",
                        "-b:a", f"{kbps}k", str(out)], check=True)
    return out


def main(names: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, make in SOUNDS.items():
        if not names or name in names:
            print(save(name, make(), kbps=96).name, flush=True)
    for name, song in TUNES.items():
        if not names or f"bgm-{name}" in names:
            print(save(f"bgm-{name}", bgm(**song), kbps=112).name, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])

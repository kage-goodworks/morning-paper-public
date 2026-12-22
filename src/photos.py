"""動画に出す、記事の写真（代表画像）。取りに行くのは動画で話す話題の分だけ。

本人が自分で見るためだけの動画に使う（2026-12-21 に確認）。**記事の写真は各社のものなので、
この動画を YouTube などに公開してはいけない。**公開する動画では写真を使わない（`short.photos: false`）。

写真が無い・取れない話題は、今までどおり描いた絵（src/visuals.py）を出す。
"""

from __future__ import annotations

import base64
import shutil
import struct
import subprocess
from collections import Counter
from urllib.parse import urljoin, urlsplit

#: これより小さい画像は、社名の印や絵文字のことが多い
MIN_WIDTH, MIN_HEIGHT = 300, 160
MAX_WIDTH = 1080
#: 中身の先頭 → ffmpeg に渡す形式の名前。ここに無い形式は使わない
_KINDS = [(b"\xff\xd8\xff", "jpeg_pipe"), (b"\x89PNG\r\n\x1a\n", "png_pipe")]


def kind_of(raw: bytes) -> str:
    """画像の形式。使わないものは空。純粋関数。"""
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        # 動く WebP（3D人の写真）は、止まった WebP の読み方では読めない
        return "webp_anim" if raw[12:16] == b"VP8X" and len(raw) > 20 and raw[20] & 0x02 else "webp_pipe"
    return next((name for head, name in _KINDS if raw.startswith(head)), "")


def _chunks(raw: bytes, start: int):
    """RIFF の中の (名前, 中身) を順に。壊れていればそこで止まる。"""
    i = start
    while i + 8 <= len(raw):
        name, size = raw[i:i + 4], struct.unpack("<I", raw[i + 4:i + 8])[0]
        if i + 8 + size > len(raw):
            return
        yield name, raw[i + 8:i + 8 + size]
        i += 8 + size + (size & 1)


def _chunk(name: bytes, data: bytes) -> bytes:
    return name + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")


def still_webp(raw: bytes) -> bytes:
    """動く WebP の最初の1コマを、止まった WebP に組み直す。できなければ空。純粋関数。

    本番（GitHub Actions）の ffmpeg は動く WebP を読めない（ffmpeg 9.0 から）。
    新しいソフトを入れずに読めるよう、1コマ目の絵の部分だけを取り出す。
    """
    frame = next((data for name, data in _chunks(raw, 12) if name == b"ANMF"), b"")
    if len(frame) < 16:
        return b""
    width = 1 + int.from_bytes(frame[6:9], "little")
    height = 1 + int.from_bytes(frame[9:12], "little")
    canvas = (1 + int.from_bytes(raw[24:27], "little"), 1 + int.from_bytes(raw[27:30], "little"))
    if frame[0:6] != bytes(6) or (width, height) != canvas:
        return b""                  # 1コマ目が絵の一部だけのときは使わない（位置と余白が失われる）
    parts = {name: data for name, data in _chunks(frame, 16) if name in (b"ALPH", b"VP8 ", b"VP8L")}
    picture = next(((n, d) for n, d in parts.items() if n != b"ALPH"), None)
    if picture is None:
        return b""
    body = _chunk(*picture)
    if b"ALPH" in parts and picture[0] == b"VP8 ":
        head = bytes([0x10, 0, 0, 0]) + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
        body = _chunk(b"VP8X", head) + _chunk(b"ALPH", parts[b"ALPH"]) + body
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


def jpeg_size(raw: bytes) -> tuple[int, int]:
    """JPEG の (幅, 高さ)。読めなければ (0, 0)。純粋関数。"""
    i = 2
    while i + 9 < len(raw) and raw[i] == 0xFF:
        mark, length = raw[i + 1], struct.unpack(">H", raw[i + 2:i + 4])[0]
        if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", raw[i + 5:i + 9])
            return width, height
        i += 2 + length
    return 0, 0


#: ふちの色を見るときの縮めた大きさ
EDGE_W, EDGE_H = 32, 18

#: これより画素の多い画像は開かない（小さなファイルが巨大な画像に膨らむのを防ぐ）
MAX_PIXELS = 40_000_000


def shrink(raw: bytes) -> tuple[bytes, int, int] | None:
    """幅1080までの JPEG に作り直す。小さすぎる・読めない画像は None。

    元のファイルをそのまま画面に載せず、必ず作り直した JPEG だけを使う。
    """
    kind = kind_of(raw)
    if kind == "webp_anim":
        raw = still_webp(raw)
        kind = "webp_pipe" if raw else ""
    ffmpeg = shutil.which("ffmpeg")
    if not kind or not ffmpeg:
        return None
    done = subprocess.run(
        [ffmpeg, "-nostdin", "-loglevel", "error", "-max_pixels", str(MAX_PIXELS), "-f", kind, "-i", "pipe:0", "-frames:v", "1",
         "-vf", f"scale='min({MAX_WIDTH},iw)':-2", "-pix_fmt", "yuvj420p", "-q:v", "4",
         "-f", "mjpeg", "pipe:1"], input=raw, capture_output=True, timeout=20)
    width, height = jpeg_size(done.stdout)
    if done.returncode or width < MIN_WIDTH or height < MIN_HEIGHT:
        return None
    return done.stdout, width, height


def plain_edge(raw: bytes) -> str:
    """ふちが1色の画像（ロゴ・図）なら、その色（#rrggbb）。写真なら空。"""
    done = subprocess.run(
        [shutil.which("ffmpeg"), "-nostdin", "-loglevel", "error", "-f", "jpeg_pipe", "-i", "pipe:0",
         "-frames:v", "1", "-vf", f"scale={EDGE_W}:{EDGE_H}:flags=area", "-pix_fmt", "rgb24",
         "-f", "rawvideo", "pipe:1"], input=raw, capture_output=True, timeout=20)
    if len(done.stdout) != EDGE_W * EDGE_H * 3:
        return ""
    dots = [done.stdout[i:i + 3] for i in range(0, len(done.stdout), 3)]
    ring = [d for i, d in enumerate(dots) if i // EDGE_W in (0, EDGE_H - 1) or i % EDGE_W in (0, EDGE_W - 1)]
    middle = [sorted(d[c] for d in ring)[len(ring) // 2] for c in range(3)]
    same = [all(abs(d[c] - middle[c]) <= 14 for c in range(3)) for d in dots]
    around = [same[i] for i, d in enumerate(dots)
              if i // EDGE_W in (0, EDGE_H - 1) or i % EDGE_W in (0, EDGE_W - 1)]
    rows = same[:EDGE_W] + same[-EDGE_W:]           # 横長のロゴは、左右の端まで文字が届く
    plain = sum(around) >= 0.93 * len(around) or sum(rows) >= 0.97 * len(rows)
    return "#" + "".join(f"{v:02x}" for v in middle) if plain else ""


def _find_url(cand, fetch_text) -> str:
    """記事ページから代表画像を探す（本文を配信から取った記事は、画像の URL を持っていない）。"""
    from .clients.parsers.article_html import representative_image

    if not cand.urls:
        return ""
    found = representative_image(fetch_text(cand.urls[0]))
    return urljoin(cand.urls[0], found) if found else ""


def collect(script: dict, cands: list, *, until: float, fetch=None, fetch_text=None) -> dict[str, dict]:
    """話す話題の写真を集める。{story_id: {"src", "credit", "wide"}}。取れない話題は入らない。

    `until`（monotonic）を過ぎたら、その時点で取れている分だけで進む。
    """
    from .clients.real import http
    from .short import run_until

    fetch = fetch or http.fetch_image
    fetch_text = fetch_text or http.fetch_page
    by_id = {c.story_id: c for c in cands}
    told = [p for s in script["shorts"] for p in s["parts"] if p.get("story_id")]

    def find(sid: str, url: str) -> str:
        try:
            return url or (_find_url(by_id[sid], fetch_text) if sid in by_id else "")
        except Exception:  # noqa: BLE001 - 写真が無くても絵を出せる
            return ""

    def load(sid: str, url: str) -> dict | None:
        try:
            found = shrink(fetch(url))
        except Exception:  # noqa: BLE001
            return None
        if not found:
            return None
        raw, width, height = found
        cand = by_id.get(sid)
        host = urlsplit(cand.urls[0] if cand and cand.urls else url).hostname or ""
        return {"src": "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii"),
                "credit": host.removeprefix("www."), "wide": round(width / height, 2),
                "edge": plain_edge(raw)}

    # 期限が来たら、止まった通信を待たずに、取れた分だけで進む
    urls = run_until(find, [(p["story_id"], str(p.get("image") or "")) for p in told], workers=8, stop=until)
    # 別々の話題に同じ画像が付いていたら、記事の写真ではなくサイトの印
    times = Counter(urls.values())
    found = run_until(load, [(sid, u) for sid, u in urls.items() if u and times[u] == 1], workers=8, stop=until)
    return {sid: photo for sid, photo in found.items() if photo}


def attach(script: dict, found: dict[str, dict]) -> None:
    """集めた写真を、話題の場面に付ける。台本の記録（state）には残さない。"""
    for short in script["shorts"]:
        for part in short["parts"]:
            if part.get("story_id") in found:
                part["photo"] = found[part["story_id"]]

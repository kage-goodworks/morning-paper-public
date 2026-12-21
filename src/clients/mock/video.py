"""動画づくりのモック。声（VOICEVOX）と撮影（Playwright・ffmpeg）を使わず、
中身のない小さなファイルを置くだけ。台本と投稿の経路は本番と同じものを通す。"""

from __future__ import annotations

import json
from pathlib import Path

from .context import MockContext


class MockVideoMaker:
    def __init__(self, ctx: MockContext) -> None:
        self.ctx = ctx
        self.made: list[dict] = []

    def make(self, script: dict, out: Path, *, date_str: str) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mock video\n")
        self.made.append({"date": date_str, "script": script})
        return out

    def join(self, paths: list[Path], out: Path) -> Path:
        out.write_bytes(b"".join(p.read_bytes() for p in paths))
        return out

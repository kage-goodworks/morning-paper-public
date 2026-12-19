"""ショート動画の効果音と BGM を選ぶ。音そのものは `scripts/build_audio.py` で作った `assets/audio/`。

どの音も同じ大きさ（効果音は瞬間の最大、BGM は全体で BASE_LUFS）にそろえてある。ここでは声との差だけを決める。
声のじゃまをしないことを優先する（参考にした「かぷぷ」の目安は、効果音が声の4〜8dB下）。
"""

from __future__ import annotations

from itertools import cycle
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "assets" / "audio"
BASE_LUFS = -18.0

#: 音の種類 → (音の名前。複数あれば順に使い、同じ音の繰り返しを避ける, 効果音の基準からの差 dB)
KINDS = {
    "whoosh": (["whoosh-1", "whoosh-2", "whoosh-3"], -4),   # 場面の頭。ほかの音の下に敷く
    "pop": (["pop-1", "pop-2", "pop-3"], 0),
    "zap": (["zap"], 2),
    "stamp": (["stamp"], 2),
    "alarm": (["alarm"], 0),
    "chime": (["chime-1", "chime-2"], -2),
    "fix": (["fix"], -2),
    "ask": (["ask"], -1),
    "rise": (["rise"], -1),
    "fall": (["fall"], -1),
    "dash": (["dash"], 0),
}

#: 絵の動きの型（src/visuals.py）→ 音の種類と、文の頭からの遅れ（秒）。
#: 遅れは、当たる・押される・止まる瞬間（templates/short.css）に音の山が来るように決めた
BY_ACT = {"attack": ("zap", 0.44), "block": ("zap", 0.3), "stop": ("stamp", 0.68), "launch": ("chime", 0.1),
          "fix": ("fix", 0.75), "leak": ("alarm", 0.2), "ask": ("ask", 0.15), "up": ("rise", 0.1),
          "down": ("fall", 0.1), "fast": ("dash", 0.05)}

#: 分野の名前に含まれる言葉 → 曲。当てはまらなければ dev
_BGM = [("トップ", "top"), ("くらし", "life"), ("世の中", "life"), ("趣味", "life"), ("ゲーム", "life"),
        ("セキュリティ", "security"), ("AI", "ai")]


def bgm_for(genre: str) -> Path:
    """分野に合う曲。純粋関数。"""
    name = next((song for word, song in _BGM if word in genre), "dev")
    return FOLDER / f"bgm-{name}.ogg"


def cues_for(beats) -> list[tuple[Path, float, float]]:
    """場面の列から、鳴らす音（ファイル, 時刻, 基準からの差 dB）を決める。純粋関数。

    場面の頭は風切り音、文が変わって絵が替わるところは、その絵の動きに合う音。
    """
    files = {kind: cycle(names) for kind, (names, _) in KINDS.items()}
    out: list[tuple[Path, float, float]] = []

    def play(kind: str, at: float) -> None:
        out.append((FOLDER / f"{next(files[kind])}.ogg", max(0.0, at), KINDS[kind][1]))

    for b in beats:
        play("whoosh", b.start - 0.12)            # 切り替わる瞬間に音の山が来るよう、少し先に鳴らす
        for j, visual in enumerate(b.data.get("visuals") or []):
            if j < len(b.marks):
                kind, late = BY_ACT.get(visual["act"], ("pop", 0.1))
                play(kind, b.start + (b.marks[j] if j else 0.0) + late)
    return out

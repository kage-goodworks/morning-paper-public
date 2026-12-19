"""動画の下段の絵（src/visuals.py）と効果音（src/sfx.py）。"""

from __future__ import annotations

import re
import wave
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

from src import sfx, visuals

CSS = (Path(__file__).resolve().parents[1] / "templates" / "short.css").read_text(encoding="utf-8")


def test_絵はすべて正しいSVGで_台本から選べる物には絵がある():
    for name, svg in visuals.ICONS.items():
        assert ElementTree.fromstring(svg).tag == "svg", name
    assert set(visuals.OBJECTS) <= set(visuals.ICONS)
    assert {i for i, _ in visuals._ICON_WORDS} <= set(visuals.OBJECTS)
    assert {a for a, _ in visuals._ACT_WORDS} <= set(visuals.ACTS)


def test_選ばれた絵を使い_使えない指定は文の言葉から選ぶ():
    good = {"act": "attack", "a": {"icon": "ai", "label": "攻撃AI"}, "b": {"icon": "cloud", "label": "AWS"}}
    texts = ["AIがAWSに侵入したのだ。", "えきねっとから情報が漏れたのだ。", "メモリが安くなったのだ。"]
    # 2つめは相手が居ない攻撃、3つめは足りない
    out = visuals.clean([good, {"act": "attack", "a": {"icon": "ai"}, "b": None}], texts)
    assert out[0] == good
    assert (out[1]["act"], out[1]["a"]["icon"]) == ("leak", "train")
    assert (out[2]["act"], out[2]["a"]["icon"]) == ("down", "chip")
    assert len(visuals.clean("壊れた値", texts)) == 3
    assert visuals.clean(None, ["新しくなったのだ。"], hint="キーボード")[0]["a"]["icon"] == "keyboard"


def test_どの動きも_相手の有無にかかわらず絵になり_名前は逃がす():
    a, b = {"icon": "ai", "label": "<b>"}, {"icon": "cloud", "label": ""}
    for act, (_, pair) in visuals.ACTS.items():
        for other in ([b] if pair else [None, b]):
            html = visuals.stage_html({"act": act, "a": a, "b": other}, 1.0, 2.0)
            assert "&lt;b&gt;" in html and html.count("<div") == html.count("</div>")


def test_動きの名前が部品の名前とぶつからない():
    # 舞台の class（動きの名前）に部品の見た目が当たり、舞台ごと動いた（試作の「vs」）
    for act in visuals.ACTS:
        assert not re.search(rf"^\\.{act}\\s*[{{,]", CSS, re.M), act


def test_効果音を合成し_場面と動きに合わせて鳴らす(tmp_path):
    sounds = sfx.write_sounds(tmp_path)
    assert {*sfx.BY_ACT.values(), "pop", "whoosh"} <= set(sounds)
    for path in sounds.values():
        with wave.open(str(path), "rb") as w:
            data = w.readframes(w.getnframes())
            assert w.getnframes() / w.getframerate() < 0.5
        peak = max(abs(int.from_bytes(data[i:i + 2], "little", signed=True)) for i in range(0, len(data), 2))
        assert 0.12 < peak / 32767 < 0.14                   # 声より小さく、どの音も同じ高さ
    beat = SimpleNamespace(start=10.0, marks=[0.0, 2.0],
                           data={"visuals": [{"act": "attack"}, {"act": "give"}]})
    assert sfx.cues_for([beat]) == [("whoosh", 10.0), ("hit", 10.7), ("pop", 12.12)]

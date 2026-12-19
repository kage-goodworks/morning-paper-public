"""動画の下段の絵（src/visuals.py）と効果音（src/sfx.py）。"""

from __future__ import annotations

import re
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

from src import sfx, short, visuals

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


def test_音のファイルがそろい_場面と動きに合わせて鳴らす():
    for names, _ in sfx.KINDS.values():
        assert all((sfx.FOLDER / f"{n}.ogg").exists() for n in names)
    assert {kind for kind, _ in sfx.BY_ACT.values()} <= set(sfx.KINDS) and set(sfx.BY_ACT) <= set(visuals.ACTS)
    beats = [SimpleNamespace(start=0.0, marks=[0.0], data={"visuals": [{"act": "give"}]}),
             SimpleNamespace(start=10.0, marks=[0.0, 2.0], data={"visuals": [{"act": "attack"}, {"act": "talk"}]})]
    cues = [(p.stem, round(at, 2)) for p, at, _ in sfx.cues_for(beats)]
    # 同じ種類は順に別の音を使い、始まりより前には出ない
    assert cues == [("whoosh-1", 0.0), ("pop-1", 0.1), ("whoosh-2", 9.88), ("zap", 10.44), ("pop-2", 12.1)]


def test_分野に合う曲を選ぶ():
    picked = [sfx.bgm_for(g) for g in ("今日のトップ", "くらし", "セキュリティ", "AI", "開発・クラウド", "知らない分野")]
    assert [p.stem for p in picked] == ["bgm-top", "bgm-life", "bgm-security", "bgm-ai", "bgm-dev", "bgm-dev"]
    assert all(p.exists() for p in picked)


def test_効果音とBGMを混ぜても_声の大きさを保ち_声の間はBGMが下がる(tmp_path):
    """実際に混ぜて測る。前半だけに声の代わりの音を置く。"""
    say = tmp_path / "say.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=300:d=4", str(say)], check=True)

    def level(path, a, b):
        log = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af",
                              f"highpass=f=1500,highpass=f=1500,atrim={a}:{b},volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True, encoding="utf-8", check=True).stderr
        return float(re.search(r"mean_volume: (-?[\d.]+)", log)[1])

    out = short.mix_audio([(say, 0.0)], 8.0, tmp_path / "mix.wav", bgm=sfx.bgm_for("くらし"),
                          sounds=[(sfx.FOLDER / "pop-1.ogg", 5.0, 0.0)])
    with wave.open(str(out), "rb") as w:
        assert abs(w.getnframes() / w.getframerate() - 8.0) < 0.05
    assert level(out, 5.5, 7) > level(out, 1, 3.5) + 1.5

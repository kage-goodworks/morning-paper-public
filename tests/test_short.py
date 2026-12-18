"""ニュース総まとめ動画（src/short.py）の純粋関数。撮影と音声は PC での試作で確かめる。"""

from __future__ import annotations

import json

import pytest

from src import short

DAILY = """---
summary: x
---

# 2026-12-18 のニュース

## 一覧

### AI・機械学習

#### GoogleがGemini Live Duplex 1発表 ^s_cbd00d
- [元記事A](https://example.invalid/a) — [[40_Knowledge/News/ai/2026/12/2026-12-17-c6f94be7|元記事A]]

#### ChatGPTにPayPayプラグイン追加 ^s_87c028
- [元記事B](https://example.invalid/b) — [[40_Knowledge/News/ai/2026/12/2026-12-17-87c0283c|元記事B]]

## 取得状況

#### これは一覧ではない ^s_000000
"""


def test_日次ノートの一覧だけを話題として読む():
    found = short.parse_daily(DAILY)
    assert [c.story_id for c in found] == ["s_cbd00d", "s_87c028"]
    assert found[0].category == "AI・機械学習"
    assert found[0].note_paths == ["40_Knowledge/News/ai/2026/12/2026-12-17-c6f94be7"]


def test_記事ノートの本文の冒頭を取る():
    text = "# 題\n\n## 本文\n\n> 引用\n本文の一文目。\n二文目。\n\n## 反応\n- はてな 1件"
    assert short.note_excerpt(text) == "本文の一文目。 二文目。"


def _script(**over):
    data = {"hook": {"big": "今日のニュース", "speech": "始めるのだ。"},
            "sections": [
                {"genre": "AI", "speech": "まずはAIなのだ。",
                 "items": [{"story_id": "s_cbd00d", "headline": "Gemini/話しながら聞く",
                            "emphasis": "Gemini", "speech": "一文目なのだ。二文目なのだ。",
                            "caption": "一文目。二文目。"}],
                 "more": ["ほかの話題A", "ほかの話題B"]},
                {"genre": "空", "items": [], "more": []}],
            "outro": {"big": "以上なのだ", "speech": "おわりなのだ。"}}
    data.update(over)
    return data


def test_台本は前後の説明を捨てて検証し_空の分野を捨てる():
    raw = "はい、台本です。\n```json\n" + json.dumps(_script(), ensure_ascii=False) + "\n```"
    data = short.parse_script(raw, known_ids={"s_cbd00d"})
    assert [s["genre"] for s in data["sections"]] == ["AI"]
    assert data["hook"]["caption"] == "始めるのだ。"           # 字幕が無ければ読み上げ
    assert short.count_stories(data) == 3                      # 紹介1件＋ほかにも2件


def test_一覧に無い話題は台本に入れない():
    with pytest.raises(ValueError):
        short.parse_script(json.dumps(_script(), ensure_ascii=False), known_ids={"s_other"})


def test_全部を入れるよう指示し_読み手の像を渡す():
    cands = short.parse_daily(DAILY)
    prompt = short.build_script_prompt(cands, date_str="2026-12-18", profile="趣味はゲーム")
    assert "1件も落とさない" in prompt and "ずんだもん" in prompt
    assert "趣味はゲーム" in prompt and "s_87c028" in prompt


def test_文に分ける():
    assert short.split_sentences("一つ目。二つ目！ 三つ目") == ["一つ目。", "二つ目！", "三つ目"]


class _Voice:
    def __init__(self):
        self.said = []

    def synth(self, text, out):
        self.said.append(text)
        return 0.1 * len(text)


def test_場面と字幕の時刻は読み上げの長さで決まる(tmp_path):
    script = short.parse_script(json.dumps(_script(), ensure_ascii=False))
    voice = _Voice()
    beats, cues, clips, total = short.build_timeline(script, voice, tmp_path)
    assert [b.kind for b in beats] == ["hook", "genre", "item", "outro"]
    assert voice.said[2:4] == ["一文目なのだ。", "二文目なのだ。"]          # 読み上げは speech
    assert [c.text for c in cues][2:4] == ["一文目。", "二文目。"]         # 字幕は caption
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))          # 字幕は重ならない
    assert beats[1].end - beats[1].start >= 2.0                           # 「ほかにも」を流す時間
    assert total == pytest.approx(beats[-1].end)


def test_HTMLは文字を逃がし_大事な語を強調し_クレジットを出す(tmp_path):
    data = _script()
    data["sections"][0]["items"][0]["headline"] = "<script>危険/Gemini"
    script = short.parse_script(json.dumps(data, ensure_ascii=False))
    beats, cues, _, total = short.build_timeline(script, _Voice(), tmp_path)
    html = short.build_html(script, beats, cues, date_label="12/18", total=total)
    assert "<script>危険" not in html and "&lt;script&gt;危険" in html
    assert "<em>Gemini</em>" in html
    assert html.count('class="cap"') == len(cues)
    assert "VOICEVOX:ずんだもん" in html and 'lang="ja"' in html
    assert "ほかの話題A" in html


def test_既定では毎日の動画は作らず_声は無料のずんだもん():
    from src.config import load as load_config
    cfg = load_config()
    assert cfg.get("short.enabled") is False
    assert cfg.get("short.voice") == "voicevox" and cfg.get("short.voicevox_speaker") == 3

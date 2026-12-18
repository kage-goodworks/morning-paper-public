"""短い動画（src/short.py）の純粋関数。撮影と音声は PC での試作で確かめる。"""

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
    data = {"intro": {"text": "今日の3本"}, "outro": {"text": "では"},
            "items": [{"story_id": "s_cbd00d", "headline": "見出し",
                       "points": ["a", "b", "c", "d"], "narration": "一文目。二文目。"}]}
    data.update(over)
    return data


def test_台本は前後の説明を捨てて検証する():
    raw = "はい、台本です。\n```json\n" + json.dumps(_script(), ensure_ascii=False) + "\n```"
    data = short.parse_script(raw, known_ids={"s_cbd00d"})
    assert data["items"][0]["points"] == ["a", "b", "c"]          # 要点は3つまで
    assert data["items"][0]["speech"] == "一文目。二文目。"         # 読み上げが無ければ本文


def test_一覧に無い話題を台本に入れない():
    with pytest.raises(ValueError):
        short.parse_script(json.dumps(_script()), known_ids={"s_other"})


def test_文に分ける():
    assert short.split_sentences("一つ目。二つ目！ 三つ目") == ["一つ目。", "二つ目！", "三つ目"]


class _Voice:
    def synth(self, text, out):
        return 0.1 * len(text)


def test_場面と字幕の時刻は読み上げの長さで決まる(tmp_path):
    script = short.parse_script(json.dumps(_script(), ensure_ascii=False))
    scenes, cues, clips, total = short.build_timeline(script, _Voice(), tmp_path)
    assert [s.kind for s in scenes] == ["intro", "item", "outro"]
    assert [c.text for c in cues] == ["今日の3本", "一文目。", "二文目。", "では"]
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))   # 字幕は重ならない
    assert total == pytest.approx(scenes[-1].end)


def test_HTMLは文字を逃がし_全場面と字幕を持つ(tmp_path):
    script = short.parse_script(json.dumps(_script(
        items=[{"story_id": "s_cbd00d", "headline": "<b>危険</b>", "narration": "文。"}]),
        ensure_ascii=False))
    scenes, cues, _, total = short.build_timeline(script, _Voice(), tmp_path)
    html = short.build_html(script, scenes, cues, date_label="12月18日", total=total)
    assert "<b>危険</b>" not in html and "&lt;b&gt;危険&lt;/b&gt;" in html
    assert html.count('class="cap"') == len(cues)
    assert 'lang="ja"' in html


def test_既定では毎日の動画は作らない():
    from src.config import load as load_config
    assert load_config().get("short.enabled") is False

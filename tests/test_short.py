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
            "overview": {"points": ["点1", "点2", "点3"],
                         "speech": "今日のポイントなのだ。1つめ。2つめ。3つめ。"},
            "sections": [
                {"genre": "AI", "speech": "まずはAIなのだ。",
                 "items": [{"story_id": "s_cbd00d", "headline": "Gemini/話しながら聞く",
                            "emphasis": "Gemini", "speech": "一文目なのだ。二文目なのだ。",
                            "caption": "一文目。二文目。",
                            "topic": "Gemini", "facts": ["事実A", ""], "use": "使い道"}],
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
    assert [b.kind for b in beats] == ["hook", "overview", "genre", "item", "outro"]
    assert voice.said[6:8] == ["一文目なのだ。", "二文目なのだ。"]          # 読み上げは speech
    assert [c.text for c in cues][6:8] == ["一文目。", "二文目。"]         # 字幕は caption
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))          # 字幕は重ならない
    assert len(beats[1].marks) == 4 and beats[1].marks[0] < beats[1].marks[1]
    # 声の無い時間を作らない（試作2の「謎の間」）: 場面の長さは読み上げ＋短い間だけ
    genre = beats[2]
    assert genre.end - genre.start == pytest.approx(0.1 + 0.1 * len("まずはAIなのだ。") + 0.12)
    assert [round(start, 3) for _, start in clips] == [round(c.start, 3) for c in cues]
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
    assert "ほかの話題A" in html and "今日のポイント" in html


def test_毎日の成果物は動画で_声は無料のずんだもん():
    import yaml
    from pathlib import Path
    data = yaml.safe_load((Path(__file__).resolve().parents[1] / "config.yml").read_text(encoding="utf-8"))
    assert data["short"]["enabled"] is True          # 本番の設定（試験では conftest が既定で止める）
    assert data["short"]["voice"] == "voicevox" and data["short"]["voicevox_speaker"] == 3


def test_名前の途中の中黒を取って読む():
    assert short.speech_text("ジェミニ・ライブ・デュプレックス、見る・聞く") == "ジェミニライブデュプレックス、見る・聞く"


def test_文ごとの速さをそろえる():
    slow = {"accent_phrases": [{"moras": [{"consonant_length": 0.05, "vowel_length": 0.15}] * 10}]}
    fast = {"accent_phrases": [{"moras": [{"consonant_length": 0.03, "vowel_length": 0.09}] * 10}]}
    # 1モーラ 0.2 秒の文は速く、0.12 秒の文はそのままに近く読ませる
    assert short.even_speed(slow, rate=8.0) == pytest.approx(1.45)
    assert short.even_speed(fast, rate=8.0) == pytest.approx(1.0)
    assert short.even_speed({}, rate=8.0) == 1.0


def test_長い見出しは小さくして1行に収める():
    assert short.fit_size("PHPに") == 140
    assert short.fit_size("PayPayクーポン") < 140
    assert short.fit_size("とても長い見出しがここに入ってしまう場合") == 72


def test_ほかにもは分野の間に分けて出す():
    slots = short.ticker_slots([f"見出し{i}" for i in range(10)], 0.0, 8.0)
    assert slots[0][1] == 0.0 and slots[-1][2] == pytest.approx(8.0)
    assert sum(len(t.split(" ／ ")) for t, _, _ in slots) == 10
    assert all(z - a >= 1.5 for _, a, z in slots)


def test_紹介した話題を知識ノートの項目にする():
    script = short.parse_script(json.dumps(_script(), ensure_ascii=False))
    cands = [short.Candidate(story_id="s_cbd00d", title="t", category="AI", code="ai",
                             note_paths=["40_Knowledge/News/a"], urls=["https://example.com/a"])]
    entries = short.knowledge_entries(script, cands, date_str="2026-12-18")
    assert len(entries) == 1
    e = entries[0]
    assert (e.topic, e.category, e.facts, e.use) == ("Gemini", "ai", ["事実A"], "使い道")
    assert e.notes == ["40_Knowledge/News/a"] and e.sources == ["https://example.com/a"]


def test_朝の一覧から題材を作る():
    from src.models import Article, Story
    art = Article(id="a1", url="https://example.com/a", title="元記事", source="x",
                  category="ai", published_at="2026-12-18T00:00:00Z",
                  body_md="# 題\n\n本文の一文目。")
    story = Story(id="s_1", title="話題", category="ai", article_ids=["a1"])
    cands = short.candidates_from({"ai": [story]}, {"a1": art}, labels={"ai": "AI・機械学習"})
    assert cands[0].category == "AI・機械学習" and cands[0].code == "ai"
    assert cands[0].urls == ["https://example.com/a"] and "本文の一文目" in cands[0].excerpt


def test_字幕が見出しになっていたら読み上げの文を出す():
    speech = "ノードジェイエス26に重大な穴が見つかったのだ。すぐ更新するのだ。"
    assert short.full_caption(speech, "Node.js 26：緊急アップデート") == speech
    good = "Node.js 26に重大な穴が見つかったのだ。すぐ更新するのだ。"
    assert short.full_caption(speech, good) == good


def test_紹介が多すぎたら後ろからほかにもへ移し_話題は落とさない():
    items = [{"story_id": f"s_{i}", "headline": f"話題/{i}", "speech": "読むのだ。"}
             for i in range(20)]
    data = _script(sections=[{"genre": "AI", "speech": "AIなのだ。", "items": items[:12]},
                             {"genre": "開発", "speech": "開発なのだ。", "items": items[12:]}])
    script = short.parse_script(json.dumps(data, ensure_ascii=False))
    assert sum(len(s["items"]) for s in script["sections"]) == short.MAX_ITEMS
    assert short.count_stories(script) == 20
    assert script["sections"][0]["more"][0] == "話題 8"


def test_その日の台本を残し_同じ台本で作り直せる(tmp_path):
    script = short.parse_script(json.dumps(_script(), ensure_ascii=False))
    short.keep_script(tmp_path, "2026-12-19", script)
    kept = json.loads((tmp_path / "state/short.json").read_text(encoding="utf-8"))
    assert kept["date"] == "2026-12-19" and json.loads(kept["script"]) == script


def test_指示の言い回しは主題名にしない():
    from src import knowledge
    for name in ("既存の主題なし", "該当なし", "なし", "自由記述", "TOPICS"):
        assert knowledge.clean_topic(name) == knowledge.UNSORTED
    for name in ("Gemini", "セキュリティ対策", "主題歌の生成AI"):
        assert knowledge.clean_topic(name) == name
    index = knowledge.Index()
    for name in ("既存の主題なし", "AWS"):
        index.topics[name] = knowledge.Topic(name, "p", "ai", "2026-12-19", 1)
    assert knowledge.topic_names(index) == ["AWS"]

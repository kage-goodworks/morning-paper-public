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


def _cand(sid, title="話題", category="AI", excerpt="", **kw):
    return short.Candidate(story_id=sid, title=title, category=category, excerpt=excerpt, **kw)


def _part(**over):
    return {"headline": "Gemini/話しながら聞く", "emphasis": "Gemini", "speech": "一文目なのだ。二文目なのだ。",
            "caption": "一文目。二文目。", "keys": ["要点1", "要点2"], **over}


def _item(sid, **over):
    return {"story_id": sid, "topic": "Gemini", "facts": ["事実A", ""], "use": "使い道", **_part(**over)}


def _data(sections=None, **over):
    data = {"top": {"story_id": "s_top", "topic": "トップ", "facts": ["事実T"], "use": "",
                    "hook": _part(speech="驚きなのだ。", caption="驚きなのだ。", keys=["驚き"]),
                    "overview": {"points": ["点1", "点2", "点3"],
                                 "speech": "今日のポイントなのだ。1つめ。2つめ。3つめ。"},
                    "beats": [_part(), _part(), _part()]},
            "sections": sections if sections is not None else [
                {"genre": "AI", "hook": _part(), "items": [_item("s_a")], "more": ["s_b", "s_unknown"]},
                {"genre": "開発", "hook": _part(), "items": [_item("s_c")], "more": []}]}
    data.update(over)
    return json.dumps(data, ensure_ascii=False)


CANDS = [_cand("s_top"), _cand("s_a"), _cand("s_b", "話題B"), _cand("s_c", category="開発"),
         _cand("s_d", "落とされた話題", category="開発")]


def test_台本は前後の説明を捨て_トップと分野ごとの動画に分ける():
    script = short.parse_script("はい。\n```json\n" + _data() + "\n```", CANDS)
    assert [(s["kind"], s["genre"]) for s in script["shorts"]] == [
        ("top", "今日のトップ"), ("genre", "AI"), ("genre", "開発")]
    assert [p["kind"] for p in script["shorts"][0]["parts"]] == [
        "hook", "overview", "item", "item", "item", "next"]
    # 締めは次の動画の予告。最後の1本だけ終わりの一言
    assert [s["parts"][-1]["speech"] for s in script["shorts"]] == [
        "次は、AIなのだ。", "次は、開発なのだ。", "今日のニュースは以上なのだ。"]


def test_どの話題も必ず1回だけ出す():
    script = short.parse_script(_data(), CANDS)
    assert sorted(short.story_ids(script)) == sorted(c.story_id for c in CANDS)
    # Gemini が書き落とした話題は、同じ分類の多い分野へ足す。一覧に無い話題は入れない
    assert script["shorts"][2]["more"] == [{"story_id": "s_d", "title": "落とされた話題"}]
    # 二重に選ばれても1回
    twice = [{"genre": "AI", "hook": _part(), "items": [_item("s_top"), _item("s_a")], "more": ["s_a", "s_b"]},
             {"genre": "開発", "hook": _part(), "items": [_item("s_a"), _item("s_c")], "more": ["s_b"]}]
    ids = short.story_ids(short.parse_script(_data(twice), CANDS))
    assert len(ids) == len(set(ids)) == len(CANDS)


def test_分野や紹介が多すぎたらたたみ_話題は落とさない():
    cands = [_cand("s_top")] + [_cand(f"s_{i}", category=f"c{i // 6}") for i in range(36)]
    sections = [{"genre": f"g{g}", "hook": _part(),
                 "items": [_item(f"s_{g * 6 + i}") for i in range(6)], "more": []} for g in range(6)]
    script = short.parse_script(_data(sections), cands)
    assert len(script["shorts"]) == short.MAX_SHORTS
    assert all(len(s["entries"]) <= short.MAX_ITEMS for s in script["shorts"])
    assert sorted(short.story_ids(script)) == sorted(c.story_id for c in cands)


def test_トップが使えない日は分野の動画だけにし_話題が無ければ失敗にする():
    script = short.parse_script(_data(top={"story_id": "s_unknown"}), CANDS)
    assert [s["kind"] for s in script["shorts"]] == ["genre", "genre"]
    assert "s_top" in short.story_ids(script)
    for bad in ("台本ではない", _data([]), _data([{"genre": "x", "items": [_item("s_unknown")]}])):
        with pytest.raises(ValueError):
            short.parse_script(bad, CANDS)


def test_大きな数字は渡した本文にあるものだけ出す():
    cand = [_cand("s", "39件の脆弱性修正", excerpt="影響は1,200社")]
    assert short.grounded_number("39件", cand) == "39件"
    assert short.grounded_number("1200社", cand) == "1200社"
    assert short.grounded_number("40件", cand) == "" and short.grounded_number("多数", cand) == ""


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
    top = short.parse_script(_data(), CANDS)["shorts"][0]
    voice = _Voice()
    beats, cues, clips, total = short.build_timeline(top, voice, tmp_path)
    assert [b.kind for b in beats] == ["hook", "overview", "item", "item", "item", "next"]
    assert [b.index for b in beats] == [0, 0, 1, 2, 3, 0]
    assert voice.said[5:7] == ["一文目なのだ。", "二文目なのだ。"]          # 読み上げは speech
    assert [(c.text, c.key) for c in cues[5:7]] == [("一文目。", "要点1"), ("二文目。", "要点2")]
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))          # 字幕は重ならない
    assert len(beats[1].marks) == 4 and beats[1].marks[0] < beats[1].marks[1]
    # 声の無い時間は、文の間と話題の切れ目の決まった長さだけ（試作2の「謎の間」）
    gaps = {round(b.start - a.end, 2) for a, b in zip(cues, cues[1:])}
    assert gaps == {short.GAP_SENTENCE, short.GAP_TOPIC}
    assert clips[0][1] == 0.0 and total == pytest.approx(cues[-1].end + short.TAIL)


def test_HTMLは文字を逃がし_大事な語を強調し_クレジットを出す(tmp_path):
    sections = [{"genre": "AI", "hook": _part(), "more": [],
                 "items": [_item("s_a", headline="<script>危険/Gemini", number="39件", note="補足の行")]}]
    cands = [_cand("s_top"), _cand("s_a", "39件"), _cand("s_b", "話題B")]
    ai = short.parse_script(_data(sections), cands)["shorts"][1]
    beats, cues, _, total = short.build_timeline(ai, _Voice(), tmp_path)
    html = short.build_html(ai, beats, cues, date_label="12/18", total=total, number=2, count=2)
    assert "<script>" not in html and "&lt;</i>" in html
    assert html.count("</em>") >= len("Gemini") and "39件" in html and "補足の行" in html
    assert html.count('class="cap"') == len(cues) and "要点1" in html
    assert "VOICEVOX:ずんだもん" in html and 'lang="ja"' in html
    assert "話題B" in html and "2/2本目" in html


def test_スレッドに全部の話題を元記事のリンク付きで並べる():
    cands = [_cand("s_top", "A|B <x>", urls=["https://example.com/?a=1&b=2"])] + CANDS[1:]
    script = short.parse_script(_data(), cands)
    messages = short.list_messages(script, cands)
    assert [t for t, _ in messages] == ["1/3本目 今日のトップ", "2/3本目 AI", "3/3本目 開発"]
    body = "\n".join(b["text"]["text"] for _, blocks in messages for b in blocks)
    assert "<https://example.com/?a=1&amp;b=2|A｜B &lt;x&gt;>" in body
    assert body.count("• ") == len(cands)
    small = short.list_messages(script, cands, limit=20)
    assert "\n".join(b["text"]["text"] for _, bs in small for b in bs).count("• ") == len(cands)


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
    assert short.even_speed(slow, rate=8.0) == pytest.approx(1.6)
    assert short.even_speed(fast, rate=8.0) == pytest.approx(1.0)
    assert short.even_speed({}, rate=8.0) == 1.0


def test_長い見出しは小さくして1行に収める():
    assert short.fit_size("PHPに") == 140
    assert short.fit_size("PayPayクーポン") < 140
    assert short.fit_size("とても長い見出しがここに入ってしまう場合") == 72


def test_ほかにもは動画の間に分けて全部出す():
    slots = short.ticker_slots([f"見出し{i}" for i in range(10)], 0.0, 8.0)
    assert slots[0][1] == 0.0 and slots[-1][2] == pytest.approx(8.0)
    assert sum(len(group) for group, _, _ in slots) == 10
    assert all(z - a >= 1.5 for _, a, z in slots)


def test_紹介した話題を知識ノートの項目にする():
    script = short.parse_script(_data(), CANDS)
    cands = [_cand("s_a", "t", code="ai", note_paths=["40_Knowledge/News/a"],
                   urls=["https://example.com/a"])]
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


def test_その日の台本を残し_同じ台本で作り直せる(tmp_path):
    script = short.parse_script(_data(), CANDS)
    short.keep_script(tmp_path, "2026-12-19", script)
    kept = (tmp_path / "state/short.json").read_text(encoding="utf-8")
    assert short.load_kept(kept, date_str="2026-12-19") == ("2026-12-19", script)
    with pytest.raises(ValueError):
        short.load_kept(kept, date_str="2026-12-20")        # 別の日の台本では作らない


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


def test_1コマの撮影に失敗したら_そのコマだけ撮り直す():
    class Page:
        def __init__(self, fails):
            self.fails = fails

        def screenshot(self, **kw):
            self.fails -= 1
            if self.fails >= 0:
                raise RuntimeError("Unable to capture screenshot")
            return b"jpg"

    assert short.take_frame(Page(2), wait=0) == b"jpg"
    with pytest.raises(RuntimeError):
        short.take_frame(Page(9), wait=0)


def test_字幕は小さいかなの前で改行しない():
    assert short.caption_html("はっきり<b>") == "は\u2060っきり&lt;b&gt;"
    assert short.caption_html("なのだ。") == "なの\u2060だ。"


def test_長すぎる台本は文の切れ目で止める():
    part = short._say({"speech": "あいうえおなのだ。" * 70, "headline": "長" * 500, "keys": ["鍵"] * 70})
    assert len(short.split_sentences(part["speech"])) == short.MAX_SENTENCES == len(part["keys"])
    assert part["caption"] == part["speech"] and len(part["headline"]) == 60
    assert short._say({"speech": "あ" * 1000})["speech"] == ""       # 話題は「ほかにも」へ回る


def test_動画が長くなりすぎたら次の話題に入らず締める(tmp_path):
    class Slow:
        def synth(self, text, out):
            return 30.0
    say = {"speech": "あ。", "caption": "あ。"}
    parts = [{**say, "kind": k} for k in ("hook", "item", "item", "item", "next")]
    beats, _, _, total = short.build_timeline({"parts": parts}, Slow(), tmp_path)
    assert [b.kind for b in beats] == ["hook", "item", "next"] and total < 95


def test_止まった動画は待たず_できた分だけ返す():
    import threading
    import time
    began = time.monotonic()
    forever = threading.Event()

    def work(number, name):
        if number == 1:
            forever.wait(30)
        return name
    made = short.run_until(work, [(1, "a"), (2, "b"), (3, "c")], workers=2, stop=began + 1.0)
    forever.set()
    assert made == {2: "b", 3: "c"} and time.monotonic() - began < 5


def test_壊れた文字のある台本でも止まらない(tmp_path):
    short.keep_script(tmp_path, "2026-12-19", {"shorts": ["\ud800"]})
    assert short.load_json('["\\ud83d\\ude00", "a\\ud800"]') == ["😀", "a?"]


def test_収集が長引いた日は動画を早く切り上げる():
    cfg = {}
    assert short.time_limits(cfg, 3 * 60, began=0.0) == (25 * 60, 30 * 60)
    assert short.time_limits(cfg, 16 * 60, began=0.0) == (32 * 60, 33 * 60)
    last, _ = short.time_limits(cfg, 34 * 60, began=0.0)
    assert last < 34 * 60                       # もう作る時間が無い。従来の一覧を出す


def test_声が起動しないときは待ち直さない():
    with pytest.raises(short.NonRetryable):
        short.VoicevoxVoice(url="http://127.0.0.1:9").wait_ready(0)


def test_一覧の分野名とURLは書式として働かない():
    cand = short.Candidate("s_1", "題", "AI", urls=["http://127.0.0.1/admin"])
    long = short.Candidate("s_2", "長", "AI", urls=["https://example.com/" + "a" * 3000])
    script = {"shorts": [{"genre": "<!channel>", "more": [],
                          "entries": [{"story_id": "s_1", "caption": ""}, {"story_id": "s_2", "caption": ""}]}]}
    (title, blocks), = short.list_messages(script, [cand, long])
    text = blocks[0]["text"]["text"]
    assert "<" not in title and "<" not in text and len(text) < 3000


def test_残した台本も同じ検査を通す():
    def kept(date="2026-12-19", **part):
        row = {"kind": "item", "speech": "あ。", "caption": "あ。", **part}
        return json.dumps({"date": date, "script": json.dumps({"shorts": [{"genre": "AI", "parts": [row]}]})})
    bad = {"act": 'x" onload="alert(1)', "a": {"icon": "ai", "label": ""}, "b": None}
    _, script = short.load_kept(kept(visuals=[bad]))
    assert "onload" not in json.dumps(script)
    for text in (kept(kind='item" x="'), kept(date="../../x")):
        with pytest.raises(ValueError):
            short.load_kept(text)

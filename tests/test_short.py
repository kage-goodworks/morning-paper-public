"""ニュース総まとめ動画（src/short.py）の純粋関数。撮影と音声は PC での試作で確かめる。"""

from __future__ import annotations

import json

import pytest

from src import digest, short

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


def _cand(sid, title="話題", category="AI", excerpt="Geminiの話題の発表", **kw):
    return short.Candidate(story_id=sid, title=title, category=category, excerpt=excerpt, **kw)


def _part(**over):
    return {"headline": "Gemini/話しながら聞く", "emphasis": "Gemini", "speech": "一文目なのだ。二文目なのだ。",
            "caption": "一文目。二文目。", "keys": ["要点1", "要点2"], **over}


def _item(sid, **over):
    return {"story_id": sid, "topic": "Gemini", "facts": ["事実A", ""], "use": "使い道", **_part(**over)}


def test_大きな数字は渡した本文にあるものだけ出す():
    cand = [_cand("s", "39件の脆弱性修正", excerpt="影響は1,200社")]
    assert short.grounded_number("39件", cand) == "39件"
    assert short.grounded_number("1200社", cand) == "1200社"
    assert short.grounded_number("40件", cand) == "" and short.grounded_number("多数", cand) == ""


def _script(cands=None):
    """話題2つの章が1つある台本。"""
    class Llm:
        last_model = "m"

        def complete(self, prompt, purpose):
            return json.dumps({"items": [_item("s_a", mine=True), _item("s_b", score=90, headline="<script>危険/Gemini",
                                                                       number="39件", note="補足の行")]})
    return digest.write_script(Llm(), cands or CANDS, date_str="2026-12-21")


CANDS = [_cand("s_a", image_url="https://img.example/a.jpg"), _cand("s_b", "話題B 39件"), _cand("s_c", "落とされた話題")]


def test_文に分ける():
    assert short.split_sentences("一つ目。二つ目！ 三つ目") == ["一つ目。", "二つ目！", "三つ目"]


class _Voice:
    def __init__(self):
        self.said = []

    def synth(self, text, out):
        self.said.append(text)
        return 0.1 * len(text)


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


def test_要点の語は数が合わなくても文に付ける():
    said = ["最大1848万件が漏れたのだ。", "Claudeも対象なのだ。"]
    assert short.fit_keys(["1848万件"], said, same=False) == ["1848万件", "Claude"]
    assert short.fit_keys(["a", "b"], said, same=True) == ["a", "b"]
    assert short.fit_keys([], ["そうなのだ。"], same=False) == []


def test_長い文は読点で字幕と絵を替える(tmp_path):
    say = "アンカーから新しい充電器が登場し、電池の劣化をしっかり抑えてくれるのだ。"
    assert short.split_shots(say, say, 5.0, [2.2]) == [
        ("アンカーから新しい充電器が登場し、", 0.0), ("電池の劣化をしっかり抑えてくれるのだ。", 2.2)]
    assert short.split_shots(say, say, 3.0, [1.4]) == [(say, 0.0)]                # 短い文は分けない
    assert len(short.split_shots(say, say, 5.0, [0.6])) == 1                     # 一瞬だけの絵を作らない
    look = {"act": "attack", "a": {"icon": "hacker", "label": ""}, "b": {"icon": "server", "label": ""}}
    part = {**short._say({"headline": "充電器/登場", "speech": say}), "kind": "item", "visuals": [look]}
    beats, cues, _, total = short.build_timeline({"parts": [part]}, _Voice(), tmp_path)
    assert [c.text for c in cues] == ["アンカーから新しい充電器が登場し、", "電池の劣化をしっかり抑えてくれるのだ。"]
    html = short.build_html({"genre": "x", "more": []}, beats, cues, date_label="1/1", total=total)
    assert html.count('class="bg ') == 2 and 'class="stage launch"' in html and "stage attack pair" in html


def test_読点の時刻を声の情報から求める():
    mora = {"consonant_length": 0.1, "vowel_length": 0.1}
    query = {"speedScale": 2.0, "pauseLengthScale": 0.5, "prePhonemeLength": 0.2, "accent_phrases": [
        {"moras": [mora] * 4, "pause_mora": {"vowel_length": 0.4}}, {"moras": [mora], "pause_mora": None}]}
    assert short.pause_times(query) == [pytest.approx(0.6)]


def test_字幕は3行に収まる大きさにする():
    assert short.caption_size("短い字幕なのだ。") == 54
    assert short.caption_size("電子マネーサービスのmajicaのサーバーが攻撃を受け、問い合わせ記録に含まれるカード番号などが漏えいしたのだ。") < 54


def test_丸めた数や合計は誤りにしない():
    from src.script_check import wrong_names, wrong_numbers
    source = "1848万件が漏えい。えきねっとで1万3336人分、ロッカーで1694人分。"
    assert wrong_numbers("およそ1,800万件、合わせて1万5000人分以上", source) == []
    assert wrong_numbers("2000万件が漏えい", source) == ["2000万"]
    assert wrong_names("metalの話とMetaの話", "metal") == ["Meta"]
    assert wrong_names("クロードの新機能", "Claudeに追加") == []
    assert wrong_names("ワークロードを移すのだ", "AWSへの移行") == []
    assert wrong_numbers("30億件", "30万件") == ["30億"]


def test_読点の時刻は文ごとに持ち_同時に作る動画と混ざらない(tmp_path):
    class Voice(_Voice):
        pauses = {}

        def synth(self, text, out):
            self.pauses[str(out)] = [2.0]
            self.pauses["別の動画の文"] = [1.5]
            return 5.0

    part = {**short._say({"headline": "x", "speech": "前の半分の文で、後ろの半分の文なのだ。"}), "kind": "item"}
    _, cues, _, _ = short.build_timeline({"parts": [part]}, Voice(), tmp_path)
    assert [c.start for c in cues] == [0.0, 2.0]


def test_場面と字幕の時刻は読み上げの長さで決まる(tmp_path):
    chapter = _script()["shorts"][1]
    voice = _Voice()
    beats, cues, clips, total = short.build_timeline(chapter, voice, tmp_path)
    assert [b.kind for b in beats] == ["next", "item", "item", "next"]
    assert [b.index for b in beats] == [0, 1, 2, 0]
    assert voice.said[1:3] == ["一文目なのだ。", "二文目なのだ。"]          # 読み上げは speech
    assert [(c.text, c.key) for c in cues[1:3]] == [("一文目なのだ。", "要点1"), ("二文目なのだ。", "要点2")]
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))          # 字幕は重ならない
    # 声の無い時間は、文の間と話題の切れ目の決まった長さだけ（試作2の「謎の間」）
    gaps = {round(b.start - a.end, 2) for a, b in zip(cues, cues[1:])}
    assert gaps == {short.GAP_SENTENCE, short.GAP_TOPIC}
    assert clips[0][1] == 0.0 and total == pytest.approx(cues[-1].end + short.TAIL)


def test_HTMLは文字を逃がし_写真と大事な語とクレジットを出す(tmp_path):
    chapter = _script()["shorts"][1]
    chapter["parts"][2]["photo"] = {"src": "data:image/jpeg;base64,AAAA", "credit": "<b>example.com", "wide": 1.8}
    beats, cues, _, total = short.build_timeline(chapter, _Voice(), tmp_path)
    html = short.build_html(chapter, beats, cues, date_label="12/21", total=total, number=2, count=2)
    assert "<script>" not in html and "&lt;</i>" in html
    assert html.count("</em>") >= len("Gemini") and "39件" in html and "補足の行" in html
    assert html.count('class="cap"') == len(cues) and "要点1" in html
    assert "VOICEVOX:ずんだもん" in html and 'lang="ja"' in html and "2/2章" in html
    assert "ほかにも" in html and "落とされた話題" in html
    assert html.count("きみ向け") == 1
    # 写真は CSS に1回だけ入れ、出どころを添える。外へは取りに行けない
    assert html.count("base64,AAAA") == 1 and "写真: &lt;b&gt;example.com" in html
    assert "img-src data:" in html and 'class="stage photo"' in html
    chapter["more"] = []
    assert "このあと" in short.build_html(chapter, beats, cues, date_label="12/21", total=total)


def test_スレッドに全部の話題を元記事のリンクと時刻付きで並べる():
    cands = [_cand("s_a", "A|B <x>", urls=["https://example.com/?a=1&b=2"])] + CANDS[1:]
    script = _script()
    made = {1: {"seconds": 20.0, "starts": {}}, 2: {"seconds": 50.0, "starts": {"s_b": 2.0, "s_a": 45.0}}}
    times = short.timetable(made)
    assert times == ({1: 0.0, 2: 20.0}, {"s_b": 22.0, "s_a": 65.0})
    (title, blocks), = short.list_messages(script, cands, times=times)
    assert title == "0:20 AI"
    body = blocks[0]["text"]["text"]
    assert "`1:05` <https://example.com/?a=1&amp;b=2|A｜B &lt;x&gt;>" in body and "`0:22`" in body
    small = short.list_messages(script, cands, limit=20)
    assert "\n".join(b["text"]["text"] for _, bs in small for b in bs).count("• ") == len(cands)


def test_大事な話題だけを知識ノートの項目にする():
    script = _script()
    script["shorts"][1]["entries"][1].update(score=30, mine=False)
    cands = [_cand("s_a", "t", code="ai", note_paths=["40_Knowledge/News/a"], urls=["https://example.com/a"]),
             _cand("s_b", "t", code="ai")]
    assert [e.story_id for e in short.knowledge_entries(script, cands, date_str="2026-12-18")] == ["s_b"]
    script["shorts"][1]["entries"][1].update(mine=True)          # 自分に関わる話題は、点が低くても残す
    e = short.knowledge_entries(script, cands, date_str="2026-12-18")[1]
    assert (e.topic, e.category, e.facts, e.use) == ("Gemini", "ai", ["事実A"], "使い道")
    assert e.notes == ["40_Knowledge/News/a"] and e.sources == ["https://example.com/a"]
    cands[1].code = "world"                                      # 世の中のニュースは積まない
    assert [e.story_id for e in short.knowledge_entries(script, cands, date_str="d")] == ["s_a"]


def test_その日の台本を残し_同じ台本で作り直せる(tmp_path):
    script = _script()
    short.keep_script(tmp_path, "2026-12-19", script)
    kept = (tmp_path / "state/short.json").read_text(encoding="utf-8")
    date, again = short.load_kept(kept, date_str="2026-12-19")
    assert date == "2026-12-19" and again == script
    assert again["shorts"][1]["parts"][2]["image"] == "https://img.example/a.jpg"      # 写真も取り直せる
    with pytest.raises(ValueError):
        short.load_kept(kept, date_str="2026-12-20")        # 別の日の台本では作らない


def test_台本に渡す本文は_後ろに書かれた価格と結びも含む():
    body = "## 本文\n" + "あ" * 1700 + "。レビューを続けるのだ。\n価格は $41.99 です。" + "い" * 400 + "。結論は買いだ。"
    out = short.video_excerpt(body)
    assert out.startswith("あ" * 1600 + " … ") and "$41.99" in out and out.endswith("結論は買いだ。")
    assert short.video_excerpt("## 本文\n短い本文。") == "短い本文。"
    # 金額の途中で切らない。長い文の後ろの価格も落とさない
    assert "特価は$ 49。" in short.video_excerpt("## 本文\n" + "あ" * 1700 + "。定価は100円、特価は$ 49。" + "い" * 700)
    for body in ("新製品" + "あ" * 1596 + "4980円です。" + "い" * 700, "あ" * 1850 + "価格は4980円です。" + "い" * 700):
        assert "4980円" in short.video_excerpt("## 本文\n" + body)
        assert " 980円" not in short.video_excerpt("## 本文\n" + body)


def test_本文の明日は_記事の日付から数えた日付を添える():
    out = short.video_excerpt("## 本文\n発売は明日。昨日の発表。明日12月23日に再開。明日香さん。説明日は未定。", "2026-12-21T20:00:00+00:00")
    assert out == "発売は明日（12月23日）。昨日（12月21日）の発表。明日12月23日に再開。明日香さん。説明日は未定。"
    assert short.video_excerpt("## 本文\n発売は明日。") == "発売は明日。"

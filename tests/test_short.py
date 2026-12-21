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


def _cand(sid, title="話題", category="AI", excerpt="Geminiの発表", **kw):
    return short.Candidate(story_id=sid, title=title, category=category, excerpt=excerpt, **kw)


def _part(**over):
    return {"headline": "Gemini/話しながら聞く", "emphasis": "Gemini", "speech": "一文目なのだ。二文目なのだ。",
            "caption": "一文目。二文目。", "keys": ["要点1", "要点2"], **over}


def _item(sid, **over):
    return {"story_id": sid, "topic": "Gemini", "facts": ["事実A", ""], "use": "使い道", **_part(**over)}


def _data(sections=None, **over):
    data = {"top": {"story_id": "s_top", "topic": "トップ", "facts": ["事実T"], "use": "",
                    "hook": _part(speech="驚きなのだ。", caption="驚きなのだ。", keys=["驚き"]),
                    "overview": {"points": [
                        {"story_id": s, "text": f"点{s}", "speech": "新しい発表", "caption": "新しい発表"}
                        for s in ("s_top", "s_a", "s_c")]},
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
    alone = short.parse_script(_data([]), CANDS)            # 分野が全滅しても、トップの1本は出す
    assert [s["kind"] for s in alone["shorts"]] == ["top"]
    assert sorted(short.story_ids(alone)) == sorted(c.story_id for c in CANDS)
    for bad in ("台本ではない", _data([], top={}), _data([{"genre": "x", "items": [_item("s_unknown")]}], top={})):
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


# ---- 指示どおりでない台本（2026-12-20 の初回で本当に起きたこと） ----------------

def _news(sid, title, excerpt="", **kw):
    return _cand(sid, title, excerpt=excerpt, **kw)


LIVE = _news("s_live", "OpenAI GPT-Live-1.2 発表", "OpenAIがカメラ映像も見る音声モデルを発表した。", code="ai")
HELIUM = _news("s_he", "Google Gemini Helium 発表", "Googleが高速なモデルを発表した。", code="ai")


def _two(a, b, **over):
    return {"headline": "新モデル/発表", "emphasis": "新モデル", "speech": a + b, "caption": a + b, **over}


def test_別の会社の名前が混ざった冒頭は使わず_書き直しを頼む():
    hook = _part(headline="スマホカメラで見る音声AI/グーグル新モデル", speech="新しい音声AIが登場したのだ。")
    sections = [{"genre": "AI・開発", "hook": hook, "more": [], "items": [
        {"story_id": "s_live", **_two("オープンAIの新作なのだ。", "カメラも見るのだ。")},
        {"story_id": "s_he", **_two("グーグルの新作なのだ。", "とても速いのだ。")}]}]
    problems = []
    script = short.parse_script(_data(sections, top={}), [LIVE, HELIUM], problems)
    parts = script["shorts"][0]["parts"]
    assert parts[0]["headline"] == "新モデル/発表" and "グーグル" not in parts[0]["speech"]
    assert [p["kind"] for p in parts] == ["hook", "item", "item", "next"]
    assert any("Google" in p and "s_live" in p for p in problems)
    # 話題そのものを取り違えた紹介は読み上げず、「ほかにも」へ回す
    sections[0]["items"][1]["speech"] = "アンソロピックの新作なのだ。とても速いのだ。"
    script = short.parse_script(_data(sections, top={}), [LIVE, HELIUM])
    assert [m["story_id"] for m in script["shorts"][0]["more"]] == ["s_he"]


def test_セールは読み上げず_ほかにもへ回す():
    sale = _news("s_sale", "27型モニター セール", code="gadget")
    game = _news("s_game", "Noitaの暗号を解読", code="gadget")
    sections = [{"genre": "ガジェット", "hook": _two("モニターが安いのだ。", ""), "more": [], "items": [
        {"story_id": "s_sale", **_two("安いのだ。", "買いなのだ。")},
        {"story_id": "s_game", **_two("暗号が解けたのだ。", "6年越しなのだ。")}]}]
    short_ = short.parse_script(_data(sections, top={}), [sale, game])["shorts"][0]
    assert [e["story_id"] for e in short_["entries"]] == ["s_game"]
    assert [m["story_id"] for m in short_["more"]] == ["s_sale"]
    assert "安い" not in short_["parts"][0]["speech"]       # 冒頭も、消えたセールの話をしない
    from src import script_check
    assert not script_check.is_sale("セールスフォースが新製品を発表")
    assert not script_check.is_sale("偽クーポンの詐欺に注意")


def test_今日のポイントは動画で話す話題だけにする():
    data = json.loads(_data())
    data["top"]["overview"]["points"][2] = {"story_id": "s_b", "text": "クラウドの進化", "speech": "クラウドの進化"}
    problems = []
    over = short.parse_script(json.dumps(data), CANDS, problems)["shorts"][0]["parts"][1]
    assert over["points"] == ["点s_top", "点s_a", "AIのニュース"]
    assert over["speech"].startswith("今日のポイントは3つなのだ。1つめは、新しい発表なのだ。")
    assert len(short.split_sentences(over["speech"])) == 4
    assert any(p.startswith("overview") for p in problems)


def test_ほかにもは分野の合う動画へ_合わない話題はトップへ入れる():
    cands = CANDS[:2] + [
        _news("s_vc", "セコイア 投資リターン 比較", code="industry", category="業界動向"),
        _news("s_trip", "ホリデー旅行 おすすめガジェット", code="industry", category="業界動向"),
        _news("s_leak", "インプレス 不正アクセス 会員情報漏洩", code="career", category="学習・キャリア")]
    sections = [{"genre": "セキュリティ", "hook": _part(), "items": [_item("s_a")],
                 "more": ["s_vc", "s_trip"]},
                {"genre": "ガジェット・暮らし", "hook": _part(), "items": [], "more": []}]
    shorts = short.parse_script(_data(sections), cands)["shorts"]
    assert [m["story_id"] for m in shorts[1]["more"]] == ["s_leak"]
    assert {m["story_id"] for m in shorts[0]["more"]} == {"s_vc", "s_trip"}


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


class _Writer:
    last_model = "m"

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def complete(self, prompt, purpose):
        self.asked.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_指示どおりでない台本は書き直させ_一番ましなものを使う():
    bad = json.loads(_data())
    bad["top"]["beats"] = bad["top"]["beats"][:1]
    bad = json.dumps(bad)
    llm = _Writer(bad, _data(), bad)
    script = short.write_script(llm, CANDS, date_str="2026-12-20")
    assert len(llm.asked) == 1 + short.MAX_REWRITES                # 回数の上限
    assert "top の beats: 1場面しか無い" in llm.asked[1] and "前回の台本" in llm.asked[1]
    assert sum(p["kind"] == "item" for p in script["shorts"][0]["parts"]) == 3 and script["model"] == "m"
    # 書き直しに失敗しても、1回目の台本で動画を作る
    assert short.write_script(_Writer(bad, RuntimeError("混雑")), CANDS, date_str="2026-12-20")["shorts"]
    with pytest.raises(RuntimeError):
        short.write_script(_Writer(RuntimeError("混雑")), CANDS, date_str="2026-12-20")


def test_丸めた数や合計は誤りにしない():
    from src.script_check import wrong_names, wrong_numbers
    source = "1848万件が漏えい。えきねっとで1万3336人分、ロッカーで1694人分。"
    assert wrong_numbers("およそ1,800万件、合わせて1万5000人分以上", source) == []
    assert wrong_numbers("2000万件が漏えい", source) == ["2000万"]
    assert wrong_names("metalの話とMetaの話", "metal") == ["Meta"]
    assert wrong_names("クロードの新機能", "Claudeに追加") == []
    assert wrong_names("ワークロードを移すのだ", "AWSへの移行") == []
    assert wrong_numbers("30億件", "30万件") == ["30億"]


def test_型の違う台本でも_使える部分は残す():
    data = json.loads(_data())
    data["top"]["overview"] = {"points": 3}
    data["sections"][0]["more"] = 1
    data["sections"].append({"genre": "x", "items": True})
    script = short.parse_script(json.dumps(data), CANDS)
    assert [s["genre"] for s in script["shorts"]] == ["今日のトップ", "AI", "開発"]
    data["top"]["beats"] = 5
    assert short.parse_script(json.dumps(data), CANDS)["shorts"][0]["kind"] == "genre"


def test_要点の語に別の会社が出たら使わない():
    item = {"story_id": "s_live", **_two("オープンAIの新作なのだ。", "カメラも見るのだ。", keys=["Google", "カメラ"])}
    other = {"story_id": "s_he", **_two("グーグルの新作なのだ。", "とても速いのだ。")}
    script = short.parse_script(_data([{"genre": "AI", "hook": {}, "items": [item, other]}], top={}), [LIVE, HELIUM])
    assert [e["story_id"] for e in script["shorts"][0]["entries"]] == ["s_he"]


def test_書き直しで話題が消えた台本は選ばず_時間が無ければ頼まない():
    import time
    good = json.loads(_data())
    good["top"]["beats"][0]["speech"] = "とても長い文なのだ" * 6 + "。二文目なのだ。"
    poor = json.loads(_data())
    poor["top"]["hook"] = {}
    poor["sections"] = poor["sections"][:1]
    llm = _Writer(json.dumps(good), json.dumps(poor), json.dumps(poor))
    script = short.write_script(llm, CANDS, date_str="2026-12-20")
    assert script["shorts"][0]["kind"] == "top" and len(script["shorts"]) == 3
    llm = _Writer(json.dumps(good))
    assert short.write_script(llm, CANDS, date_str="2026-12-20", until=time.monotonic() - 1)["shorts"]
    assert len(llm.asked) == 1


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

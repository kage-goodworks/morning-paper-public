"""まとめ動画の台本（src/digest.py）と写真（src/photos.py）。"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time

import pytest

from src import digest, organize, photos, script_check, short
from src.clients.real import http
from src.models import Article
from src.retry import NonRetryable


def _cand(sid, title="話題", code="ai", excerpt="Geminiの話題の発表", **kw):
    return short.Candidate(story_id=sid, title=title, category=code, code=code, excerpt=excerpt, **kw)


def _item(sid, **over):
    return {"story_id": sid, "size": "normal", "score": 60, "mine": False,
            "headline": "Gemini/話しながら聞く", "emphasis": "Gemini",
            "speech": "一文目なのだ。二文目なのだ。", "caption": "一文目。二文目。",
            "keys": ["要点1", "要点2"], "point": {"speech": "ジェミニの発表", "caption": "Geminiの発表"},
            "topic": "Gemini", "facts": ["事実A", ""], "use": "使い道", **over}


def _raw(*items, skip=()):
    return json.dumps({"items": list(items), "skip": list(skip)}, ensure_ascii=False)


class _Writer:
    """章ごとに決まった返事を順に返す。頼まれた文も残す。"""
    last_model = "m"

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def complete(self, prompt, purpose):
        self.asked.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class _All:
    """渡された話題を全部書く。"""
    last_model = "m"

    def complete(self, prompt, purpose):
        import re
        return _raw(*(_item(s) for s in re.findall(r"^(s_\w+) \[", prompt, re.M)))


# ---- 章分け ------------------------------------------------------------------

def test_世の中から始め_全部の話題を章に分ける():
    cands = [_cand(f"s_a{i}") for i in range(16)] + [
        _cand("s_w", "人権侵害と認定", code="world"), _cand("s_h", "脆弱性を突く新作ゲーム", code="hobby"),
        _cand("s_s", "不正アクセスで会員情報漏えい", code="industry"), _cand("s_c", "年収の調査", code="career")]
    batches = digest.plan(cands)
    assert [g for g, _ in batches] == ["世の中", "AI", "AI", "セキュリティ", "IT業界・仕事", "ゲーム・アニメ・3D"]
    assert [len(rows) for g, rows in batches if g == "AI"] == [8, 8]       # 端数の1件だけにしない
    assert sorted(c.story_id for _, rows in batches for c in rows) == sorted(c.story_id for c in cands)


def test_指示文に話題と読み手の像を渡す():
    prompt = digest.build_prompt("AI", [_cand("s_1", "題名")], date_str="2026-12-21", profile="趣味はゲーム")
    assert "s_1 [ai] 題名" in prompt and "趣味はゲーム" in prompt and "ずんだもん" in prompt
    assert "ふざけず" in prompt                    # 事件や訃報もこの声で読む


# ---- 検査 --------------------------------------------------------------------

def test_一覧に無い話題と_別の会社の話と_セールは使わない():
    cands = [_cand("s_1"), _cand("s_2", "OpenAIの新作", excerpt=""), _cand("s_3", "27型モニター セール")]
    problems = []
    out = digest.parse_items("はい\n" + _raw(
        _item("s_1"), _item("s_1"), _item("s_x"), _item("s_3"),
        _item("s_2", speech="グーグルの新作なのだ。速いのだ。", caption="Googleの新作なのだ。速いのだ。")), cands, problems)
    assert [p["story_id"] for p in out] == ["s_1"]
    assert any("Google" in p and "s_2" in p for p in problems)
    assert any("items に無い話題" in p and "s_2" in p and "s_3" not in p for p in problems)
    for bad in ("台本ではない", _raw(), _raw(_item("s_x")), '{"items": 3}'):
        with pytest.raises(ValueError):
            digest.parse_items(bad, cands)


def test_大きさに合わない長さを見つけ_長すぎる分は文の切れ目で止める():
    problems = []
    long = "とても長い文なのだ" * 6 + "。二文目なのだ。"
    out = digest.parse_items(_raw(
        _item("s_1", size="big"), _item("s_2", speech=long, caption=long),
        _item("s_3", size="small", speech="あ。い。う。え。", caption="あ。い。う。え。", keys=["a", "b", "c", "d"]),
        _item("s_4", size="?", score="高い", number="99件")), [_cand(f"s_{i}") for i in range(1, 5)], problems)
    assert any(p.startswith("s_1: big") for p in problems) and any("s_2" in p and "40字" in p for p in problems)
    assert out[2]["speech"] == "あ。い。" == out[2]["caption"] and out[2]["keys"] == ["a", "b"]
    assert (out[3]["size"], out[3]["score"], out[3]["number"]) == ("normal", 50.0, "")   # 本文に無い数字は出さない


def test_1件の型違いで_ほかの話題を失わない():
    cands = [_cand(f"s_{i}") for i in range(4)]
    out = digest.parse_items(_raw(
        _item("s_0", size=["big"]), _item("s_1", visuals=[{"act": ["x"], "a": {"icon": {}, "label": []}, "b": 3}]),
        _item("s_2", score="高い", keys={"a": 1}), _item("s_3")), cands)
    assert [p["story_id"] for p in out] == ["s_0", "s_1", "s_2", "s_3"]
    # 知識ノートへ渡す点も、直した値にする（投稿のあとに朝の処理が落ちた）
    assert out[2]["entry"]["score"] == 50.0


def test_重なった組は1つにまとめる():
    class Groups:
        def complete(self, prompt, purpose):
            return json.dumps({"same": [["a", "b"], ["b", "c"], ["d", "zz"], list("efghij")]})
    items = [{"story_id": x, "headline": x, "caption": x} for x in "abcdefghij"]
    assert digest.same_events(Groups(), items) == [["a", "b", "c"]]


def test_導入だけの話は書き直させ_商品の価格は必ず言わせる():
    cands = [_cand("s_1", "Geminiの新版", excerpt="Geminiの新版の話題。速度が2倍になった"),
             _cand("s_2", "ドックの話題", code="gadget", excerpt="Geminiの話題。価格は4,580円"),
             _cand("s_3", "予算の話題", code="world", excerpt="Geminiの話題。150兆円規模")]
    problems = []
    digest.parse_items(_raw(
        _item("s_1", speech="ジェミニの新版を発表したのだ。解説記事なのだ。", caption="Geminiの新版を発表したのだ。解説記事なのだ。"),
        _item("s_2"), _item("s_3")), cands, problems)
    assert any(p.startswith("s_1:") and "中身が無い" in p for p in problems)
    assert any(p.startswith("s_2:") and "4,580円" in p for p in problems)
    assert not any(p.startswith("s_3:") for p in problems)          # 世の中の金額までは求めない
    problems = []
    digest.parse_items(_raw(_item("s_2", number="4,580円")), cands[1:2], problems)
    assert any("4,580円" in p for p in problems)              # 画面だけでは足りない。読み上げでも言う
    problems = []
    digest.parse_items(_raw(_item("s_2", number="999円", speech="ドックは4,580円なのだ。持ち運べるのだ。",
                                  caption="ドックは4,580円。持ち運べる。")), cands[1:2], problems)
    assert any("4,580円" in p for p in problems)              # 本文に無い価格は画面から消えるので、言い直させる
    problems = []
    digest.parse_items(_raw(_item("s_2", number="4,580円", speech="ドックは4,580円なのだ。持ち運べるのだ。",
                                  caption="ドックは4,580円。持ち運べる。")), cands[1:2], problems)
    assert not problems
    assert script_check.prices("$19.99 と 1万円、12,800円") == ["$19.99", "1万円", "12,800円"]


def test_価格は本文と同じ金額でないと通さない_数字のある文は中身がある():
    assert script_check.same_price("4580円", "重さ250g、価格4,580円")
    assert not script_check.same_price("250円", "重さ250g、価格4,580円")
    assert not script_check.only_news(["新型を4,580円で発売した。", "無料修理を開始した。"])


def test_動くWebPで1コマ目が絵の一部だけなら使わない():
    import struct
    def chunk(n, d):
        return n + struct.pack("<I", len(d)) + d + (b"\0" if len(d) & 1 else b"")
    vp8x = chunk(b"VP8X", bytes([0x02, 0, 0, 0]) + (99).to_bytes(3, "little") + (99).to_bytes(3, "little"))
    def anim(x, w):
        head = x.to_bytes(3, "little") + bytes(3) + (w - 1).to_bytes(3, "little") + (w - 1).to_bytes(3, "little") + bytes(4)
        body = vp8x + chunk(b"ANMF", head + chunk(b"VP8L", b"\x2f" + bytes(9)))
        return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body
    assert photos.still_webp(anim(0, 100))[12:16] == b"VP8L"
    assert photos.still_webp(anim(0, 50)) == b""
    assert photos.still_webp(anim(10, 100)) == b""


def test_書けなかったまとまりは_半分ずつ頼み直す():
    import re

    class Flaky(_All):
        def __init__(self):
            self.sizes = []

        def complete(self, prompt, purpose):
            ids = re.findall(r"^(s_\w+) \[", prompt, re.M)
            self.sizes.append(len(ids))
            if len(ids) > 3:
                raise ValueError("長い返事が崩れた")
            return super().complete(prompt, purpose)

    llm = Flaky()
    script = digest.write_script(llm, [_cand(f"s_{i}") for i in range(6)], date_str="2026-12-22")
    assert sorted(e["story_id"] for s in script["shorts"] for e in s["entries"]) == [f"s_{i}" for i in range(6)]
    assert sorted(llm.sizes) == [0, 3, 3, 6] and not script["problems"]


def test_書き直しで消えた話題は前の台本の分を使い_書き直しは決めた回数まで():
    cands = [_cand("s_1"), _cand("s_2")]
    llm = _Writer(_raw(_item("s_1", size="big"), _item("s_2")), _raw(_item("s_1", headline="直した/見出し")))
    out = digest.write_batch(llm, "AI", cands, date_str="2026-12-21")
    assert {p["story_id"]: p["headline"] for p in out["items"]} == {
        "s_1": "直した/見出し", "s_2": "Gemini/話しながら聞く"}
    assert len(llm.asked) == 1 + digest.MAX_REWRITES and "前回の台本" in llm.asked[1]
    # 時間が無ければ書き直しを頼まない
    llm = _Writer(_raw(_item("s_1", size="big")))
    assert len(digest.write_batch(llm, "AI", cands, date_str="d", until=time.monotonic() - 1)["items"]) == 1


# ---- 組み立て ----------------------------------------------------------------

def test_1本の台本に組み_どの話題も必ず1回だけ出す():
    cands = [_cand("s_w", code="world"), _cand("s_a"), _cand("s_b"), _cand("s_sale", "モニター セール", code="gadget")]
    script = digest.write_script(_All(), cands, date_str="2026-12-21")
    shorts = script["shorts"]
    assert [s["genre"] for s in shorts] == ["今日のポイント", "世の中", "AI"]
    assert [p["kind"] for p in shorts[0]["parts"]] == ["hook", "overview"]
    assert shorts[0]["parts"][0]["speech"] == "12月21日のニュースを、3件まとめてお届けするのだ。"
    assert [s["parts"][0]["speech"] for s in shorts[1:]] == ["まずは、世の中のニュースなのだ。", "最後は、AIのニュースなのだ。"]
    assert shorts[-1]["parts"][-1]["speech"] == "今日のニュースは以上なのだ。"
    assert sorted(short.story_ids(script)) == sorted(c.story_id for c in cands)
    assert [m["story_id"] for s in shorts for m in s["more"]] == ["s_sale"]       # 章の無い話題も見出しは出す
    assert script["model"] == "m"


def test_一部の章が書けなくても_残りで作る():
    class Half(_All):
        def complete(self, prompt, purpose):
            if "「AI」" in prompt:
                raise RuntimeError("混雑")
            return super().complete(prompt, purpose)

    cands = [_cand("s_a"), _cand("s_w", code="world")]
    script = digest.write_script(Half(), cands, date_str="2026-12-21")
    assert [s["genre"] for s in script["shorts"]] == ["今日のポイント", "世の中"]
    assert [m["story_id"] for m in script["shorts"][1]["more"]] == ["s_a"]
    assert any("AI" in p for p in script["problems"])
    with pytest.raises(NonRetryable):        # 全部書けなければ従来の一覧。外側でも全部を頼み直さない
        digest.write_script(Half(), cands[:1], date_str="2026-12-21")


def test_本文が無い話題と_別の記事の本文が付いた話題は_見出しだけにする():
    cands = [_cand("s_ok", "マイナポータルで障害", excerpt="マイナポータルの一部が止まった。Gemini"),
             _cand("s_wrong", "トンネル火災で39人搬送", code="world", excerpt="【速報】現場にもう1人の隊員 陸上幕僚長"),
             _cand("s_none", "https://example.com/a.pdf", excerpt="")]
    script = digest.write_script(_All(), cands, date_str="2026-12-21")
    assert [e["story_id"] for s in script["shorts"] for e in s["entries"]] == ["s_ok"]
    assert sorted(m["story_id"] for s in script["shorts"] for m in s["more"]) == ["s_none", "s_wrong"]
    with pytest.raises(NonRetryable):                   # 頼み直しても本文は増えない
        digest.write_script(_All(), cands[1:], date_str="2026-12-21")
    # 英語の記事は、元の題名とも突き合わせる
    assert script_check.has_own_body("無料版 Bun 1.5 released", "The new Bun release")


def test_一般ニュースのAIの製品の話は_AIの章で話す():
    assert script_check.topic_kind("Claude新モデルに利用制限 批判", "world") == "ai"
    assert script_check.topic_kind("27年度予算案 150兆円超 調整", "world") == "world"
    assert script_check.topic_kind("人権侵害の調査", "world") == "world"


def test_英語の語尾が違っても_同じ話の本文とみなす():
    assert script_check.has_own_body("So Your Agent Is Testing Its Own Assumptions",
                                     "Teams now let agents run tests on their code")
    assert script_check.has_own_body("Best Games of the year", "This game is fun")
    assert script_check.only_news(["新製品を発表した。", "詳細を公開した。"])
    assert not script_check.only_news(["新製品を発表したのだ。", "価格は4,580円なのだ。"])
    assert not script_check.has_own_body("トンネル火災 39人搬送", "陸上自衛隊の隊員が訓練中に死亡した")
    assert not script_check.has_own_body("トンネル火災", "   ")


def test_Yahooのまとめページは_記事ページの本文を使う():
    from src.clients.parsers import article_html
    page = ('<meta name="description" content="山口県のトンネルで火災。39人を搬送"/>'
            '<a href="https://news.yahoo.co.jp/articles/' + "a" * 40 + '">記事全文を読む</a>'
            '<div>【速報】陸上幕僚長が会見</div>')
    assert article_html.pickup_article("https://news.yahoo.co.jp/pickup/6607109?source=rss", page) \
        == "https://news.yahoo.co.jp/articles/" + "a" * 40
    assert article_html.pickup_article("https://www.nhk.or.jp/x", page) == ""
    assert article_html.meta_description(page) == "山口県のトンネルで火災。39人を搬送"


def test_動くWebPは_動く形式として読む():
    head = b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00"
    assert photos.kind_of(head + b"\x12" + b"\x00" * 20) == "webp_anim"
    assert photos.kind_of(head + b"\x10" + b"\x00" * 20) == "webp_pipe"
    assert photos.kind_of(b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 20) == "webp_pipe"
    assert photos.kind_of(head[:18]) == "webp_pipe"          # 途中で切れた画像で落ちない
    assert photos.still_webp(head + b"\x12") == b""


def test_動くWebPは_1コマ目を止まった絵にして使う(tmp_path):
    """本番の ffmpeg（動く WebP を読めない版）でも使えるよう、1コマ目を組み直す。"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg が無い")
    made = subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:r=2:d=1",
                           "-c:v", "libwebp_anim", "-loop", "0", "-f", "webp", "pipe:1"], capture_output=True)
    if made.returncode or not made.stdout:
        pytest.skip("動く WebP を作れない ffmpeg")
    raw = made.stdout
    assert photos.kind_of(raw) == "webp_anim"
    still = photos.still_webp(raw)
    assert photos.kind_of(still) == "webp_pipe"
    # 止まった WebP の読み方だけで読める（本番の ffmpeg と同じ条件）
    done = subprocess.run([ffmpeg, "-v", "error", "-f", "webp_pipe", "-i", "pipe:0", "-frames:v", "1",
                           "-f", "mjpeg", "pipe:1"], input=still, capture_output=True)
    assert photos.jpeg_size(done.stdout) == (640, 360)
    assert photos.shrink(raw)[1:] == (640, 360)


def test_章をまたいだ同じ出来事は_詳しい方だけを話す():
    class Same(_All):
        def complete(self, prompt, purpose):
            if "同じ出来事・同じ発表" in prompt:
                return json.dumps({"same": [["s_a", "s_g", "s_x"], ["s_w"], "s_b", [["s_b"], "s_a"]]})
            reply = json.loads(super().complete(prompt, purpose))
            for item in reply["items"]:
                if item["story_id"] == "s_g":
                    item["speech"] = item["caption"] = "一文目なのだ。二文目はもっと詳しいのだ。"
            return json.dumps(reply)

    cands = [_cand("s_a"), _cand("s_b"), _cand("s_g", code="gadget"), _cand("s_w", code="world")]
    script = digest.write_script(Same(), cands, date_str="2026-12-21")
    assert [m["story_id"] for s in script["shorts"] for m in s["more"]] == ["s_a"]
    assert sorted(short.story_ids(script)) == ["s_a", "s_b", "s_g", "s_w"] and not script["problems"]


def test_長すぎる日は大事な話題から残す():
    items = [{"story_id": str(i), "score": i, "speech": "あ" * 70} for i in range(10)]     # 1件10秒ほど
    assert [p["story_id"] for p in digest.trim(items, 35)] == ["7", "8", "9"]
    items.append({"story_id": "短い", "score": 0, "speech": "短い"})       # 空きに入る短い話題は残す
    assert digest.trim(items, 35)[-1]["story_id"] == "短い"


def test_今日のポイントは_世の中と自分向けを1つずつ入れる():
    def part(sid, score, mine=False):
        return {"story_id": sid, "score": score, "mine": mine, "point": {"speech": sid, "caption": sid}}
    chapters = [{"genre": "世の中", "parts": [part("w1", 90), part("w2", 80)]},
                {"genre": "AI", "parts": [part("a1", 70), part("a2", 40, mine=True), {"story_id": "x", "point": {}}]}]
    assert [p["story_id"] for p in digest.pick_points(chapters)] == ["w1", "a2", "w2"]


# ---- 写真 --------------------------------------------------------------------

@pytest.fixture(scope="module")
def picture():
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg が無い")

    def make(size, codec):
        return subprocess.run([ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", f"color=red:s={size}",
                               "-frames:v", "1", "-c:v", codec, "-f", "image2pipe", "-"],
                              capture_output=True, check=True).stdout
    return make


def test_写真は大きさをそろえて作り直し_小さい印や別の形式は使わない(picture):
    raw, width, height = photos.shrink(picture("2000x1000", "png"))
    assert raw.startswith(b"\xff\xd8\xff") and (width, height) == (1080, 540)
    assert photos.shrink(picture("120x120", "png")) is None
    assert photos.shrink(picture("8000x6000", "png")) is None        # 小さなファイルが巨大に膨らむ画像
    for bad in (b"<svg onload=alert(1)>", b"GIF89a", b"", b"\xff\xd8\xffbroken"):
        assert photos.shrink(bad) is None


def test_ロゴや図は_ふちの色で見分けて切らずに出す(picture):
    assert photos.plain_edge(photos.shrink(picture("800x450", "png"))[0]).startswith("#f")     # 赤1色
    noisy = subprocess.run([shutil.which("ffmpeg"), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=800x450",
                            "-frames:v", "1", "-c:v", "mjpeg", "-f", "image2pipe", "-"],
                           capture_output=True, check=True).stdout
    assert photos.plain_edge(noisy) == "" == photos.plain_edge(b"x")
    html = short.photo_html("ph1", {"wide": 1.9, "credit": "a", "edge": "#ffffff"}, 0, 0, 1)
    assert "contain;background-color:#ffffff" in html and "whole" in html
    assert "cover" in short.photo_html("ph1", {"wide": 1.9, "credit": "a", "edge": ""}, 0, 0, 1)


def test_話す話題の写真だけを集め_同じ画像はサイトの印とみなす(picture):
    raw = picture("800x450", "mjpeg")
    cands = [_cand(f"s_{i}", urls=[f"https://www.example.com/{i}"]) for i in range(5)]
    parts = [{"story_id": "s_0", "image": "https://img/0"}, {"story_id": "s_1", "image": "https://img/logo"},
             {"story_id": "s_2", "image": "https://img/logo"}, {"story_id": "s_3", "image": ""},
             {"story_id": "s_4", "image": "https://img/broken"}, {"kind": "hook"}]
    script = {"shorts": [{"parts": parts}]}
    asked = []

    def fetch(url):
        asked.append(url)
        if "broken" in url:
            raise OSError
        return raw

    page = '<meta property="og:image" content="https://www.example.com/top.jpg">'
    found = photos.collect(script, cands, until=time.monotonic() + 60, fetch=fetch, fetch_text=lambda u: page)
    assert set(found) == {"s_0", "s_3"} and "https://www.example.com/top.jpg" in asked
    assert found["s_0"]["credit"] == "example.com" and found["s_0"]["wide"] == 1.78
    photos.attach(script, found)
    assert parts[0]["photo"]["src"].startswith("data:image/jpeg;base64,") and "photo" not in parts[1]
    assert photos.collect(script, cands, until=time.monotonic() - 1, fetch=fetch, fetch_text=lambda u: page) == {}


def test_止まった通信を待たずに_取れた写真だけで進む(picture):
    raw, gate = picture("800x450", "mjpeg"), threading.Event()
    script = {"shorts": [{"parts": [{"story_id": s, "image": f"https://img/{s}"} for s in ("s_ok", "s_stuck")]}]}

    def fetch(url):
        if "stuck" in url:
            gate.wait(20)
        return raw

    began = time.monotonic()
    found = photos.collect(script, [], until=began + 3, fetch=fetch, fetch_text=lambda u: "")
    gate.set()
    assert set(found) == {"s_ok"} and time.monotonic() - began < 8


def test_写真の行き先が内部のアドレスなら取りに行かない(monkeypatch):
    class Sock:
        def __init__(self, ip):
            self.ip, self.closed = ip, False

        def getpeername(self):
            return (self.ip, 443)

        def close(self):
            self.closed = True

    http._check_peer(Sock("8.8.8.8"))
    inside = Sock("10.0.0.5")                       # 検査のあとで内部のアドレスに変わった
    with pytest.raises(http.FetchError):
        http._check_peer(inside)
    assert inside.closed
    monkeypatch.setattr(http.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 443))])
    for url in ("http://127.0.0.1:50021/version", "https://evil.example/a.jpg", "file:///etc/passwd"):
        with pytest.raises(http.FetchError):
            http.fetch_image(url)
    with pytest.raises(http.FetchError):
        http._CheckedRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example/a.jpg")


# ---- 集める ------------------------------------------------------------------

def test_件数の多い情報源は新しい順に決めた数だけ使う():
    rows = [Article(id="", url=f"https://e.com/{s}{i}", title=f"{s}{i}", source=s, category="hobby",
                    published_at=f"2026-12-21T0{i}:00:00+09:00") for s in "ab" for i in range(4)]
    assert [a.title for a in organize.cap_sources(rows, {"a": 2})] == ["a2", "a3", "b0", "b1", "b2", "b3"]


def test_世の中のニュースは見出しの語で移さない():
    art = Article(id="", url="https://e.com/", title="内閣の人事", source="x", category="world", published_at="")
    assert organize.categorize(art, {"industry": ["人事"]}) == "industry"
    assert organize.categorize(art, {"industry": ["人事"]}, fixed=["world"]) == "world"
    assert script_check.topic_kind("不正アクセス", "world") == "world"

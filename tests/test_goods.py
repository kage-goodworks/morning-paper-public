"""おすすめ商品のまとめと、元の値段・今の値段（2026-12-24 の要望）。"""

import json
from types import SimpleNamespace

import pytest

from src import digest, extract, interest, script_check, short
from src.clients.parsers import feed, youtube_api

BODY = ("チャンネル: ある人\n商品: 充電器 A100 ／ 7,490円 ／ 9,990円 ／ 小さい\n"
        "商品: イヤホン B20 ／ 12,800円 ／ 不明 ／ 軽い\n商品: ケーブル C3 ／ 不明 ／ 不明 ／ 丈夫\n"
        "毎日使うなら充電器がいちばんの推しで、弱い点は熱くなること。")


def cand(body=BODY, code="gadget", url="https://www.youtube.com/watch?v=x", title="買ってよかった充電器とイヤホン"):
    return short.Candidate(story_id="s_1", title=title, category="ガジェット", code=code, article_titles=[title],
                           urls=[url], excerpt=body)


def item(**extra):
    return json.dumps({"items": [{
        "story_id": "s_1", "size": "normal", "score": 80, "headline": "買ってよかった/充電器", "emphasis": "充電器",
        "number": "7,490円", "was": "9,990円",
        "speech": "ある人の一番の推しは充電器なのだ。9,990円が、今は7,490円なのだ。",
        "caption": "ある人の一番の推しは充電器なのだ。9,990円が、今は7,490円なのだ。",
        "topic": "充電器", "facts": ["小さい"], **extra}], "skip": []}, ensure_ascii=False)


@pytest.mark.parametrize("now, was, out", [
    ("7,490円", "9,990円", ("7,490円", "9,990円")),
    ("7490円（税込）", "9,990円", ("7490円", "9,990円")),
    ("7,490円", "12,800円", ("7,490円", "")),         # 別の商品の値段
    ("9,990円", "7,490円", ("9,990円", "")),          # 元の値段の方が安い
    ("7,490円", "15,000円", ("7,490円", "")),         # 元の文に無い
    ("5,000円", "9,990円", ("", "")), ("", "", ("", "")), (None, None, ("", ""))])
def test_price_pair(now, was, out):
    assert script_check.price_pair(now, was, BODY) == out


def test_goods_are_kept_only_when_written_in_the_source():
    goods = [{"name": "充電器 A100", "price": "7,490円", "was": "9,990円"},
             {"name": "イヤホン B20", "price": "12,800円", "was": "不明"},
             {"name": "ケーブル C3", "price": "980円"}, {"name": "まったく別のカメラ"}, "壊れた"]
    part = digest.parse_items(item(products=goods), [cand()])[0]
    assert part["products"] == [{"name": "充電器 A100", "price": "7,490円", "was": "9,990円"},
                                {"name": "イヤホン B20", "price": "12,800円", "was": ""},
                                {"name": "ケーブル C3", "price": "", "was": ""}]
    assert digest.parse_items(item(products=goods[:1]), [cand()])[0]["products"] == []
    assert digest.parse_items(item(products="壊れた"), [cand()])[0]["products"] == []


def test_original_price_is_asked_and_spoken():
    problems = []
    digest.parse_items(item(was=""), [cand(BODY + "通常価格9,990円から値下げ中。")], problems)
    assert any("元の値段と今の値段" in p for p in problems)
    problems = []
    digest.parse_items(item(speech="充電器は7,490円なのだ。小さくて便利なのだ。", caption=""), [cand()], problems)
    assert any("元の値段（9,990円）" in p for p in problems)
    problems = []
    part = digest.parse_items(item(), [cand()], problems)[0]
    assert (part["number"], part["was"]) == ("7,490円", "9,990円")
    assert not any("値段" in p for p in problems)


def test_prices_and_goods_reach_the_screen_and_the_thread():
    goods = [{"name": "充電器 A100", "price": "7,490円", "was": "9,990円"}, {"name": "ケーブル <C3>", "price": "", "was": ""}]
    html = short.goods_html(goods, 0.5)
    assert "<s>9,990円</s><em>7,490円</em>" in html and "&lt;C3&gt;" in html
    script = {"shorts": [{"genre": "ガジェット", "more": [], "entries": [
        {"story_id": "s_1", "caption": "x", "price": "7,490円", "was": "9,990円", "products": goods}]}]}
    text = short.list_messages(script, [cand()])[0][1][0]["text"]["text"]
    assert "（9,990円 → 7,490円）" in text and "ケーブル &lt;C3&gt;　値段は不明" in text


def test_software_news_leaves_the_gadget_chapter():
    url = "https://forest.watch.impress.co.jp/docs/news/1.html"
    assert digest.chapter_of(cand(url=url, title="ある開発ツールの新版")) == "dev"
    assert digest.chapter_of(cand(url=url, title="ChatGPT の新しいアプリ")) == "ai"
    assert digest.chapter_of(cand()) == "life"


def test_video_description_is_kept():
    row = youtube_api.parse_playlist_items({"items": [{"snippet": {
        "title": "t", "resourceId": {"videoId": "v"}, "channelTitle": "ある人",
        "description": "充電器 A100\nhttps://link.example/1\n\nおわり"}}]}, source_id="yt", default_category="gadget")[0]
    assert row.summary == "チャンネル: ある人\n充電器 A100\nおわり"
    xml = ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015" '
           'xmlns:media="http://search.yahoo.com/mrss/"><entry><yt:videoId>v</yt:videoId><title>t</title>'
           '<link rel="alternate" href="https://www.youtube.com/watch?v=v"/><author><name>ある人</name></author>'
           "<media:group><media:description>充電器 A100</media:description></media:group></entry></feed>").encode()
    assert feed.parse(xml, "yt", "gadget")[0].summary == "チャンネル: ある人\n充電器 A100"


@pytest.mark.parametrize("answer, by", [("商品: A ／ 980円", "gemini_youtube"), ("", "youtube_description")])
def test_video_without_a_summary_uses_the_description(article, answer, by):
    row = article(url="https://www.youtube.com/watch?v=v", title="t", summary="チャンネル: ある人\n" + "充電器の紹介" * 40)
    asked = []
    llm = SimpleNamespace(complete=lambda prompt, purpose: asked.append(prompt) or answer)
    run = SimpleNamespace(clients=SimpleNamespace(llms={"gemini": llm}, extractors=[]), guarded=lambda fn, **kw: fn())
    done = extract.extract_one(run, row)
    assert done.extracted_by == by and done.body_md.startswith("チャンネル: ある人")
    assert "説明欄" in asked[0] and asked[0].startswith("URL: https://www.youtube.com/watch?v=v\n")


def test_videos_are_marked_for_the_picker(article):
    assert interest._shown(article(url="https://www.youtube.com/watch?v=v", title="t")) == "t（YouTube 動画）"
    assert interest._shown(article(title="t")) == "t"


@pytest.mark.parametrize("source, now, was, out", [
    ("モニターA は29,800円だ。上位のモニターB は49,800円だ。", "29,800円", "49,800円", ("29,800円", "")),
    ("9,990円の充電器が2,000円オフのクーポン", "2,000円", "9,990円", ("", "")),
    ("通常税込9,990円のところ、25％オフの税込7,490円", "7,490円", "9,990円", ("7,490円", "9,990円")),
    ("過去価格1,199円から11%オフ（129円引き）の1,070円", "1,070円", "1,199円", ("1,070円", "1,199円")),
    ("now $79, down from $99", "$79", "$99", ("$79", "$99")),
    ("9,990円（税込）→7,490円", "7,490円", "9,990円", ("7,490円", "9,990円")),
    ("通常1,980円のゲームが無料", "無料", "1,980円", ("無料", "1,980円"))])
def test_original_price_needs_a_reason(source, now, was, out):
    assert script_check.price_pair(now, was, source) == out


def test_price_of_another_product_is_not_used():
    assert script_check.price_near("充電器 A100", "12,800円", "", BODY) == ("", "")
    assert script_check.price_near("充電器 A100", "7,490円", "9,990円", " ".join(BODY.split())) == ("7,490円", "9,990円")
    text = "キーボードX は12,000円。マウスY は4,000円。"
    assert script_check.price_near("キーボードX", "4,000円", "", text) == ("", "")
    assert script_check.price_near("マウスY", "4,000円", "", text) == ("4,000円", "")


def test_unproven_original_price_is_sent_back():
    body = "モニターA は29,800円だ。上位のモニターB は49,800円だ。"
    problems = []
    part = digest.parse_items(item(number="29,800円", was="49,800円", speech="49,800円が、29,800円なのだ。買いやすいのだ。",
                                   caption=""), [cand(body, title="モニターA の新型")], problems)[0]
    assert part["was"] == "" and any("確かめられない" in p for p in problems)


def test_free_is_a_price():
    problems = []
    part = digest.parse_items(item(number="無料", was="1,980円", speech="1,980円のゲームが、今は無料なのだ。急いで受け取るのだ。",
                                   caption=""), [cand("通常1,980円のゲームが無料。")], problems)[0]
    assert (part["number"], part["was"]) == ("無料", "1,980円") and not any("価格" in p or "値段" in p for p in problems)


def test_security_news_stays_in_its_chapter():
    url = "https://forest.watch.impress.co.jp/docs/news/1.html"
    assert digest.chapter_of(cand(url=url, title="Chromeに緊急の脆弱性修正")) == "security"

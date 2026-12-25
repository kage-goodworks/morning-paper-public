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


# ---- 2026-12-25 に届いた動画で見つけた点 ------------------------------------------

def test_discount_in_the_description_reaches_the_script():
    text = "美しいキーボードです。動画アップ時、12月24日はセールになってて、30％オフです！\nhttps://example.com/1 50％オフ\n#セール 20％オフ"
    line = script_check.discount_lines(text)
    assert line == "動画アップ時、12月24日はセールになってて、30％オフです"
    body = f"チャンネル: ある人\n値引き（説明欄）: {line}。\n商品: キーボード N75 ／ 17,800円 ／ 不明 ／ 薄い"
    one = {"was": "", "number": "17,800円", "headline": "ある人/キーボード", "emphasis": "キーボード"}
    problems = []
    digest.parse_items(item(**one, speech="キーボードは17,800円なのだ。薄いのだ。", caption=""), [cand(body)], problems)
    assert any("30％オフ" in p for p in problems)
    problems = []
    digest.parse_items(item(**one, speech="キーボードは30%オフで17,800円なのだ。薄いのだ。", caption=""), [cand(body)], problems)
    assert not any("オフ" in p for p in problems)


def test_sale_is_not_claimed_without_a_source():
    assert script_check.false_sale("11,480円で買えるセール中なのだ。", "11,480円で手に入るチャンスです。")
    assert not script_check.false_sale("セール中なのだ。", "年末セールを開始した。")
    assert not script_check.false_sale("セールスフォースなのだ。", "本文")


def test_things_and_ai_software_go_to_the_right_chapter():
    def at(title, code, body="本文", url="https://example.com/1"):
        return digest.chapter_of(cand(body, code, url, title))
    assert at("窓に貼り付けるセキュリティーカメラをレビュー", "gadget") == "life"
    assert at("セキュリティカメラに脆弱性", "gadget") == "security"
    assert at("Stream Deckが最大17％オフセール中", "hobby") == "life"
    assert at("新作ローグライクが発売", "hobby") == "hobby"
    assert at("AIにビジネスを任せた結果", "gadget") == "ai"
    assert at("AIを使える新型ノートPC", "gadget") == "life"
    assert at("AIで選ぶ買ってよかった物", "gadget", url="https://www.youtube.com/watch?v=x") == "life"
    assert at("AI搭載の新製品", "gadget", "9,980円で発売") == "life"


def test_sale_of_a_thing_from_a_game_site_is_spoken():
    title = "Stream Deckが最大17％オフセール中"
    part = digest.parse_items(item(number="", was="", headline="Stream Deck/値下げ", emphasis="値下げ",
                                   speech="Stream Deckが最大17%オフなのだ。1月3日までなのだ。", caption=""),
                              [cand("1月3日まで最大17％オフ。", "hobby", "https://example.com/1", title)])
    assert len(part) == 1


def test_parts_without_prices_are_not_listed():
    goods = [{"name": "イヤホン B20", "price": ""}, {"name": "ケーブル C3", "price": ""}]
    assert digest.read_products(goods, BODY) == []


def test_name_ending_with_a_period_is_one_sentence():
    for text in ("雨のまちへ。の新曲が出たのだ。", "雨のまちへ。から新曲が出たのだ。", "雨のまちへ。、新曲を出したのだ。"):
        assert script_check.whole_sentences(text + "1月から聴けるのだ。") == [text, "1月から聴けるのだ。"]
    assert len(script_check.whole_sentences("発売は1月10日。『曲名』も入るのだ。1位はある会社。「作品」が人気なのだ。")) == 4
    assert len(script_check.whole_sentences("新曲が出たのだ。のちに発売なのだ。中止になった。とても残念なのだ。")) == 4


def test_second_article_of_a_told_story_is_not_shown_as_another():
    told = cand("本文", "world", "https://example.com/1", "海保 不正受給 152人告発")
    rows = [told, *(short.Candidate(**{**told.__dict__, "story_id": i, "title": t})
                    for i, t in (("s_2", "海保 航海日当不正 152人告発"), ("s_3", "陸上選手が結婚")))]
    text = "海上保安庁の航海日当の不正受給で152人が告発されたのだ。"
    part = {**short._say({"headline": "海保/152人告発", "emphasis": "海保", "speech": text, "caption": text}),
            "story_id": "s_1", "score": 50.0, "mine": False, "point": {}, "entry": {"story_id": "s_1", "caption": text}}
    llm = SimpleNamespace(complete=lambda prompt, kind: json.dumps({"same": [["s_1", "s_2"]]})
                          if "s_2 （題名だけ）" in prompt else "")
    links = {}
    assert digest.same_events(llm, [part], rows[1:], links) == [] and links == {"s_2": {"s_1"}}
    script = digest.assemble([("世の中", part)], rows, date_str="2026-12-25", limit_seconds=600, same=links)
    more = {m["story_id"]: m["same"] for s in script["shorts"] for m in s["more"]}
    assert more == {"s_2": True, "s_3": False}
    assert set(short.story_ids(script)) == {"s_1", "s_2", "s_3"}      # 明日また出さないよう、記録には残す


@pytest.mark.parametrize("text", ["電池の持ちを30％引き上げた新型です", "重さを20％引き下げた", "30％オフライン"])
def test_a_rise_is_not_a_discount(text):
    assert script_check.discount_lines(text) == "" and not script_check.missed_discount("", text)


@pytest.mark.parametrize("speech, source, missed", [
    ("30%オフなのだ", "３０％オフ", ""), ("30パーセント引きなのだ", "30％オフ", ""), ("3割引きなのだ", "30％オフ", ""),
    ("30時間使えるのだ", "30％オフ", "30％"),
    ("安いのだ", "30%OFFで買える", "30％"), ("安いのだ", "最大30％OFFクーポン", "30％"), ("安いのだ", "12.5％オフ", "12.5％"), ("半額なのだ", "50%OFF", "")])
def test_missed_discount(speech, source, missed):
    assert script_check.missed_discount(speech, source) == missed


@pytest.mark.parametrize("source", ["半額の5,000円", "全品10％引き", "クーポンあり", "2,000円安い", "Save $50", "30%OFFの5,000円"])
def test_sale_with_a_source_is_allowed(source):
    assert not script_check.false_sale("割引のセールなのだ", source)
    assert script_check.false_sale("セール中なのだ", "オフィスチェアの新製品")


@pytest.mark.parametrize("title", ["『ミッキーマウス』の新作アクションゲームが発表", "Switch 2版はマウス操作に対応",
                                   "キーボードで戦うタイピングRPGが配信", "等身大フィギュアを店頭ディスプレイ"])
def test_games_stay_in_the_game_chapter(title):
    assert digest.chapter_of(cand("本文", "hobby", "https://example.com/1", title)) == "hobby"


@pytest.mark.parametrize("title, body, kind", [
    ("AI搭載のタブレット", "本文", "life"), ("AIボイスレコーダーが登場", "本文", "life"), ("AI掃除機の新型", "本文", "life"), ("AIチャット人形", "12月発売で9,980円。", "life"),
    ("ChatGPTに新機能", "月額20ドルで使える。", "ai"), ("ChatGPTに新機能", "月額1万2000円。", "ai"),
    ("ChatGPTに新機能", "月20ドル、または $20/month。", "ai"), ("ChatGPTのエンジニアリング入門", "本文", "ai"),
    ("AI搭載アプリの新機能", "本文", "ai"), ("画像生成AIの新サービスが登場", "本文", "ai"), ("ChatGPTで学習ノートを作る", "本文", "ai")])
def test_ai_things_and_software(title, body, kind):
    assert digest.chapter_of(cand(body, "gadget", "https://example.com/1", title)) == kind


def test_shop_sales_are_still_not_spoken():
    c = cand("最大50％オフ。", "industry", "https://example.com/1", "ある店のお買い物まつり 最大50％オフセール")
    with pytest.raises(ValueError, match="話題が無い"):     # 1件だけの一覧から除かれ、話すものが残らない
        digest.parse_items(item(number="", was=""), [c])


@pytest.mark.parametrize("title, index", [("冬の公演 セットリストまとめ", True), ("全曲をまとめたベスト盤を発売決定", False),
                                          ("全国ツアー開催決定 セットリスト予想", False), ("新曲の歌詞", True)])
def test_index_pages_of_music(title, index):
    assert bool(digest._INDEX_PAGE.search(title)) is index


@pytest.mark.parametrize("title", ["ゲーミングマウスが20％オフセール", "ある会社の新作ゲーミングマウスが発売", "店頭でゲーミングモニターが特価"])
def test_gaming_gear_goes_to_the_gadget_chapter(title):
    assert digest.chapter_of(cand("本文", "hobby", "https://example.com/1", title)) == "life"


def test_untold_titles_never_join_or_drop_told_stories():
    parts = [{"story_id": i, "headline": h, "caption": h, "note": "", "speech": h, "score": 50.0}
             for i, h in (("s_1", "あの件"), ("s_2", "別の話"))]
    rest = [short.Candidate(**{**cand().__dict__, "story_id": f"s_{n}", "title": f"題名{n}"}) for n in range(3, 8)]

    def run(rows):
        links = {}
        llm = SimpleNamespace(complete=lambda prompt, kind: json.dumps({"same": rows}))
        return digest.same_events(llm, parts, rest, links), links
    assert run([["s_1", "s_3"], ["s_3", "s_2"]]) == ([], {"s_3": {"s_1", "s_2"}})      # 題名だけの話題は橋渡しをしない
    groups, links = run([["s_1", "s_2", "s_3", "s_4", "s_5", "s_6"]])                   # 題名だけの話題は件数に数えない
    assert groups == [["s_1", "s_2"]] and set(links) == {"s_3", "s_4", "s_5", "s_6"}


def test_title_is_shown_when_its_partner_is_not_told():
    a, b = cand(), short.Candidate(**{**cand().__dict__, "story_id": "s_2", "title": "同じ話の別の記事"})
    c = short.Candidate(**{**cand().__dict__, "story_id": "s_3", "title": "話す話題"})
    def part(sid, score):
        return {**short._say({"headline": "話す/話題", "emphasis": "話題", "speech": "話すのだ。" * 5}), "story_id": sid,
                "score": score, "mine": False, "point": {}, "entry": {"story_id": sid, "caption": ""}}
    script = digest.assemble([("ガジェット", part("s_1", 10.0)), ("ガジェット", part("s_3", 90.0))], [a, b, c],
                             date_str="2026-12-25", limit_seconds=5, same={"s_2": {"s_1"}})
    assert {m["story_id"]: m["same"] for s in script["shorts"] for m in s["more"]} == {"s_1": False, "s_2": False}

"""大型セールの予告（src/sale.py）と、制作の手法の保存（src/craft.py）。"""

import json
import time
from types import SimpleNamespace

import pytest

from src import collect, craft, digest, sale, short
from src.clients.parsers import feed
from src.state import State

TODAY = "2026-12-29"


def reply(**row):
    return json.dumps({"sales": [{"n": 1, "shop": "Amazon", "name": "初売り", "start": "2027-01-03",
                                  "end": "2027-01-07", **row}]})


def test_sale_dates_must_be_written_in_the_source(article):
    items = [article(title="Amazon 初売りは1月3日から", summary="1月7日まで")]
    assert sale.parse(reply(), items, TODAY)[0]["end"] == "2027-01-07"
    assert sale.parse(reply(start="2027-01-04"), items, TODAY) == []
    assert sale.parse(reply(end="2027-01-17"), items, TODAY)[0]["end"] == ""
    assert sale.parse(reply(shop="楽天"), items, TODAY) == []
    assert sale.parse(reply(), [article(title="楽天は1月3日から")], TODAY) == []
    with pytest.raises(ValueError):
        sale.parse("だめ", items, TODAY)


def test_sale_is_told_twice(article):
    known = sale.merge({}, sale.parse(reply(), [article(title="Amazon 1月3日〜1月7日")], TODAY), TODAY)
    told = []
    for day in ("2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02", "2027-01-03"):
        for key, stage in sale.due(known, day):
            known[key]["told"] = stage
            told.append(day)
    assert told == ["2026-12-29", "2027-01-01"]


def test_sale_merge_keeps_what_was_told():
    old = {"k": {"shop": "Amazon", "name": "初売り", "start": "2027-01-03", "end": "", "url": "", "told": "first"}}
    new = [{"shop": "Amazon", "name": "新春セール", "start": "2027-01-04", "end": "2027-01-07", "url": "", "told": ""}]
    rows = list(sale.merge(old, new, TODAY).values())
    assert len(rows) == 1 and rows[0]["told"] == "first" and rows[0]["end"] == "2027-01-07"
    assert sale.merge(old, [], "2027-02-01") == {}


def test_notice_goes_to_the_opening_and_the_thread():
    row = {"shop": "Amazon", "name": "初売り", "start": "2027-01-03", "end": "2027-01-07", "url": "https://e.com/a"}
    note = sale.notice(row, TODAY)
    assert "あと5日なのだ。" in note["speech"] and "1月7日まで" in note["speech"]
    script = {"shorts": [{"kind": "top", "genre": "今日のポイント", "parts": [], "entries": [], "more": []}]}
    digest.add_notices(script, [note])
    assert script["shorts"][0]["parts"][0]["kind"] == "next"
    title, blocks = short.list_messages(script, [])[0]
    assert title == "セールのお知らせ" and "https://e.com/a" in blocks[0]["text"]["text"]


def test_search_feed_gives_the_original_url():
    xml = ("<rss><channel><item><title>題</title><link>http://www.bing.com/news/apiclick.aspx?ref=x&amp;"
           "url=https%3a%2f%2fe.com%2fa%3fb%3d1&amp;c=2</link><description>要約 Ann</description>"
           "</item></channel></rss>").encode()
    row = feed.parse(xml, "s", "music", kind="search")[0]
    assert (row.url, row.summary, row.kind, row.body_md) == ("https://e.com/a?b=1", "要約 Ann", "article", "")


def test_artists_are_searched_one_by_one(article, monkeypatch):
    monkeypatch.setattr(collect, "reader_profile", lambda config: "追う歌手: Ann 歌手、Mika")
    asked = []

    def fetch(source):
        asked.append(source["query"])
        return [article(title="Ann のライブ", url=f"https://e.com/{len(asked)}"), article(title="Annual Event 開催")]
    run = SimpleNamespace(
        config={"sources": [{"id": "artists", "type": "search", "from_profile": True, "category": "music"}]},
        clients=SimpleNamespace(feed=SimpleNamespace(fetch_articles=fetch)),
        guarded=lambda fn, **kw: fn(), note_status=lambda s: None)
    assert [a.title for a in collect.collect(run)] == ["Ann のライブ"]
    assert sorted(asked) == ["Ann 歌手", "Mika"]


@pytest.mark.parametrize("answer, topic", [
    (json.dumps({"items": [{"n": 1, "topic": "絵コンテ", "headline": "描ける", "facts": ["無料"], "use": "準備"}]}), "絵コンテ"),
    ("壊れた", "未分類")])
def test_techniques_are_never_lost(article, monkeypatch, answer, topic):
    saved = []
    monkeypatch.setattr(craft.knowledge, "save", lambda run, state, entries, day: saved.extend(entries))
    state = State()
    waiting = []
    run = SimpleNamespace(config={}, date_str=TODAY, note_status=lambda s: None,
                          save_point=lambda label: waiting.extend(state.knowledge_pending), clients=SimpleNamespace(
        llms={"gemini": SimpleNamespace(complete=lambda prompt, purpose: answer)}))
    craft.save(run, state, [article(id="ab", title="道具")], notes={}, until=time.monotonic() + 60)
    assert [(e.topic, e.category, e.story_id) for e in saved] == [(topic, "craft", "c_ab")]
    assert [w["story_id"] for w in waiting] == ["c_ab"] and state.knowledge_pending == []


def test_listen_link():
    assert "results?search_query=Mika%20" in short.listen_link("Mika、新曲「踊」のMVを公開")
    assert short.listen_link("Mika がツアーを発表") == ""


def test_state_keeps_sales():
    assert State.from_dict(State(sales={"k": {"told": "first"}}).to_dict()).sales == {"k": {"told": "first"}}


def test_sale_reads_only_plans(article):
    def row(n, title, day="2026-12-20", summary=""):
        return article(url=f"https://e.com/{n}", title=title, summary=summary, published_at=f"{day}T00:00:00+09:00")
    rows = [row(1, "Amazonの次のセールはいつ？"), row(2, "Amazonタイムセール開催"), row(3, "ビックカメラの初売り"),
            row(4, "Amazon セール開催", day="2026-11-01"), row(5, "初売り開催", summary="AliExpress で")]
    assert [a.url[-1] for a in sale.pick(rows, TODAY)] == ["1", "5"]


def test_google_title_and_news_sitemap():
    xml = ("<rss><channel><item><title>新曲を配信 - ある新聞</title><link>https://news.google.com/rss/articles/x</link>"
           "<source url='https://e.com'>ある新聞</source></item></channel></rss>").encode()
    assert feed.parse(xml, "s", "music", kind="search")[0].title == "新曲を配信"
    xml = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"><url><loc>https://e.com/1</loc><news:news>'
           "<news:publication_date>2026-12-23T10:00:00+09:00</news:publication_date><news:title>題 &amp;#039;A&amp;#039;"
           "</news:title></news:news></url><url><loc>https://e.com/2</loc></url></urlset>").encode()
    rows = feed.parse(xml, "natalie", "music")
    assert [(a.url, a.title, a.published_at) for a in rows] == [("https://e.com/1", "題 'A'", "2026-12-23T10:00:00+09:00")]


def test_broken_links_do_not_reach_the_pipeline():
    def link(url):
        rows = feed.parse(f"<rss><channel><item><title>題</title><link>{url}</link></item></channel></rss>".encode(),
                          "s", "hobby", kind="search")
        return [a.url for a in rows]
    relay = "http://www.bing.com/news/apiclick.aspx?url="
    assert link("https://[壊れた") == [] and link(relay + "https%3a%2f%2f%5bbad") == []
    assert link(relay + "https%3a%2f%2fe.com%2fa%7cb%3ec") == ["https://e.com/a%7Cb%3Ec"]
    assert link("https://evilbing.com/apiclick.aspx?url=https%3a%2f%2fe.com") == [
        "https://evilbing.com/apiclick.aspx?url=https%3a%2f%2fe.com"]


def test_sale_of_another_year_is_ignored(article):
    items = [article(title="Amazon 初売りの振り返り", summary="2026年1月3日から2026年1月7日まで")]
    assert sale.parse(reply(), items, TODAY) == []


def test_sale_date_is_corrected():
    row = {"shop": "Amazon", "name": "初売り", "start": "2027-01-03", "end": "", "url": "", "told": ""}
    rows = list(sale.merge({"k": row}, [{**row, "start": "2027-01-08"}], TODAY).values())
    assert [r["start"] for r in rows] == ["2027-01-08"]


def test_sale_with_a_discount_in_the_title_is_read(article):
    rows = [article(title="Amazon 初売り開催 最大50%OFF", published_at="2026-12-28T00:00:00+09:00"),
            article(url="https://e.com/2", title="Amazonでイヤホン発表 36%オフ", published_at="2026-12-28T00:00:00+09:00")]
    assert len(sale.pick(rows, TODAY)) == 1


def test_music_can_be_told_from_the_original_title(monkeypatch):
    seen = []
    monkeypatch.setattr(digest, "write_batch", lambda llm, genre, rows, **kw: seen.extend(rows) or {
        "items": [], "problems": [], "model": ""})
    long = "ある歌手が新曲「あかねさす頃」をゲリラ配信 奈良ライブのテーマソング"
    rows = [short.Candidate(story_id=f"s_{i}", title="ある歌手 新曲", category="音楽", code=code, article_titles=[long],
                            note_paths=[], urls=[], excerpt=body, image_url="")
            for i, (code, body) in enumerate([("music", ""), ("music", "まったく別のページの本文" * 30), ("hobby", "")])]
    with pytest.raises(Exception):
        digest.write_script(None, rows, date_str=TODAY)
    assert [c.story_id for c in seen] == ["s_0"]

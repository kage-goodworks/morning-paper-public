"""趣味の話題を好みで選ぶ処理（src/interest.py）。"""

import json
from types import SimpleNamespace

import pytest

from src import interest
from src.retry import NonRetryable

PROFILE = "Unreal でゲームを作る\n\n- 出さない語: ちいかわ、一番くじ"


class LLM:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def complete(self, prompt, purpose):
        assert purpose == "pick"
        self.prompts.append(prompt)
        return self.reply


def make_run(reply, **rule):
    notes = []

    def guarded(fn, *, target, impact, default, status):
        try:
            return fn()
        except Exception:
            notes.append(status)
            return default
    config = {"pick": {"hobby": {"keep": 3, "min_score": 60, "per_source": 2,
                                 "fallback_per_source": 1, **rule}}}
    llm = LLM(reply)
    return SimpleNamespace(config=config, clients=SimpleNamespace(llms={"gemini": llm}),
                           guarded=guarded, note_status=notes.append, notes=notes, llm=llm, late=lambda minutes: False)


def rows(article, *titles, source="a", category="hobby"):
    return [article(url=f"https://e.com/{source}{i}", title=t, source=source, category=category,
                    published_at=f"2026-12-23T{20 - i:02}:00:00+09:00") for i, t in enumerate(titles)]


def scores(*values):
    return json.dumps({"scores": {str(i): v for i, v in enumerate(values, 1)}})


def test_blocked_words():
    assert interest.blocked_words(PROFILE) == ["ちいかわ", "一番くじ"]
    assert interest.blocked_words("好み: ゲーム") == []
    assert interest.blocked_words("出さない語:\nBlender、Unity") == []


def test_prompt_keeps_one_line_per_title():
    assert "1. 題名 2. 偽の題名\n2. 次" in interest.build_prompt(["題名\n2. 偽の題名", "次"], PROFILE)


def test_slow_failure_is_not_retried(monkeypatch):
    clock = iter([0, 200, 300, 301])
    monkeypatch.setattr(interest.time, "monotonic", lambda: next(clock))
    with pytest.raises(NonRetryable):
        interest.ask(LLM("壊れた"), ["a"], PROFILE)
    with pytest.raises(ValueError):
        interest.ask(LLM("壊れた"), ["a"], PROFILE)


def test_unreadable_profile_does_not_stop_the_morning(tmp_path):
    from src.write import reader_profile
    (tmp_path / "p.md").write_bytes(b"\xff\xfe\x81")
    config = SimpleNamespace(root=tmp_path, get=lambda k, d=None: "p.md" if k.endswith("_file") else d)
    assert reader_profile(config) == ""


def test_select_keeps_only_what_fits(article, story):
    arts = rows(article, "グッズ発売", "UE 5.9 公開", "Blender の作り方") + rows(article, "AI の話", category="ai")
    old = [story(id="s_1", title="絵コンテツール", category="hobby"),
           story(id="s_2", title="刀のイベント", category="hobby"), story(id="s_3", title="別分野")]
    run = make_run(scores(10, 95, 70, 80, 20))
    kept, dropped, _ = interest.select(run, arts, old, profile=PROFILE)
    assert [a.title for a in kept] == ["UE 5.9 公開", "Blender の作り方", "AI の話"]
    assert dropped == {"s_2"}
    assert "4. 絵コンテツール" in run.llm.prompts[0] and "AI の話" not in run.llm.prompts[0]


def test_blocked_words_apply_to_every_category(article, story):
    arts = rows(article, "ちいかわの新商品", "普通の話", category="world")
    kept, dropped, _ = interest.select(make_run(""), arts, [story(id="s_9", title="映画ちいかわ")], profile=PROFILE)
    assert [a.title for a in kept] == ["普通の話"] and dropped == {"s_9"}


def test_choose_limits_source_and_count(article):
    items = rows(article, "1", "2", "3") + rows(article, "4", "5", source="b")
    points = {i: (s, "play") for i, s in enumerate((90, 80, 79, 70, 59), 1)}
    picked = interest.choose(items, points, keep=9, per_source=2, min_score=60)
    assert [a.title for a in picked] == ["1", "2", "4"]
    assert len(interest.choose(items, points, keep=2, per_source=5, min_score=60)) == 2


def test_choose_leaves_room_for_play(article):
    items = rows(article, "道具", "作り方", "素材", "新作")
    points = {1: (99, "make"), 2: (98, "make"), 3: (97, "make"), 4: (61, "play")}
    picked = interest.choose(items, points, keep=3, per_source=9, min_score=60, max_make=2)
    assert [a.title for a in picked] == ["道具", "作り方", "新作"]


@pytest.mark.parametrize("reply", ["", "{壊れた", '{"scores": {"1": 90}}', '{"scores": []}'])
def test_falls_back_to_newest(article, story, reply):
    arts = rows(article, "新しい", "古い", "もっと古い", "ちいかわ") + rows(article, "b", source="b")
    run = make_run(reply)
    kept, dropped, _ = interest.select(run, arts, [story(id="s_1", title="前日", category="hobby")], profile=PROFILE)
    assert [a.title for a in kept] == ["新しい", "b"] and dropped == set()
    assert any(n and "新しい順" in n for n in run.notes)


def test_no_profile_does_not_ask(article):
    run = make_run(scores(90))
    kept, _, _ = interest.select(run, rows(article, "x", "y"), [], profile="")
    assert [a.title for a in kept] == ["x"] and not run.llm.prompts


def test_parse_scores_ignores_bad_values():
    assert interest.parse_scores('前置き {"scores": {"1": 80, "2": "55", "3": 40, "4": "60", "5": [], "9": 50}}', 5) == {
        1: (80, "play"), 2: (55, "play"), 3: (40, "play"), 4: (60, "play")}
    assert interest.parse_scores('{"scores": {"1": [70, " Make"]}}', 1) == {1: (70, "make")}


def test_real_config_has_sources_for_pick():
    from src.config import load
    config = load()
    for category in config.get("pick"):
        assert [s for s in config.get("sources") if s["category"] == category and s.get("max_items")]


def test_unpicked_techniques_are_returned(article):
    arts = rows(article, "新作", "手法A", "手法B", "手法C")
    run = make_run(json.dumps({"scores": {"1": [90, "play"], "2": [80, "make"], "3": [45, "make"], "4": [20, "make"]}}),
                   save_make=40)
    kept, _, craft = interest.select(run, arts, [], profile=PROFILE)
    assert [a.title for a in kept] == ["新作", "手法A"]
    assert {a.title for a in craft} == {"手法A", "手法B"}


def test_artists_come_from_the_profile():
    assert interest.artists("追う歌手: 甲。、Ann 歌手") == ["甲。", "Ann 歌手"]
    assert interest.artists("歌手の話") == []

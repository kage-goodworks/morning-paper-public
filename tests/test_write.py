"""write.py の単体テスト。

プロンプト組み立てと通知文は純粋関数。両モデルが落ちたときに**記事化を
行わない**という判断もここで固定する。
"""

from __future__ import annotations

from src import write
from tests.conftest import make_article, make_story


def target(**kwargs) -> write.WriteTarget:
    story = kwargs.pop("story", make_story(id="s_a1b2c3", title="話題のタイトル"))
    articles = kwargs.pop("articles", [
        make_article(id="a1", url="https://example.invalid/1", title="1本目",
                     published_at="2026-09-01T09:00:00+09:00",
                     body_md="1本目の本文。"),
        make_article(id="a2", url="https://example.invalid/2", title="2本目",
                     published_at="2026-09-02T09:00:00+09:00",
                     body_md="2本目の本文。"),
    ])
    return write.WriteTarget(story=story, articles=articles, **kwargs)


def prompt_for(*targets) -> str:
    return write.build_prompt(list(targets), char_range=[600, 900], hint_count=1)


def test_プロンプトに構成と字数が入る():
    text = prompt_for(target())
    assert "600〜900字" in text
    # 部品化した構成（LEAD / RECAP / POINTS / BODY / WHY / TERMS）
    for name in ("LEAD:", "RECAP:", "POINTS:", "BODY:", "WHY:", "TERMS:"):
        assert name in text
    assert "である調" in text
    assert "自分との関係" in text


def test_読み手のプロフィールが入り_自分との関係は具体性を求める():
    text = write.build_prompt([target()], char_range=[600, 900], hint_count=1,
                              profile="個人開発者。\n- Python と Slack を使う")
    assert "--- PROFILE（読み手） ---" in text
    assert "- Python と Slack を使う" in text
    # ありきたりな一般論を禁じ、開発への取り込み・将来・波及の3点を求める
    assert "一般論は書かない" in text
    assert "取り込める" in text and "将来" in text and "波及" in text
    # プロフィールが無ければ PROFILE の節は出ない
    assert "PROFILE（読み手）" not in prompt_for(target())


def test_複数記事は時系列が分かるよう公開日時も渡す():
    text = prompt_for(target())
    assert "2026-09-01T09:00:00+09:00" in text
    assert "2026-09-02T09:00:00+09:00" in text


def test_続報では扱い済みの記事に印が付く():
    """前回書いた文章は保存していないが、どの記事まで書いたかは分かる。"""
    text = prompt_for(target(already={"a1"}))

    assert "[扱い済み] [2026-09-01T09:00:00+09:00] 1本目" in text
    assert "[新規] [2026-09-02T09:00:00+09:00] 2本目" in text
    assert "STATUS: 続報" in text
    assert "その内容は RECAP にまとめ" in text


def test_初回は続報の印が付かない():
    text = prompt_for(target())
    assert "STATUS: 続報" not in text
    # 指示文には常に語が出るので、記事の一覧部分だけを見る
    listing = text.split("--- 話題 1 ---", 1)[1]
    assert "[扱い済み]" not in listing
    assert listing.count("[新規]") == 2


def test_反応の創作と個人の投稿を禁じる指示が入る():
    text = prompt_for(target())
    assert "反応を創作しないでください" in text
    assert "個人のアカウント名と投稿本文は書かないこと" in text


def test_記事数がCOUNTとして渡る():
    text = prompt_for(target(), target(story=make_story(id="s_2")))
    assert "COUNT: 2" in text


def test_両モデルが落ちたら記事を作らない():
    """短い記事でごまかさない。話題は消化されず、あとから押し直せる。"""
    outcome = write.WriteOutcome(ok=False, kind=write.KIND_OTHER)
    assert outcome.results == []


def test_クレジット切れの通知は他のエラーと区別される():
    credit = write.failure_notice(
        write.WriteOutcome(ok=False, kind=write.KIND_CREDIT), count=5)
    other = write.failure_notice(
        write.WriteOutcome(ok=False, kind=write.KIND_OTHER), count=5)

    assert "クレジットがなくなったことにより記事が作れませんでした" in credit
    assert "利用枠が尽きています" in credit
    assert "クレジット" not in other
    assert "AIが応答しませんでした" in other


def test_失敗の通知はチェックが残ることを伝える():
    text = write.failure_notice(
        write.WriteOutcome(ok=False, kind=write.KIND_OTHER), count=3)
    assert "対象の3件はチェックが付いたまま残しています" in text
    assert "もう一度ボタンを押せます" in text
    assert "元記事のURLは続けて投稿します" in text


def test_降格したことが1文で分かる():
    text = write.degraded_notice(
        write.WriteOutcome(ok=True, degraded=True, model="gemini"),
        primary="claude")
    assert text == "この回の記事はgeminiが書いています（claudeが応答しなかったため）"


def test_降格していなければ通知を出さない():
    text = write.degraded_notice(
        write.WriteOutcome(ok=True, degraded=False, model="claude"),
        primary="claude")
    assert text == ""


def test_出典URLは執筆の成否に関わらず取り出せる():
    t = target()
    assert t.sources == ["https://example.invalid/1", "https://example.invalid/2"]
    assert t.published_dates == ["2026-09-01", "2026-09-02"]


# ---- Gemini 中心の執筆（2026-12-18） -------------------------------------------

class _Scripted:
    """呼ばれるたびに決めた応答を返す LLM。呼ばれたプロンプトを記録する。"""

    def __init__(self, replies, *, available=True):
        self.replies = list(replies)
        self.prompts: list[str] = []
        self._available = available

    def available(self) -> bool:
        return self._available

    def complete(self, prompt, purpose):
        self.prompts.append(prompt)
        reply = self.replies.pop(0) if self.replies else ""
        if isinstance(reply, Exception):
            raise reply
        return reply


def _run(tmp_path, llms):
    from src.clients.factory import build_mock
    from src.config import load as load_config
    from src.pipeline import Run
    from src.retry import NO_SLEEP

    clients = build_mock(scenario="normal", day=1, out_dir=tmp_path)
    clients.llms = llms
    return Run(config=load_config(), clients=clients, date_str="2026-09-01",
               out_dir=tmp_path, data_dir=tmp_path, sleep=NO_SLEEP)


def _targets(n):
    return [target(story=make_story(id=f"s_{i}", title=f"話題{i}")) for i in range(1, n + 1)]


def test_設定どおり執筆の主はGemini():
    from src.config import load as load_config
    cfg = load_config()
    assert cfg.get("write.model") == "gemini"
    assert cfg.get("write.fallback_model") == "claude"


def test_Geminiが1本しか返さなくても足りない番号だけ1本ずつ頼み直す(tmp_path):
    gemini = _Scripted([
        "<!-- ARTICLE 1 -->\n本文1",          # 5本頼んで1本だけ（12/14 の症状）
        "<!-- ARTICLE 1 -->\n本文2",
        "<!-- ARTICLE 1 -->\n本文3",
        "<!-- ARTICLE 1 -->\n本文4",
        "<!-- ARTICLE 1 -->\n本文5",
    ])
    claude = _Scripted([], available=True)
    run = _run(tmp_path, {"gemini": gemini, "claude": claude})

    outcome = write.write_articles(run, _targets(5))

    assert outcome.ok and not outcome.degraded and outcome.model == "gemini"
    assert [r.body_md for r in outcome.results] == [f"本文{i}" for i in range(1, 6)]
    assert [r.story_id for r in outcome.results] == [f"s_{i}" for i in range(1, 6)]
    # 頼み直しは1本ずつで、その話題だけを渡している
    assert "COUNT: 1" in gemini.prompts[1] and "TITLE: 話題2" in gemini.prompts[1]
    assert "TITLE: 話題1" not in gemini.prompts[1]
    assert claude.prompts == []


def test_取れた本文はリトライをまたいで使い回す(tmp_path):
    gemini = _Scripted([
        "<!-- ARTICLE 1 -->\n本文1\n<!-- ARTICLE 3 -->\n本文3",
        "",                                    # 2番の1本目は空（失敗）
        "<!-- ARTICLE 1 -->\n本文2",           # リトライで2番だけ頼み直す
    ])
    run = _run(tmp_path, {"gemini": gemini, "claude": _Scripted([], available=False)})

    outcome = write.write_articles(run, _targets(3))

    assert outcome.ok
    assert [r.body_md for r in outcome.results] == ["本文1", "本文2", "本文3"]
    assert len(gemini.prompts) == 3


def test_Claudeの鍵が無ければ呼ばず失敗にも数えない(tmp_path):
    gemini = _Scripted([RuntimeError("HTTP 503")] * 20)
    claude = _Scripted([], available=False)
    run = _run(tmp_path, {"gemini": gemini, "claude": claude})

    outcome = write.write_articles(run, _targets(2))

    assert not outcome.ok
    assert claude.prompts == []
    assert not any(f.target.startswith("claude") for f in run.failures)


def test_鍵を拒否されたモデルはその回の残りで呼ばない(tmp_path):
    from src.models import Failure
    claude = _Scripted(["<!-- ARTICLE 1 -->\n本文"])
    run = _run(tmp_path, {"claude": claude})
    run.failures.append(Failure(target="claude（記事の執筆）",
                                reason="OAuth token has been revoked", impact="", kind="auth"))

    assert write.usable(run, "claude") is False


def test_取り消された鍵の文言はauthに分類する():
    from src.retry import classify
    assert classify(RuntimeError("OAuth token has been revoked")) == "auth"


def test_番号ごとの取り出しは範囲外と重複を捨てる():
    from src.clients.parsers.llm_out import split_numbered
    text = ("前置き<!-- ARTICLE 2 -->\nB\n<!-- ARTICLE 2 -->\nB2\n"
            "<!-- ARTICLE 9 -->\nX\n<!-- ARTICLE 1 -->\n\n")
    assert split_numbered(text, 3) == {2: "B"}


def test_Geminiが主なら週1点検でClaudeの鍵を知らせない():
    from src.check import NG, Result, notice_for
    bad = Result("Claude（執筆）", NG, "OAuth token has been revoked")
    assert notice_for([bad], writer="gemini") == ""
    assert "Claude（執筆）" in notice_for([bad], writer="claude")

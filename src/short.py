"""毎日のニュースのショート動画（縦 1080x1920）。1日最大5本、1本60秒以内。

本人の方針（2026-12-18）:
- 朝刊の毎日の成果物は、この動画にする。記事化（紙面）はしない。読むのが苦手でも、
  世の中・AI・趣味の動きをざっと知れるようにする
- 集めた中身は今までどおり Vault に保存する（日次ノート・元記事のノート）。良いもの
  （動画で紹介した話題）は知識ノート（40_Knowledge/Tech）へ積み、環境の改善に使う
- 費用は基本無料。声は VOICEVOX のずんだもん
- 品質は少しずつ上げ、世に出せる水準を目指す
- 1本に詰めず、トップ1本（一番驚く1話題）と分野ごとの数本に分ける。その日の話題は
  漏らさず、読み上げか「ほかにも」の帯のどちらかに出す（2026-12-19）

見た目と作りは、本人が参考に挙げた「かぷぷ | Midnight Cupcakes」の AI 動画編集の
やり方に寄せる（決まりは `templates/short.css` の頭）。

流れ（朝の処理 `main.run_morning` から `run_daily` を呼ぶ）:
1. 題材: その日の一覧の話題と、元記事の本文の冒頭（朝に集めたもの。外へは取りに行かない）
2. 台本: Gemini が全部の動画の分を1回で書く。トップ（つかみ・今日のポイント3つ・説明）・
   分野ごとの紹介・紹介した話題の知識（主題・事実・活かし方）。落とした話題は
   `parse_script` が「ほかにも」へ足す
3. 声: VOICEVOX ENGINE（Actions では Docker）。文ごとに速さをそろえ、間を詰める
4. 映像: HTML（CSS アニメーション）を Playwright で1コマずつ撮り、ffmpeg で MP4 に
5. 投稿: Slack の一覧のチャンネルへ1通にまとめて出し、全話題の元記事リンクをスレッドに
   並べる。1本も作れなければ従来の一覧を出す（縮退）
6. 知識: 紹介した話題を知識ノートへ積む

PC での試作: VOICEVOX を起動して
`python -m src.short --script state/short.json --out 出力フォルダ`
"""

from __future__ import annotations

import html as html_lib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import note as note_mod
from . import safety
from . import script_check
from . import sfx as sfx_mod
from . import visuals as visuals_mod
from .retry import NonRetryable

#: 朝の処理が始まった時刻の目安（main が最初に読み込む）。残り時間の計算に使う
_STARTED = time.monotonic()

WIDTH = 1080
HEIGHT = 1920
FPS = 30
CREDIT = "VOICEVOX:ずんだもん"

#: 日次ノートの一覧の見出し（`#### 見出し ^s_xxxxxx`）と、その下の元記事の行
STORY_RE = re.compile(r"^####\s+(.+?)\s+\^(s_[0-9a-f]+)\s*$")
LINK_RE = re.compile(r"\[\[([^|\]]+)\|([^\]]+)\]\]")
CATEGORY_RE = re.compile(r"^###\s+(.+?)\s*$")

#: 分野が変わるたびに切り替える背景（模様, 地の色, 模様の色）。参考: 分野ごとに背景をがらりと
THEMES = [
    ("stripe", "#FF5C9A", "#FF7DB1"),   # ピンクの斜めストライプ
    ("dots", "#2BA8F0", "#5BC0F8"),     # 水色の水玉
    ("check", "#FFC21A", "#FFD45C"),    # 黄色の市松
    ("dots", "#21B8A0", "#4ED0BA"),     # 青緑の水玉
    ("stripe", "#8C5CF0", "#A47DF7"),   # 紫のストライプ
    ("check", "#FF8A2B", "#FFA65C"),    # 橙の市松
    ("dots", "#4F6BF0", "#7389F7"),     # 青の水玉
    ("stripe", "#34B85A", "#5BD07D"),   # 緑のストライプ
]


# ---- 題材 --------------------------------------------------------------------

@dataclass
class Candidate:
    story_id: str
    title: str
    category: str                 # 表示名（例: AI・機械学習）
    code: str = ""                # 分野の内部名（例: ai）。知識ノートの置き場所に使う
    article_titles: list[str] = field(default_factory=list)
    note_paths: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    excerpt: str = ""


def parse_daily(text: str) -> list[Candidate]:
    """日次ノートから一覧の話題を取り出す。純粋関数。"""
    out: list[Candidate] = []
    category = ""
    in_list = False
    for line in (text or "").splitlines():
        if line.startswith("## "):
            in_list = line.strip() == "## 一覧"
            continue
        if not in_list:
            continue
        m = CATEGORY_RE.match(line)
        if m and not line.startswith("####"):
            category = m.group(1)
            continue
        m = STORY_RE.match(line)
        if m:
            out.append(Candidate(story_id=m.group(2), title=m.group(1), category=category))
            continue
        if out and line.lstrip().startswith("- "):
            for path, title in LINK_RE.findall(line):
                out[-1].note_paths.append(path)
                out[-1].article_titles.append(title)
    return out


def note_excerpt(text: str, limit: int = 300) -> str:
    """記事ノートの「本文」の冒頭。純粋関数。"""
    body = (text or "").split("## 本文", 1)[-1]
    body = body.split("\n## ", 1)[0]
    lines = [ln.strip() for ln in body.splitlines()
             if ln.strip() and not ln.lstrip().startswith((">", "#", "!", "|"))]
    return " ".join(lines)[:limit]


def load_candidates(notes, date_str: str, *, limit: int = 120) -> list[Candidate]:
    """その日の一覧の話題と、元記事の冒頭。Vault から読むだけ（PC での試作用）。"""
    daily = notes.read(note_mod.daily_path(date_str)) or ""
    found = parse_daily(daily)[:limit]
    for cand in found:
        for path in cand.note_paths[:1]:
            text = notes.read(path if path.endswith(".md") else path + ".md")
            if text:
                cand.excerpt = note_excerpt(text)
    return found


def candidates_from(shown: dict[str, list], articles_by_id: dict[str, Any], *,
                    labels: dict[str, str], story_notes: dict[str, list[str]] | None = None,
                    limit: int = 120) -> list[Candidate]:
    """朝の処理が持っている一覧（分野 → 話題）から題材を作る。純粋関数。"""
    out: list[Candidate] = []
    for code, stories in shown.items():
        for story in stories:
            arts = [articles_by_id[a] for a in story.article_ids if a in articles_by_id]
            body = next((a.body_md for a in arts if (a.body_md or "").strip()), "")
            out.append(Candidate(
                story_id=story.id, title=story.title, category=labels.get(code, code), code=code,
                article_titles=[a.title for a in arts][:2],
                note_paths=(list((story_notes or {}).get(story.id, []))
                            or [note_mod.article_path(a) for a in arts])[:4],
                urls=[a.url for a in arts][:4],
                excerpt=" ".join(note_excerpt("## 本文\n" + body).split())[:300]))
    return out[:limit]


# ---- 台本 --------------------------------------------------------------------

#: 1日に作る本数の上限（トップ1本＋分野4本）。作成時間と見る時間の両方を抑える
MAX_SHORTS = 5
#: 分野の1本で読み上げる話題の上限。多いと60秒を超え、1件あたりの印象も薄れる
MAX_ITEMS = 4


def build_script_prompt(cands: list[Candidate], *, date_str: str, profile: str = "") -> str:
    """その日の全部のショートの台本を、1回で書かせる指示文。純粋関数。"""
    lines = [
        f"{date_str} の IT ニュース一覧（全{len(cands)}件）を、縦型ショート動画 {MAX_SHORTS - 1}〜{MAX_SHORTS}本の"
        "台本にしてください。語り手は VOICEVOX の「ずんだもん」です。",
        "",
        "【目的】ニュースをじっくり読むのが苦手な人が、今日の世の中・AI・趣味の動きをざっと知れる"
        "ようにする。テンポよく、でも事実は正確に。見た人の頭に残ることを一番にする。",
        "【本の分け方】",
        "- top（1本、40秒前後）: その日一番驚く話題を1つだけ選ぶ。hook → overview（今日のポイント3つ。"
        "最初に全体像をつかませる）→ beats（その話題の説明を**必ず3場面**）の順。",
        f"- sections（分野ごとに1本、45秒前後、{MAX_SHORTS - 2}〜{MAX_SHORTS - 1}分野）: 見る人に分かりやすい分野へ"
        "まとめ直す（例: AI、セキュリティ、開発・クラウド、くらし・趣味）。大事な分野を先に。"
        f"hook → items（大事な話題を3〜{MAX_ITEMS}件）。",
        "【1件も落とさない】top と items に選ばなかった話題は、合う分野の more に story_id だけを"
        "全部入れる（画面に見出しを流す）。top の話題は items にも more にも入れない。",
        "【選ぶ基準】影響を受ける人が多い／生活や仕事が変わる／大手の新製品・方針転換／"
        "すぐ対応が要る脆弱性／PROFILE の読み手の趣味や仕事に関わる。宣伝・セール・資料配布だけの記事は"
        "more へ（items と hook には絶対に使わない）。",
        "【more の分野】話題に合う分野へ入れる。セキュリティの動画に、旅行用品や投資の話題を入れない。",
        "【hook】動画の最初の2秒。一番驚く話題を、1文（15〜30字）の問いか言い切りで言う。あいさつ・"
        "日付・「ニュース総まとめ」は言わない。本文に無いことで煽らない。分野の動画の hook は、"
        "**items の1件目と同じ話題だけ**を使う（別の話題の会社名や製品名を混ぜない）。items の1件目の"
        "speech は hook の続きとして、hook に無い中身（何ができる、誰に影響する、いつから）を話す。",
        "【beats】3つ。1つめは何が起きたか、2つめは数字や具体的な中身、3つめは見る人にとって何が変わるか。"
        "合計 120〜170字。1場面は2文。hook の言い直しにしない。",
        "【items の speech】**必ず2文**、合わせて45〜70字。1文目は「何が起きたか」、2文目は"
        "「具体的な中身」か「だから何が変わるか」。やさしい言葉で。専門用語は言い換える。",
        f"【1文の長さ】どの文も15〜32字（長くても{MAX_SENTENCE_LENGTH}字）。文が変わるたびに画面の絵が"
        "替わるので、長い1文にすると画面が止まって見える。長くなるなら2文に分ける。",
        "【ずんだもん口調】語尾は「〜のだ」「〜なのだ」。ただし事実・数字・固有名詞は"
        "渡した本文どおり。誇張しない。推測は書かない。本文から分からないことには触れない。",
        "【読み上げ】speech は読み上げ用。英字の製品名・社名はカタカナ読みにし、語の間に「・」を"
        "入れない（例: Gemini Live→ジェミニライブ、GitHub→ギットハブ、AWS→エーダブリューエス）。"
        "caption は画面に出す字幕で、**speech と同じ文をそのまま**、英字の名前だけ元の表記に"
        "戻したもの（例: speech「ギットハブが新機能を出したのだ。」→ caption「GitHubが新機能を"
        "出したのだ。」）。見出しや体言止めにしない。文の数も同じにする。",
        "【keys】speech の1文につき1つ、その文の要点になる語（10字以内。数字や固有名詞。元の表記）。"
        "文の数と同じ個数にする（2文なら2個）。headline と同じ語をくり返さない。",
        *visuals_mod.prompt_lines(),
        "【見出し】headline は12字以内、2つの塊に分けて「/」で区切る（例: 「Gemini/話しながら聞く」）。"
        "emphasis は headline の中で一番大事な語を1つ、headline と同じ表記で。",
        "【number】その話題で一番効く数字を単位つきで（例: 「39件」「9倍」。7字以内）。本文か題名に"
        "書いてある数字だけ。日付や版番号しか無ければ空文字。",
        "【note】見出しに添える補足（18字以内。誰の発表か、対象は何かなど）。",
        "【知識】top と items ごとに、あとで読み返す知識メモも書く。topic は主題名（例: 「Gemini」"
        "「PHPの脆弱性」）。TOPICS にある主題に当たるならその名前をそのまま使い、"
        "当たるものが無ければ製品名・技術名・会社名で新しく付ける（「なし」とは書かない）。facts は本文から"
        "分かる事実を1〜3個（数字・日付・名前を残す）。use は PROFILE の読み手の環境・仕事・趣味に"
        "取り入れられる点を1文（無ければ空文字）。",
        "",
        "次の JSON だけを返してください（前後に説明を書かない）。",
        '{"top": {"story_id": "s_xxxxxx", "topic": "主題名", "facts": ["事実"], "use": "活かし方",',
        '   "hook": {"headline": "塊1/塊2", "emphasis": "大事な語", "number": "", "speech": "読み上げ",'
        ' "caption": "字幕", "keys": ["要点"], "visuals": [{"act": "動き", "a": {"icon": "物", "label": "札"}, "b": null}]},',
        '   "overview": {"points": [{"story_id": "s_xxxxxx", "text": "画面の文（14字以内）",'
        ' "speech": "読み上げ", "caption": "字幕"}]},',
        '   "beats": [{"headline": "塊1/塊2", "emphasis": "大事な語", "number": "", "note": "補足",'
        ' "speech": "読み上げ", "caption": "字幕", "keys": ["要点"], "visuals": [{"act": "動き", "a": {"icon": "物", "label": "札"}, "b": null}]}]},',
        ' "sections": [{"genre": "分野名（8字以内）",',
        '   "hook": {"headline": "塊1/塊2", "emphasis": "大事な語", "number": "", "speech": "読み上げ",'
        ' "caption": "字幕", "keys": ["要点"], "visuals": [{"act": "動き", "a": {"icon": "物", "label": "札"}, "b": null}]},',
        '   "items": [{"story_id": "s_xxxxxx", "headline": "塊1/塊2", "emphasis": "大事な語",'
        ' "number": "", "note": "補足", "speech": "読み上げ", "caption": "字幕", "keys": ["要点"], "visuals": [{"act": "動き", "a": {"icon": "物", "label": "札"}, "b": null}],',
        '             "topic": "主題名", "facts": ["事実"], "use": "活かし方"}],',
        '   "more": ["s_xxxxxx", "..."]}]}',
        "",
        "overview の points は3つ。1つめは top の話題、2つめと3つめは各分野の items の1〜2件目から選ぶ"
        "（動画で話さない話題を予告しない）。speech は「〜こと」「〜の漏えい」のような名詞で終わる"
        "20字以内の短い言い方（「1つめは」と「なのだ」はこちらで付ける）。",
        "",
    ]
    if profile.strip():
        lines.append("--- PROFILE（見る人。趣味・仕事に関わる話題を少し優先する） ---")
        lines.extend(ln.rstrip() for ln in profile.strip().splitlines())
        lines.append("")
    lines.append("--- 一覧 ---")
    for c in cands:
        lines.append(f"{c.story_id} [{c.category}] {c.title}")
        if c.article_titles:
            lines.append("  元記事: " + c.article_titles[0])
        if c.excerpt:
            lines.append("  本文: " + c.excerpt)
    return "\n".join(lines)


def full_caption(speech: str, caption: str) -> str:
    """字幕が読み上げと同じ文になっていなければ、読み上げの文を字幕にする。純粋関数。

    Gemini が字幕に「Node.js 26：緊急アップデート」のような見出しを入れ、声と字幕が
    食い違った（2026-12-19 の初回）。文の数が違うか、読み上げの半分に満たなければ
    見出しとみなす。英字がカタカナになるが、声と合わないよりよい。
    """
    said, shown = split_sentences(speech), split_sentences(caption)
    if len(said) != len(shown) or len(caption) < 0.5 * len(speech):
        return speech
    return caption


#: 1場面の読み上げの上限（文の数・全体の字数）。指示は1〜4文・60字ほど。AI が長すぎる
#: 台本を書いても、声と撮影が時間切れにならないようにする
MAX_SENTENCES = 5
MAX_SPEECH = 200
#: 画面に出す短い語の上限（字）。指示より十分長く、ふつうは切れない
MAX_TEXT = {"headline": 60, "emphasis": 30, "number": 20, "note": 60}
MAX_GENRE = 12
#: 1文の長さの目安の上限（字）。超えたら書き直させる。40字で約6秒、絵が替わらない
MAX_SENTENCE_LENGTH = 40
#: 1件の読み上げの下限（字）。指示は45〜70字
MIN_SPEECH = 28


def clip_speech(text: str) -> str:
    """読み上げを上限までの文で止める。文の途中では切らない（1文目から長すぎれば空）。純粋関数。"""
    out: list[str] = []
    for sentence in split_sentences(text)[:MAX_SENTENCES]:
        if sum(map(len, out)) + len(sentence) > MAX_SPEECH:
            break
        out.append(sentence)
    return "".join(out)


_KEY_WORD = re.compile(r"[約最大]*\d[\d,.]*[万億兆千]*\d*(?:ドル|円|件|人分|人|倍|%|％|年|カ月|日|社|種類|Hz|W|GB)"
                       r"|[A-Z][A-Za-z0-9.+-]{2,}(?: [A-Z0-9][A-Za-z0-9.+-]*)*")


def fit_keys(keys: list[str], sentences: list[str], *, same: bool) -> list[str]:
    """要点の語を文ごとに1つにそろえる。純粋関数。

    数が文と同じならそのまま使う。違うとき（2026-12-20 は全場面で合わず、1つも出なかった）は、
    その語を含む文に付け、無い文は数字か名前を文から拾う。
    """
    if same and all(keys):
        return keys[:len(sentences)]
    out = []
    for sentence in sentences:
        found = next((k for k in keys if k and k in sentence and k not in out), "")
        if not found:
            hit = _KEY_WORD.search(sentence)
            found = hit.group()[:14] if hit and hit.group() not in out else ""
        out.append(found)
    return out if any(out) else []


def _say(part: Any) -> dict:
    """1場面分（読み上げ・字幕・要点の語）を整える。"""
    part = dict(part) if isinstance(part, dict) else {}
    whole = str(part.get("speech") or part.get("caption") or "").strip()
    caption = str(part.get("caption") or whole).strip()
    part["speech"] = whole
    count = len(split_sentences(whole))
    if count > MAX_SENTENCES or len(whole) > MAX_SPEECH:
        part["speech"] = caption = clip_speech(whole)
    if len(caption) > MAX_SPEECH:
        caption = part["speech"]
    part["caption"] = full_caption(part["speech"], caption)
    keys = part.get("keys")
    keys = [str(k or "").strip()[:30] for k in keys] if isinstance(keys, list) else []
    part["keys"] = fit_keys(keys, split_sentences(part["caption"]), same=len(keys) == count)
    for name, limit in MAX_TEXT.items():
        part[name] = str(part.get(name) or "").strip()[:limit]
    part["visuals"] = visuals_mod.clean(part.get("visuals"), split_sentences(part["caption"]),
                                        hint=part["headline"])
    return part


def _source(cand: Candidate) -> str:
    """台本の元になった文字（題名と本文の冒頭）。"""
    return " ".join([cand.title, *cand.article_titles, cand.excerpt])


def grounded_number(number: str, cands: list[Candidate]) -> str:
    """画面に大きく出す数字。渡した題名と本文に無い数字は出さない。純粋関数。"""
    found = script_check.numbers(number)
    ok = any(found <= script_check.numbers(_source(c)) for c in cands)
    return number if found and ok else ""


def _entry(raw: dict, caption: str) -> dict:
    """知識ノートへ積む分。"""
    facts = raw.get("facts") if isinstance(raw.get("facts"), list) else []
    return {"story_id": raw["story_id"], "topic": str(raw.get("topic") or ""),
            "facts": [str(f).strip() for f in facts if str(f).strip()][:3],
            "use": str(raw.get("use") or "").strip(), "caption": caption}


def load_json(text: str) -> Any:
    """JSON を読む。片割れの文字（\\ud800 など）は保存も読み上げもできず落ちるので「?」にする。純粋関数。"""
    plain = json.dumps(json.loads(text), ensure_ascii=False)
    return json.loads(plain.encode("utf-8", "replace").decode("utf-8"))


def _rows(raw: Any) -> list:
    """AI の返した配列。配列でなければ空（1か所の型違いで台本全部を捨てない）。"""
    return raw if isinstance(raw, list) else []


def _titles(cand: Candidate) -> str:
    return " ".join([cand.title, *cand.article_titles])


def _said(part: dict) -> str:
    """1場面で読み上げる・画面に出す文字の全部。事実の照合に使う。"""
    labels = [obj["label"] for v in part["visuals"] for obj in (v["a"], v.get("b")) if obj]
    return " ".join([part["headline"], part["speech"], part["caption"], part["note"],
                     *part["keys"], *labels])


def _overview(raw: Any, told: dict[str, str], lead: Candidate, genres: list[str],
              by_id: dict[str, Candidate]) -> dict:
    """「今日のポイント」を、この日の動画で本当に話す話題だけで組み立てる。純粋関数。

    `told` は読み上げる話題（story_id → 見出し）。使えるポイントが足りなければ、
    続く動画の分野名で埋める（出てこない話題を予告しない）。
    """
    points, says, shows, used = [], [], [], set()
    for row in _rows(raw.get("points") if isinstance(raw, dict) else None):
        sid = str(row.get("story_id")) if isinstance(row, dict) else ""
        if sid not in told or sid in used or len(points) >= 3:
            continue
        text, say = (str(row.get(k) or "").strip().rstrip("。") for k in ("text", "speech"))
        show = str(row.get("caption") or say).strip().rstrip("。")
        if not text or not say or len(say) > 40 or len(show) > 40 or "。" in say + show:
            continue
        if script_check.wrong_names(" ".join([text, say, show]), _source(by_id[sid])):
            continue
        if not script_check.covered(text + show, _source(by_id[sid]) + told[sid]):
            continue                    # story_id と中身が別の話題
        used.add(sid)
        points.append(text[:40])
        says.append(re.sub(r"な?のだ$", "", say))
        shows.append(re.sub(r"な?のだ$", "", show))
    if lead.story_id not in used:
        text = told[lead.story_id].replace("/", " ")
        points, says, shows = [text[:40], *points[:2]], ["今日のトップニュース", *says[:2]], \
            ["今日のトップニュース", *shows[:2]]
    for genre in genres:
        if len(points) >= 3:
            break
        points.append(f"{genre}のニュース")
        says.append(f"{genre}のニュース")
        shows.append(f"{genre}のニュース")
    intro = f"今日のポイントは{len(points)}つなのだ。"
    whole = [intro + "".join(f"{i}つめは、{t}なのだ。" for i, t in enumerate(rows, start=1))
             for rows in (says, shows)]
    looks = raw.get("visuals") if isinstance(raw, dict) else None
    return {**_say({"speech": whole[0], "caption": whole[1], "visuals": looks}),
            "kind": "overview", "points": points}


def _sort_more(sections: list[dict], top: dict | None, cands: list[Candidate],
               used: set[str]) -> None:
    """読み上げない話題を、分野の合う動画の「ほかにも」へ入れる。1件も落とさない。

    合う動画が無い話題は、トップの動画（いろいろな話題を載せる場所）へ。トップが無い日は最後の動画へ。
    """
    by_id = {c.story_id: c for c in cands}
    kinds = [script_check.genre_kinds(s["genre"]) for s in sections]
    wants = [s.pop("_wants") for s in sections]
    asked: dict[str, int] = {}
    for i, ids in enumerate(wants):
        for sid in ids:
            asked.setdefault(sid, i)
    order = [sid for ids in wants for sid in ids if sid in by_id] + [c.story_id for c in cands]
    for sid in dict.fromkeys(order):
        if sid in used:
            continue
        used.add(sid)
        cand, at = by_id[sid], asked.get(sid)
        kind = script_check.topic_kind(_titles(cand), cand.code, cand.category)
        fits = [i for i, k in enumerate(kinds) if kind and kind in k]
        if fits:
            home = sections[at if at in fits else fits[0]]
        elif at is not None and not kinds[at]:
            home = sections[at]             # 分野の分からない名前の動画は、AI の仕分けに任せる
        else:
            home = top or sections[-1]         # どちらかは必ずある
        home["more"].append({"story_id": sid, "title": cand.title})


def parse_script(raw: str, cands: list[Candidate], problems: list[str] | None = None) -> dict:
    """Gemini の返した台本を検証し、動画ごとの形 {"shorts": [...]} に整える。純粋関数。

    崩れていたら ValueError。動画1本は {"kind", "genre", "parts", "entries", "more"}。
    - 一覧に無い story_id の項目は捨てる（作り話を出さない）
    - 元記事に無い会社名を言う場面は使わない。セールの話題は読み上げない
    - 一覧の話題は、読み上げか「ほかにも」のどこかに必ず1回入れる（本人の方針: 漏らさず受け取る）

    `problems` を渡すと、指示どおりでなかった点を書き足す（書き直しの依頼に使う）。
    """
    problems = problems if problems is not None else []
    m = re.search(r"\{.*\}", (raw or "").strip(), re.S)
    if not m:
        raise ValueError("台本の JSON が見つからない")
    data = load_json(m.group(0))
    by_id = {c.story_id: c for c in cands}
    used: set[str] = set()

    def scene(kind: str, part: Any, sources: list[Candidate]) -> dict:
        out = {"kind": kind, **_say(part)}
        out["kind"] = kind
        out["number"] = grounded_number(out["number"], sources)
        return out

    def true_to(part: dict, cand: Candidate, where: str) -> bool:
        """会社名と数字が元記事にあるか。会社名が違う場面は使わせない。"""
        names = script_check.wrong_names(_said(part), _source(cand))
        if names:
            problems.append(f"{where}: {'・'.join(names)} は {cand.story_id} の題名と本文に出てこない。"
                            "別の話題と混ざっている")
        # 要点の語は字幕から切り出すことがあり、「以上」などが落ちる。数字は文の方で見る
        odd = script_check.wrong_numbers(_said({**part, "keys": []}), _source(cand))
        if odd:
            problems.append(f"{where}: 数字 {'・'.join(dict.fromkeys(odd))} が {cand.story_id} の題名と本文に無い")
        return not names

    def check_length(part: dict, where: str, least: int) -> None:
        said = split_sentences(part["speech"])
        if len(said) < least:
            problems.append(f"{where}: speech が{len(said)}文しか無い。{least}文にする")
        elif len(part["speech"]) < MIN_SPEECH:
            problems.append(f"{where}: speech が短く中身が無い。本文の具体的な事実を入れる")
        if any(len(x) > MAX_SENTENCE_LENGTH for x in said):
            problems.append(f"{where}: {MAX_SENTENCE_LENGTH}字を超える文がある。2文に分ける")

    top = data.get("top") if isinstance(data.get("top"), dict) else {}
    top_short = None
    lead = by_id.get(str(top.get("story_id")))
    if lead is not None and script_check.is_sale(_titles(lead)):
        problems.append(f"top: {lead.story_id} はセールの話題。別の話題にする")
        lead = None
    if lead is None:
        problems.append("top: 一覧にある story_id の話題を1つ選ぶ")
    else:
        beats = [b for b in (scene("item", b, [lead]) for b in _rows(top.get("beats")))
                 if b["headline"] and b["speech"]][:MAX_ITEMS]
        if len(beats) < 3:
            problems.append(f"top の beats: {len(beats)}場面しか無い。3場面にする")
        for i, beat in enumerate(beats, start=1):
            check_length(beat, f"top の beats {i}", 2)
        beats = [b for i, b in enumerate(beats, start=1) if true_to(b, lead, f"top の beats {i}")]
        hook = scene("hook", top.get("hook"), [lead])
        good = bool(hook["headline"] and hook["speech"]) and true_to(hook, lead, "top の hook")
        if beats and good:
            used.add(lead.story_id)
            top_short = {"kind": "top", "genre": "今日のトップ", "parts": [hook] + beats,
                         "entries": [_entry(top, beats[0]["caption"])], "more": []}
        else:
            problems.append("top: hook か beats が使えない。story_id の本文どおりに書き直す")

    sections: list[dict] = []
    for sec in _rows(data.get("sections")):
        if not isinstance(sec, dict):
            continue
        genre = str(sec.get("genre") or "ニュース").strip()[:MAX_GENRE]
        items, entries = [], []
        rows = [x for x in _rows(sec.get("items")) if isinstance(x, dict)]
        for item in rows:
            sid = str(item.get("story_id"))
            if sid not in by_id or sid in used or len(items) >= MAX_ITEMS:
                continue                        # 一覧にある話題なら、下で「ほかにも」へ入る
            where = f"{genre} の items {sid}"
            if script_check.is_sale(_titles(by_id[sid])):
                problems.append(f"{where}: セールの話題。more へ移し、別の話題を選ぶ")
                continue
            part = scene("item", item, [by_id[sid]])
            if not part["headline"] or not part["speech"]:
                problems.append(f"{where}: headline か speech が空")
                continue
            if not true_to(part, by_id[sid], where):
                continue
            check_length(part, where, 2)
            used.add(sid)
            items.append(part)
            entries.append(_entry(item, part["caption"]))
        if not items:
            continue                            # 読み上げる話題が無い分野は動画にしない
        if len(items) < 3 and len(cands) >= 30:     # 話題の少ない日は、少なくてよい
            problems.append(f"{genre}: items が{len(items)}件しか無い。合う話題があれば3件にする")
        first, about = items[0], by_id[entries[0]["story_id"]]
        hook = scene("hook", sec.get("hook"), [about])
        # 1件目が使えず入れ替わった日の hook は、消えた話題のことを言っている
        kept = str(rows[0].get("story_id")) == about.story_id
        if not (kept and hook["headline"] and hook["speech"] and true_to(hook, about, f"{genre} の hook")):
            hook = {**_say({"headline": first["headline"], "emphasis": first["emphasis"],
                            "number": first["number"], "visuals": first["visuals"][:1],
                            "speech": f"まずは、{genre}のニュースなのだ。"}), "kind": "hook"}
        elif script_check.covered(first["speech"], hook["speech"]) > 0.6:
            problems.append(f"{genre}: items の1件目が hook の言い直し。hook に無い中身を話す")
        elif not script_check.covered(hook["headline"] + hook["caption"], _source(about) + _said(first)):
            problems.append(f"{genre}: hook が items の1件目と別の話題になっている")
        if first["number"] == hook["number"]:
            first["number"] = ""                # 同じ数字を続けて大きく出さない
        wants = [str(x.get("story_id") if isinstance(x, dict) else x)
                 for group in ("items", "more") for x in _rows(sec.get(group))]
        sections.append({"kind": "genre", "genre": genre, "parts": [hook] + items,
                         "entries": entries, "more": [], "_wants": wants})
    if not sections:
        if not top_short:
            raise ValueError("台本に話題が無い")
        problems.append("sections: 使える分野の動画が無い")       # トップの1本だけでも出す

    # 本数が多すぎたら、後ろの分野をたたむ。話題は下で残りの分野の「ほかにも」へ入る
    room = MAX_SHORTS - (1 if top_short else 0)
    for sec in sections[room:]:
        used -= {e["story_id"] for e in sec["entries"]}
    sections = sections[:room]
    _sort_more(sections, top_short, cands, used)

    if top_short:
        # 長い動画は後ろの話題を省くことがある（LAST_ITEM）。必ず話す前の方だけを予告する
        told = {e["story_id"]: p["headline"] for s in sections
                for e, p in list(zip(s["entries"], s["parts"][1:]))[:2]}
        told[lead.story_id] = top_short["parts"][0]["headline"]
        raw_points = top.get("overview")
        rows = _rows(raw_points.get("points") if isinstance(raw_points, dict) else None)
        ids = [str(r.get("story_id")) if isinstance(r, dict) else "" for r in rows]
        if len(ids) != 3 or any(i not in told for i in ids):
            problems.append("overview: points は、top と、各分野の items の1〜2件目の story_id で3つにする")
        top_short["parts"].insert(1, _overview(raw_points, told, lead,
                                               [s["genre"] for s in sections], by_id))

    shorts = ([top_short] if top_short else []) + sections
    for i, item in enumerate(shorts):
        if i + 1 < len(shorts):
            genre = shorts[i + 1]["genre"]
            say, head, emphasis = f"次は、{genre}なのだ。", f"次は/{genre}", genre
        else:
            say, head, emphasis = "今日のニュースは以上なのだ。", "また/明日なのだ", "明日"
        item["parts"].append({**_say({"headline": head, "emphasis": emphasis, "speech": say}),
                              "kind": "next"})
    return {"shorts": shorts}


def story_ids(script: dict) -> list[str]:
    """台本に入っている話題。読み上げと「ほかにも」の両方。純粋関数。"""
    return [x["story_id"] for s in script["shorts"] for x in s["entries"] + s["more"]]


def count_stories(script: dict) -> int:
    return len(story_ids(script))


#: 指示どおりでない台本を書き直させる回数の上限
MAX_REWRITES = 2


def write_script(llm, cands: list[Candidate], *, date_str: str, profile: str = "",
                 topics: list[str] | None = None, until: float | None = None) -> dict:
    """台本を書かせ、検査で見つけた点を返して書き直させる。直した中で一番ましなものを使う。

    返す台本には、残った指摘（problems）と応答したモデル（model）も入れる。
    `until`（monotonic）を過ぎたら書き直しは頼まず、手元の台本で進む。
    """
    def cost(script: dict, problems: list[str]) -> int:
        """小さいほどよい。指摘が減っても、トップや話題が消えた台本は選ばない。"""
        told = sum(p["kind"] == "item" for s in script["shorts"] for p in s["parts"])
        return (len(problems) + 3 * max(0, 12 - told)        # トップ3場面＋3分野×3件
                + (0 if script["shorts"][0]["kind"] == "top" else 10))

    prompt = build_script_prompt(cands, date_str=date_str, profile=profile)
    if topics:
        prompt += "\n\n--- TOPICS（既にある主題名） ---\n" + "、".join(topics)
    best = None
    ask = prompt
    for _ in range(1 + MAX_REWRITES):
        if best is not None and until is not None and time.monotonic() > until:
            break
        problems: list[str] = []
        try:
            raw = llm.complete(ask, "short")
            script = parse_script(raw, cands, problems)
        except Exception:
            if best is None:
                raise                   # 1回目から書けないときは、呼び出し側のやり直しに任せる
            break
        if best is None or cost(script, problems) < cost(best, best["problems"]):
            best = {**script, "problems": problems, "model": str(getattr(llm, "last_model", "") or "")}
        if not problems:
            break
        ask = (prompt + "\n\n--- 前回の台本 ---\n" + raw + "\n\n--- 直す所 ---\n"
               + "\n".join(f"- {p}" for p in problems[:30])
               + "\n\n直す所だけを直し、ほかはそのまま、台本の JSON 全体をもう一度返してください。")
    return best


# ---- 声 ----------------------------------------------------------------------

#: カタカナ語の間の「・」。VOICEVOX はここで止まり、名前の途中に間が空く（試作2で 2.4 秒）
_KATAKANA_DOT = re.compile(r"(?<=[ァ-ヶー])[・･](?=[ァ-ヶー])")


def speech_text(text: str) -> str:
    """読み上げ前の整え。名前の途中の「・」を取る。純粋関数。"""
    return _KATAKANA_DOT.sub("", text or "")


def split_sentences(text: str) -> list[str]:
    """字幕と声の単位（文）に分ける。純粋関数。"""
    parts = re.split(r"(?<=[。！？!?])", text or "")
    return [p.strip() for p in parts if p.strip()]


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def even_speed(query: dict, *, rate: float, low: float = 1.0, high: float = 1.8) -> float:
    """1秒あたりのモーラ数が `rate` になる速さ。文ごとの速さのばらつきを消す。純粋関数。

    VOICEVOX は語によって読む速さが違い、同じ speedScale でも文ごとに速く・遅く
    聞こえる（試作2、本人の指摘「読み方の速度がおかしい」）。
    """
    moras = [m for p in query.get("accent_phrases") or [] for m in p.get("moras") or []]
    secs = sum((m.get("consonant_length") or 0.0) + (m.get("vowel_length") or 0.0) for m in moras)
    if not moras or secs <= 0:
        return low
    return max(low, min(high, rate * secs / len(moras)))


def pause_times(query: dict) -> list[float]:
    """読点などの間が終わる時刻（声の頭からの秒）。読点で字幕と絵を替えるのに使う。純粋関数。"""
    speed = float(query.get("speedScale") or 1.0)
    scale = float(query.get("pauseLengthScale", 1.0))
    t = float(query.get("prePhonemeLength") or 0.0)
    out = []
    for phrase in query.get("accent_phrases") or []:
        for mora in phrase.get("moras") or []:
            t += (mora.get("consonant_length") or 0.0) + (mora.get("vowel_length") or 0.0)
        if phrase.get("pause_mora"):
            t += (phrase["pause_mora"].get("vowel_length") or 0.0) * scale
            out.append(t / speed)
    return out


class VoicevoxVoice:
    """VOICEVOX ENGINE（無料）。既定はずんだもん（ノーマル、3番）。

    PC では VOICEVOX を起動しておく。Actions では Docker の
    voicevox/voicevox_engine を立てる（morning.yml）。
    使ったら動画と投稿に「VOICEVOX:ずんだもん」と書く（利用規約）。
    """

    name = "voicevox"

    def __init__(self, url: str = "http://127.0.0.1:50021", speaker: int = 3,
                 rate: float = 9.6, intonation: float = 1.15, pause: float = 0.25) -> None:
        self.url = url.rstrip("/")
        self.speaker = speaker
        self.rate = rate                # 1秒あたりのモーラ数（ニュースの読みで 7〜8。ショートは速め）
        self.intonation = intonation
        self.pause = pause              # 読点などの間の長さの倍率
        self.pauses: dict[str, list[float]] = {}   # 読んだ文（書き出し先）ごとの読点の時刻。2本同時に使う

    def _post(self, path: str, params: dict, body: bytes | None = None) -> bytes:
        query = urllib.parse.urlencode(params)
        req = urllib.request.Request(f"{self.url}{path}?{query}", data=body or b"",
                                     method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as res:
            return res.read()

    def wait_ready(self, seconds: float = 240.0) -> None:
        end = time.monotonic() + seconds
        while True:
            try:
                with urllib.request.urlopen(f"{self.url}/version", timeout=5):
                    return
            except Exception:  # noqa: BLE001 - 起動待ち
                if time.monotonic() > end:
                    # もう十分待った。やり直してまた待つと、代わりの一覧まで遅れる
                    raise NonRetryable("VOICEVOX ENGINE に繋がりません")
                time.sleep(3)

    def synth(self, text: str, out: Path) -> float:
        query = json.loads(self._post("/audio_query",
                                      {"text": speech_text(text), "speaker": self.speaker}))
        query.update(speedScale=even_speed(query, rate=self.rate),
                     intonationScale=self.intonation, pauseLengthScale=self.pause,
                     prePhonemeLength=0.02, postPhonemeLength=0.04)
        self.pauses[str(out)] = pause_times(query)
        wav = self._post("/synthesis", {"speaker": self.speaker},
                         json.dumps(query).encode("utf-8"))
        out.write_bytes(wav)
        return wav_seconds(out)


def make_voice(config) -> Any:
    kind = str(config.get("short.voice", "voicevox"))
    if kind == "voicevox":
        return VoicevoxVoice(url=str(os.environ.get("VOICEVOX_URL")
                                     or config.get("short.voicevox_url", "http://127.0.0.1:50021")),
                             speaker=int(config.get("short.voicevox_speaker", 3)),
                             rate=float(config.get("short.voicevox_rate", 9.6)),
                             pause=float(config.get("short.voicevox_pause", 0.25)))
    # 有料の音声（ElevenLabs・Gemini の音声合成・vidIQ など）は使わない（本人の方針: 基本は無料）
    raise ValueError(f"使えない音声: {kind}")


# ---- 場面と時刻 --------------------------------------------------------------

#: 声と声の間（秒）。続きの文は詰め、話題が変わるところだけ少し空ける。一律だと
#: 区切りが分からず、長すぎると「謎の間」になる（試作2、本人の指摘）
GAP_SENTENCE = 0.02
GAP_TOPIC = 0.12
TAIL = 0.4
#: ここを過ぎたら次の話題に入らず締める（秒）。ふつうは30秒前後。話題はスレッドの一覧に残る
LAST_ITEM = 50.0


@dataclass
class Cue:
    """字幕1つ分。start / end は秒。key は上の段に大きく出す要点の語。"""
    text: str
    start: float
    end: float
    key: str = ""


KINDS = ("hook", "overview", "item", "next")


@dataclass
class Beat:
    """画面の1場面。kind: hook | overview | item | next"""
    kind: str
    start: float
    end: float
    data: dict
    index: int = 0           # 話題の番号（1始まり）。item 以外は 0
    marks: list[float] = field(default_factory=list)   # 文ごとの読み始め（場面の頭からの秒）
    cuts: list[tuple[float, int, int]] = field(default_factory=list)   # 絵の切り替え（秒, 何文目, 文の中の何番目）


#: 1つの絵と字幕を出しておく長さの下限と、分けはじめる長さ（秒）
SHOT_MIN = 1.3
SHOT_LONG = 3.2


def split_shots(say: str, show: str, secs: float, pauses: list[float]) -> list[tuple[str, float]]:
    """長い文を読点で区切り、(字幕, 文の頭からの秒) の列にする。純粋関数。

    1文が5〜7秒あると、絵も字幕も変わらず画面が止まって見える（2026-12-20 の初回）。
    声は1文のまま続けて読み、字幕と絵だけを読点で替える。
    """
    said, shown = re.findall(r"[^、]+、?", say), re.findall(r"[^、]+、?", show)
    if secs < SHOT_LONG or len(said) < 2 or len(said) != len(shown):
        return [(show, 0.0)]
    if len(pauses) == len(said) - 1:
        starts = [0.0, *pauses]
    else:                               # 声の側の読点の時刻が分からないときは、字数で見積もる
        starts = [secs * len("".join(said[:i])) / len(say) for i in range(len(said))]
    out: list[tuple[str, float]] = []
    for text, at in zip(shown, starts):
        if out and (at - out[-1][1] < SHOT_MIN or secs - at < SHOT_MIN):
            out[-1] = (out[-1][0] + text, out[-1][1])
        else:
            out.append((text, at))
    return out



def build_timeline(short: dict, voice, work: Path
                   ) -> tuple[list[Beat], list[Cue], list[tuple[Path, float]], float]:
    """動画1本の台本を文ごとに読み上げ、場面と字幕の時刻を決める。"""
    beats: list[Beat] = []
    cues: list[Cue] = []
    clips: list[tuple[Path, float]] = []
    t = 0.0
    n = index = 0
    for pos, part in enumerate(short["parts"]):
        if part["kind"] == "item" and index and t > LAST_ITEM:
            continue
        start = t
        marks: list[float] = []
        cuts: list[tuple[float, int, int]] = []
        spoken = split_sentences(part["speech"])
        shown = split_sentences(part["caption"])
        if len(shown) != len(spoken):
            shown = spoken
        keys = part.get("keys") or [""] * len(spoken)
        for i, (say, show, key) in enumerate(zip(spoken, shown, keys)):
            if i:
                t += GAP_SENTENCE
            n += 1
            path = work / f"v{n:03d}.wav"
            secs = voice.synth(say, path)
            clips.append((path, t))
            marks.append(t - start)
            shots = [(show, 0.0)]
            if part["kind"] != "overview":      # ポイントの画面は、1文ごとに札が増えるので分けない
                shots = split_shots(say, show, secs, getattr(voice, "pauses", {}).get(str(path), []))
            hit = next((j for j, (text, _) in enumerate(shots) if key and key in text), 0)
            for j, (text, at) in enumerate(shots):
                end = shots[j + 1][1] if j + 1 < len(shots) else secs
                cues.append(Cue(text, t + at, t + end, key if j == hit and part["kind"] == "item" else ""))
                cuts.append((t + at - start, i, j))
            if len(shots) == 1 and secs >= SHOT_LONG and part["kind"] != "overview":
                cuts.append((t + secs / 2 - start, i, 1))     # 読点の無い長い文は、絵だけ途中で替える
            t += secs
        t += TAIL if pos == len(short["parts"]) - 1 else GAP_TOPIC
        if part["kind"] == "item":
            index += 1
        beats.append(Beat(part["kind"], start, t, part,
                          index if part["kind"] == "item" else 0, marks, cuts))
    return beats, cues, clips, t


# ---- 映像 --------------------------------------------------------------------

def _esc(text: Any) -> str:
    return html_lib.escape(str(text or ""))


def caption_html(text: str) -> str:
    """字幕の HTML。小さい「っ」や「ー」の前と「のだ」の途中で改行させない（試作「は／っきり」）。純粋関数。

    Chrome の文節での折り返しは、まれに語の途中で切る。改行を禁じる見えない文字を挟む。
    """
    return re.sub(r"(?=[っゃゅょぁぃぅぇぉッャュョァィゥェォー])|(?<=の)(?=だ)", "\u2060", _esc(text))


def caption_size(text: str) -> int:
    """字幕の文字の大きさ（px）。下の絵に重ならないよう3行に収める。純粋関数。"""
    # 文節で折り返すので、行の終わりに2〜3字ぶんの空きが出る
    return int(max(38, min(54, 960 / (text_width(text) / 3 + 2.5))))


def text_width(text: str) -> float:
    """文字の幅の目安（全角を1）。純粋関数。"""
    import unicodedata
    return sum(1.0 if unicodedata.east_asian_width(ch) in "WF" else 0.62 for ch in text or "")


def fit_size(text: str, *, width: float = 960, largest: int = 140, smallest: int = 72,
             emphasis: str = "") -> int:
    """1行に収まる文字の大きさ（px）。塊の途中で折り返さない（試作2「PayPayクー/ポン」）。"""
    w = text_width(text) + (0.12 * text_width(emphasis) if emphasis and emphasis in text else 0)
    if w <= 0:
        return largest
    return int(max(smallest, min(largest, width / w)))


def _pop_words(text: str, emphasis: str, k0: float, step: float = 0.16, *,
               width: float = 960, largest: int = 140) -> str:
    """見出し。1字ずつ大きく飛び込んで収まる。「/」が塊の切れ目。大事な語は色を変える。純粋関数。"""
    out = []
    # 塊は2つまで。3行になると枠から出て、上の札や下の字幕に重なる
    chunks = [c.replace("/", " ") for c in (text or "").split("/", 1) if c.strip()] or [text or ""]
    for j, chunk in enumerate(chunks):
        chunk = chunk.strip()
        at = chunk.find(emphasis) if emphasis else -1
        chars = []
        for c, ch in enumerate(chunk):
            tag = "em" if at >= 0 and at <= c < at + len(emphasis) else "i"
            chars.append(f'<{tag} style="--c:{c}">{_esc(ch) if ch != " " else "&nbsp;"}</{tag}>')
        inner = "".join(chars)
        size = fit_size(chunk, emphasis=emphasis, width=width, largest=largest, smallest=44)
        out.append(f'<span class="fly" style="--k:{k0 + step * j:.2f}s;font-size:{size}px">{inner}</span>')
    return "".join(out)          # 塊は縦に並ぶ（h1 が縦の flex）


def _pop_line(cls: str, text: str, k: float, *, width: float, largest: int, smallest: int) -> str:
    """1行を弾ませて出す。空なら何も出さない。純粋関数。"""
    if not text:
        return ""
    size = fit_size(text, width=width, largest=largest, smallest=smallest)
    return f'<div class="{cls} pop" style="--k:{k:.2f}s;font-size:{size}px">{_esc(text)}</div>'


def ticker_slots(titles: list[str], start: float, end: float, *,
                 min_each: float = 1.6) -> list[tuple[list[str], float, float]]:
    """「ほかにも」の見出しを、動画の間に1つずつ（多ければ重ねて）出す時刻。純粋関数。"""
    if not titles or end <= start:
        return []
    span = end - start
    per = max(1, math.ceil(len(titles) * min_each / span))
    groups = [titles[i:i + per] for i in range(0, len(titles), per)]
    each = span / len(groups)
    return [(g, start + i * each, start + (i + 1) * each) for i, g in enumerate(groups)]


def _theme_css(theme: tuple[str, str, str]) -> str:
    return f"--bg:{theme[1]};--ink:{theme[2]}"


def build_html(short: dict, beats: list[Beat], cues: list[Cue], *, date_label: str,
               total: float, number: int = 1, count: int = 1, credit: str = CREDIT) -> str:
    """動画1本分の HTML。時刻は CSS アニメーションの遅れ（delay）で表す。純粋関数。

    撮影側はアニメーションを止め、1コマごとに currentTime を進めて撮る。
    `number` / `count` は、その日の何本目か。
    """
    layers: list[str] = []
    blocks: list[str] = []
    stages: list[str] = []
    shown = 0
    n_items = sum(b.kind == "item" for b in beats)

    for i, b in enumerate(beats):
        style = f"--s:{b.start:.3f}s;--d:{b.end - b.start:.3f}s"
        d = b.data
        # 1文ごと（長い文は読点ごと）に背景と下段の絵を変える（参考の動画は約2秒ごと）。
        # 動画ごとに始まりの色もずらす
        cuts = b.cuts or [(0.0, 0, 0)]
        ends = [c[0] for c in cuts[1:]] + [b.end - b.start]
        looks = d.get("visuals") or []
        for (a, j, step), z in zip(cuts, ends):
            theme = THEMES[(number * 3 + shown) % len(THEMES)]
            shown += 1
            layers.append(f'<div class="bg {theme[0]}" style="--s:{b.start + a:.3f}s;--d:{z - a:.3f}s;'
                          f'{_theme_css(theme)}"></div>')
            if j < len(looks):
                steps = sum(c[1] == j for c in cuts)
                stages.append(visuals_mod.stage_html(visuals_mod.step_of(looks[j], step, steps),
                                                     b.start + a, z - a))
        layers.append(f'<div class="ring" style="{style}"></div>')
        num = d.get("number") or ""
        if b.kind == "overview":
            marks = b.marks[1:] + [0.0] * 3      # ポイントは、それを読む文の頭で出す（1文目は導入）
            cards = "".join(
                f'<li class="pop" style="--k:{max(0.2, marks[j]):.2f}s;'
                f'font-size:{fit_size(p, width=720, largest=66, smallest=36)}px">'
                f'<i>{j + 1}</i>{_esc(p)}</li>'
                for j, p in enumerate(d["points"]))
            blocks.append(f"""
<section class="scene overview" style="{style}">
  <div class="otitle pop" style="--k:0.05s">今日のポイント</div>
  <ol class="cards">{cards}</ol>
</section>""")
        elif b.kind == "item":
            # 見出し → 数字 → 補足の順に足していく（同じ画面のまま止めない）
            later = b.marks[1] if len(b.marks) > 1 else 1.2
            blocks.append(f"""
<section class="scene item" style="{style}">
  <div class="idx pop" style="--k:0.0s">{b.index}<small>/{n_items}</small></div>
  <div class="card">{_pop_line("num", num, 0.35, width=760, largest=150, smallest=90)}
    <h1>{_pop_words(d["headline"], d["emphasis"], 0.04, width=800, largest=92 if num else 130)}</h1>
    {_pop_line("note", d.get("note") or "", later, width=780, largest=50, smallest=32)}</div>
</section>""")
        else:
            blocks.append(f"""
<section class="scene {b.kind}" style="{style}">
  {_pop_line("num", num, 0.0, width=740, largest=190, smallest=110)}
  <h1>{_pop_words(d["headline"], d["emphasis"], 0.0, 0.14, width=940, largest=155 if num else 180)}</h1>
</section>""")

    tickers = "".join(
        f'<div class="tick" style="--s:{a:.3f}s;--d:{z - a:.3f}s"><b>ほかにも</b><div>'
        + "".join(f'<p style="font-size:{fit_size(t, width=730, largest=38, smallest=22)}px">{_esc(t)}</p>'
                  for t in group) + "</div></div>"
        for group, a, z in ticker_slots([m["title"] for m in short["more"]], 0.0, total))
    caps = []
    for i, c in enumerate(cues):
        # 次の字幕まで出したままにする（字幕の無い一瞬を作らない）
        end = cues[i + 1].start if i + 1 < len(cues) else total
        style = f"--s:{c.start:.3f}s;--d:{end - c.start:.3f}s"
        caps.append(f'<div class="cap" style="{style};font-size:{caption_size(c.text)}px">'
                    f'{caption_html(c.text)}</div>')
        if c.key:
            caps.append(f'<div class="key" style="{style}">'
                        + _pop_line("word", c.key, 0.12, width=860, largest=92, smallest=48) + "</div>")
    css = (Path(__file__).resolve().parent.parent / "templates" / "short.css").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>{css}</style></head><body>
<div class="frame">
  {''.join(layers)}
  {''.join(stages)}
  <div class="topbar"><span class="chip">{_esc(short["genre"])}</span><span class="chip sub">{_esc(date_label)} ・ {number}/{count}本目</span></div>
  {''.join(blocks)}
  <div class="ticker">{tickers}</div>
  <div class="captions">{''.join(caps)}</div>
  <div class="credit">{_esc(credit)}</div>
  <div class="progress"><i style="--d:{total:.3f}s"></i></div>
</div></body></html>"""


def take_frame(page, *, tries: int = 5, wait: float = 0.3) -> bytes:
    """1コマ撮る。撮影はまれに失敗する（2026-12-19、2本同時の試作で約6千コマに1回）。

    1コマのために数分の撮影を最初からやり直さないよう、そのコマだけ撮り直す。
    """
    for left in range(tries - 1, -1, -1):
        try:
            return page.screenshot(type="jpeg", quality=90)
        except Exception as e:  # noqa: BLE001 - 最後の1回はそのまま投げる
            if not left:
                raise
            print(f"[撮り直し] 動画の1コマ: {type(e).__name__}", file=sys.stderr, flush=True)
            time.sleep(wait)
    raise AssertionError("ここには来ない")


def capture_video(html: str, total: float, audio: Path, out: Path, work: Path,
                  *, fps: int = FPS, crf: int = 24, deadline: float | None = None) -> Path:
    """1コマずつ撮って ffmpeg へ流し、音声と合わせる。`deadline`（monotonic）を過ぎたらやめる。"""
    from playwright.sync_api import sync_playwright

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg が見つかりません")
    page_path = work / "short.html"
    page_path.write_text(html, encoding="utf-8")
    frames = int(math.ceil(total * fps))
    cmd = [ffmpeg, "-y", "-loglevel", "error",
           "-f", "image2pipe", "-framerate", str(fps), "-c:v", "mjpeg", "-i", "-",
           "-i", str(audio),
           "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    # ffmpeg が受け取らなくなると書き込みで止まる。期限で ffmpeg を止めれば抜けられる
    killer = None
    if deadline is not None:
        killer = threading.Timer(max(0.0, deadline - time.monotonic()), proc.kill)
        killer.daemon = True
        killer.start()
    try:
        if deadline is not None and time.monotonic() > deadline:
            raise NonRetryable("動画の撮影が時間切れ")
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--disable-gpu"])
            try:
                page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
                page.set_default_timeout(15000)
                page.goto(page_path.resolve().as_uri())
                page.evaluate("document.fonts.ready")
                page.evaluate("document.getAnimations().forEach(a => a.pause())")
                for i in range(frames):
                    if deadline is not None and time.monotonic() > deadline:
                        raise NonRetryable("動画の撮影が時間切れ")
                    ms = i * 1000.0 / fps
                    page.evaluate(
                        "ms => document.getAnimations().forEach(a => a.currentTime = ms)", ms)
                    proc.stdin.write(take_frame(page))
            finally:
                browser.close()
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass                # ffmpeg が先に終わっている。下の終了コードで分かる
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
        if killer is not None:
            killer.cancel()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg が失敗しました（{proc.returncode}）")
    return out


def _ffmpeg(*args: str) -> None:
    """音の処理。ふつうは数秒。終わらないことがあったので（2026-12-19）、打ち切って1回だけやり直す。"""
    cmd = [shutil.which("ffmpeg"), "-nostdin", "-y", "-loglevel", "error", *args]
    try:
        subprocess.run(cmd, check=True, timeout=60)
    except subprocess.TimeoutExpired:
        subprocess.run(cmd, check=True, timeout=120)


def mix_audio(clips: list[tuple[Path, float]], total: float, out: Path, *,
              sounds: list[tuple[Path, float, float]] = (), bgm: Path | None = None,
              sfx_db: float = -6.0, bgm_db: float = -10.0) -> Path:
    """声・効果音・BGM を1本にする。全体は YouTube の目安 -14 LUFS。

    先に声だけを -16 LUFS にそろえ、効果音と BGM の大きさは声との差（dB）で決める。
    BGM は声がある間だけさらに下げ、間で戻す。声が埋もれず、黙った所も寂しくならない。
    """
    def place(files, first: int = 0) -> tuple[list[str], list[str], str]:
        inputs, filters = [], []
        for i, (clip, start, gain) in enumerate(files, first):
            inputs += ["-i", str(clip)]
            ms = int(start * 1000)
            filters.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,volume={gain:.1f}dB,"
                           f"adelay={ms}|{ms}[a{i}]")
        names = "".join(f"[a{i}]" for i in range(first, first + len(files)))
        return inputs, filters, f"{names}amix=inputs={len(files)}:normalize=0,apad=whole_dur={total:.3f},atrim=0:{total:.3f}"

    voice = out.with_name("voice-only.wav")
    inputs, filters, mix = place([(c, at, 0.0) for c, at in clips])
    _ffmpeg(*inputs, "-filter_complex", ";".join([*filters, f"{mix},loudnorm=I=-16:TP=-2:LRA=11,aresample=48000[out]"]),
            "-map", "[out]", str(voice))

    level = -16.0 - sfx_mod.BASE_LUFS
    inputs, filters, buses = ["-i", str(voice)], ["[0:a]asplit[say][key]"], ["[say]"]
    if bgm:
        # 繰り返しは先に有限の長さで書き出す（終わりのない入力を混ぜると、まれに ffmpeg が止まらなくなる）
        looped = out.with_name("bgm-loop.wav")
        _ffmpeg("-stream_loop", "-1", "-i", str(bgm), "-t", f"{total:.3f}", "-ar", "48000", str(looped))
        inputs += ["-i", str(looped)]
        filters.append(f"[1:a]aresample=48000,atrim=0:{total:.3f},volume={level + bgm_db:.1f}dB,"
                       f"afade=t=out:st={max(0.0, total - 0.9):.3f}:d=0.9[music]")
        filters.append("[music][key]sidechaincompress=threshold=0.03:ratio=2.5:attack=25:release=260[bed]")
        buses.append("[bed]")
    else:
        filters.append("[key]anullsink")
    if sounds:
        more, rows, mix = place([(f, at, level + sfx_db + gain) for f, at, gain in sounds], 2 if bgm else 1)
        inputs += more
        filters += [*rows, f"{mix}[fx]"]
        buses.append("[fx]")
    filters.append(f"{''.join(buses)}amix=inputs={len(buses)}:normalize=0:duration=first,volume=1.6dB,"
                   "alimiter=limit=0.84:level=false[out]")
    _ffmpeg(*inputs, "-filter_complex", ";".join(filters), "-map", "[out]", "-ar", "48000", "-ac", "2", str(out))
    return out


def make_video(short: dict, voice, out: Path, *, date_str: str,
               number: int = 1, count: int = 1, deadline: float | None = None) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="morning-short-"))
    try:
        beats, cues, clips, total = build_timeline(short, voice, work)
        audio = mix_audio(clips, total, work / "voice.wav",
                          sounds=[c for c in sfx_mod.cues_for(beats) if c[1] < total],
                          bgm=sfx_mod.bgm_for(short["genre"]))
        y, m, d = date_str.split("-")
        html = build_html(short, beats, cues, total=total, date_label=f"{int(m)}/{int(d)}",
                          number=number, count=count)
        return capture_video(html, total, audio, out, work, deadline=deadline)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---- 知識（良いものを Vault の知識ノートへ） --------------------------------

def knowledge_entries(script: dict, cands: list[Candidate], *, date_str: str) -> list:
    """動画で紹介した話題を、知識ノートの項目にする。純粋関数。"""
    from . import knowledge

    by_id = {c.story_id: c for c in cands}
    out = []
    for item in (e for s in script["shorts"] for e in s["entries"]):
        cand = by_id.get(item["story_id"])
        if cand is None or not item["facts"]:
            continue
        out.append(knowledge.Entry(
            story_id=cand.story_id, date=date_str, category=cand.code or "misc",
            topic=knowledge.clean_topic(item["topic"]) or knowledge.UNSORTED,
            headline=item["caption"] or cand.title,
            facts=list(item["facts"]), use=item["use"],
            sources=[u for u in cand.urls if safety.is_fetchable(u)], notes=list(cand.note_paths)))
    return out


# ---- 入口 --------------------------------------------------------------------

def post_text(date_str: str) -> str:
    """投稿の本文。日付だけで決まる（同じ日の二重投稿を本文で見分けるため）。"""
    y, m, d = date_str.split("-")
    return f":clapper: {int(m)}/{int(d)} のニュース総まとめ\n音声: {CREDIT}"


def _link(title: str, cand: Candidate | None) -> str:
    safe = safety.slack_escape(title[:200])
    url = cand.urls[0] if cand and cand.urls else ""
    # 1ブロックは3000字まで。長すぎる URL はリンクにしない（その分野の一覧ごと送れなくなる）
    if not safety.is_fetchable(url) or re.search(r"[|<>\s]", url) or len(url) > 1000:
        return safe
    link = f"<{url.replace('&', '&amp;')}|{safe.replace('|', '｜')}>"
    return link if len(link) <= 2000 else safe


def list_messages(script: dict, cands: list[Candidate], *, limit: int = 2800
                  ) -> list[tuple[str, list[dict]]]:
    """動画ごとの話題と元記事のリンク（スレッドへ出す）。(本文, blocks) の列。純粋関数。

    投稿の本文には入れない。本文は二重投稿の見分けに使うので日付だけで決め、
    90件分のリンクは長すぎて途中で切れるおそれがある。
    """
    by_id = {c.story_id: c for c in cands}
    out = []
    count = len(script["shorts"])
    for i, short in enumerate(script["shorts"], start=1):
        title = f"{i}/{count}本目 {safety.slack_escape(short['genre'])}"
        rows = [f"*{title}*"]
        for e in short["entries"]:
            cand = by_id.get(e["story_id"])
            rows.append("• " + _link(cand.title if cand else e["caption"], cand))
        if short["more"]:
            rows.append("*ほかにも*")
            rows += ["• " + _link(m["title"], by_id.get(m["story_id"])) for m in short["more"]]
        chunks = [""]
        for row in rows:
            if chunks[-1] and len(chunks[-1]) + len(row) + 1 > limit:
                chunks.append("")
            chunks[-1] += ("\n" if chunks[-1] else "") + row
        # verbatim: 見出しの中の URL などを Slack に自動でリンクへ変えさせない
        blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": c, "verbatim": True}}
                  for c in chunks]
        out += [(title, blocks[j:j + 40]) for j in range(0, len(blocks), 40)]   # 1通50個まで
    return out


def enabled(config) -> bool:
    return bool(config.get("short.enabled", False))


def keep_script(root: Path, date_str: str, script: dict) -> None:
    """その日の台本を state/short.json に残す（非公開側。毎日上書き）。

    出来上がりを後から確かめ、同じ台本で作り直せるようにする。台本は文字列で持つ
    （リストのままだと state の併合が前日の分と混ぜる。scripts/merge_state.py）。
    """
    try:
        path = Path(root) / "state" / "short.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"date": date_str,
                                    "script": json.dumps(script, ensure_ascii=False)},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass        # 記録が残らなくても動画は出す


def load_kept(text: str, *, date_str: str | None = None) -> tuple[str, dict]:
    """`keep_script` の記録を (日付, 台本) に戻す。日付が食い違えば ValueError。純粋関数。"""
    kept = json.loads(text)
    script = load_json(kept["script"])
    if date_str and kept["date"] != date_str:
        raise ValueError(f"台本は {kept['date']} の分で、{date_str} の動画には使えません")
    if not script.get("shorts"):
        raise ValueError("前の形の台本です。作り直してください")
    if safety.safe_date(kept["date"]) != kept["date"]:
        raise ValueError("台本の日付が正しくありません")      # 出力のファイル名に使う
    # 手で直した台本も、Gemini の返した台本と同じ検査を通す
    for short in script["shorts"]:
        short["genre"] = str(short.get("genre") or "ニュース")[:MAX_GENRE]
        for i, part in enumerate(short["parts"]):
            if part.get("kind") not in KINDS:
                raise ValueError(f"使えない場面: {part.get('kind')}")
            short["parts"][i] = {**_say(part), "kind": part["kind"]}
            if part["kind"] == "overview":
                short["parts"][i]["points"] = [str(p)[:40] for p in part.get("points") or []][:3]
    return kept["date"], script


def run_until(work, jobs: list[tuple], *, workers: int, stop: float) -> dict:
    """`work(番号, …)` を並べて動かし、終わった分だけ {番号: 結果} で返す。

    `stop`（monotonic）を過ぎたら、止まったままの仕事は待たずに戻る。スレッドは daemon に
    する（ThreadPoolExecutor は終了時に全部の仕事を待つので、1本の停止で朝の処理ごと止まる）。
    """
    waiting = list(jobs)
    made: dict = {}
    lock = threading.Lock()

    def loop() -> None:
        while True:
            with lock:
                if not waiting or time.monotonic() > stop:
                    return
                job = waiting.pop(0)
            result = work(*job)
            with lock:
                made[job[0]] = result

    threads = [threading.Thread(target=loop, daemon=True) for _ in range(min(workers, len(jobs)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, stop - time.monotonic()))
    with lock:
        return dict(made)


def time_limits(config, now: float, *, began: float | None) -> tuple[float, float]:
    """朝の処理の時間切れ（40分）で全部を失わないための2つの期限（monotonic）。純粋関数。

    last を過ぎたら次の本を作り始めない。stop を過ぎたら作りかけもやめ、できた分だけ出す。
    `began` は朝の処理の開始。収集が長引いた日は、その分だけ早く切り上げる。
    """
    last = now + 60 * float(config.get("short.budget_minutes", 22))
    stop = last + 60 * float(config.get("short.grace_minutes", 5))
    if began is not None:
        stop = min(stop, began + 60 * float(config.get("short.stop_minutes", 33)))
        last = min(last, stop - 60)
    return last, stop


def run_daily(run, state, *, shown: dict[str, list], articles_by_id: dict[str, Any],
              labels: dict[str, str]) -> list[dict]:
    """朝の処理の最後に、動画を作って一覧のチャンネルへ1通で出す。知識ノートも積む。

    出せたら投稿の結果（ts 付き）を1つ入れたリストを返す。1本も作れなければ空リスト
    （呼び出し側が従来の一覧を出す）。一部だけ作れなかった日は、作れた分を出す。
    全部の話題は元記事のリンク付きでスレッドに並べるので、動画が欠けても見出しは届く。
    """

    from . import knowledge
    from . import slack as slack_io
    from .write import reader_profile

    config = run.config
    text = post_text(run.date_str)
    existing = slack_io.already_posted(run, text)
    if existing:
        run.note_status("動画: 今日の分はすでに投稿済みです")
        return [{"ok": True, **existing}]
    cands = candidates_from(shown, articles_by_id, labels=labels,
                            story_notes=state.story_notes)
    if not cands:
        return []
    llm = run.clients.llms.get(str(config.get("short.model", "gemini")))
    if llm is None:
        run.note_status("動画: 台本を書く AI が無いため作りません")
        return []
    maker = getattr(run.clients, "video", None)        # 試験用の差し替え（モック）
    last, stop = time_limits(config, time.monotonic(), began=None if maker else _STARTED)
    if time.monotonic() > last:
        run.note_status("動画: 朝の処理が長引き、作る時間がありません")
        return []
    topics = (knowledge.topic_names(knowledge.load_index(run))
              if knowledge.enabled(config) else [])
    # 書き直しは5分まで、かつ動画を作る時間（12分）を残す。1回の依頼は最悪6分（2分×3モデル）
    until = min(time.monotonic() + 5 * 60, last - 12 * 60)
    script = run.guarded(
        lambda: write_script(llm, cands, date_str=run.date_str,
                             profile=reader_profile(config), topics=topics, until=until),
        target="Gemini（動画の台本）", impact="今日は動画の代わりに一覧を出します",
        default=None, status="動画: 台本を書けませんでした")
    if script is None:
        return []
    if maker is None:
        keep_script(config.root, run.date_str, script)     # 本番だけ（モックは本物の state に触らない）
    run.note_status(f"動画: 台本を書いたモデル {script['model'] or '不明'}"
                    + (f" / 指示どおりでない所が{len(script['problems'])}件残りました"
                       if script["problems"] else ""))
    out_dir = Path(tempfile.mkdtemp(prefix="morning-short-out-"))
    shorts = script["shorts"]
    count = len(shorts)

    def prepare_voice():
        voice = make_voice(config)
        if hasattr(voice, "wait_ready"):
            voice.wait_ready(max(0.0, min(240.0, last - time.monotonic())))
        return voice

    voice = None
    if maker is None:
        voice = run.guarded(prepare_voice, target="VOICEVOX（動画の声）",
                            impact="今日は動画の代わりに一覧を出します",
                            default=None, status="動画: 声を用意できませんでした")
        if voice is None:
            return []

    def render(number: int, short: dict) -> Path:
        out = out_dir / f"news-{run.date_str}-{number}.mp4"
        if maker is not None:
            return maker.make(short, out, date_str=run.date_str)
        return make_video(short, voice, out, date_str=run.date_str, number=number, count=count,
                          deadline=stop)

    def attempt(number: int, short: dict) -> Path:
        if time.monotonic() > last:
            raise NonRetryable("動画を作る時間が足りない")
        return render(number, short)

    def produce(number: int, short: dict) -> Path | None:
        if time.monotonic() > last:
            run.note_status(f"動画: 時間が足りず {number}本目は作りませんでした")
            return None
        return run.guarded(lambda: attempt(number, short),
                           target=f"動画の作成（{number}/{count}本目）",
                           impact="この動画は出ません。見出しはスレッドに出します",
                           default=None, status=f"動画: {number}本目を作れませんでした")

    # 1コマずつの撮影は長さの約5倍かかる。CPU が空くので同時に作る（順番は保つ）
    workers = 1 if maker is not None else max(1, int(config.get("short.workers", 2)))
    made = run_until(produce, list(enumerate(shorts, start=1)), workers=workers, stop=stop + 15)
    for number in range(1, count + 1):
        if number not in made:
            run.note_status(f"動画: {number}本目は時間内に終わりませんでした")
    videos = [made[n] for n in sorted(made) if made[n] is not None]
    if not videos:
        return []
    posted = run.guarded(
        slack_io.idempotent(run, text, lambda: run.clients.slack.upload_files(
            [str(v) for v in videos], text)),
        target="Slack（動画の投稿）", impact="今日は動画の代わりに一覧を出します",
        default=None, status="動画: 投稿できませんでした")
    if not posted:
        return []
    run.note_status(f"動画: {count_stories(script)}件を{len(videos)}本にまとめて投稿しました")
    if posted.get("ts"):            # ts が無いとスレッドではなくチャンネルに出てしまう
        for title, blocks in list_messages(script, cands):
            run.guarded(lambda b=blocks, t=title: run.clients.slack.reply_in_thread(
                            posted["ts"], b, t),
                        target="Slack（見出しの一覧）", impact="動画のスレッドに見出しが並びません",
                        default=None, status="動画: 見出しの一覧を出せませんでした")
    else:
        run.note_status("動画: 投稿の場所が分からず、見出しの一覧を出せませんでした")
    if knowledge.enabled(config):
        knowledge.save(run, state, knowledge_entries(script, cands, date_str=run.date_str),
                       run.date_str)
    return [posted]


def main(argv: list[str] | None = None) -> int:
    """PC での試作。残した台本（state/short.json の形）を渡すと Gemini を呼ばない。投稿はしない。"""
    import argparse
    from datetime import datetime

    from .clients.factory import build
    from .config import load as load_config
    from .write import reader_profile

    parser = argparse.ArgumentParser(prog="python -m src.short")
    parser.add_argument("--date", default=None)
    parser.add_argument("--script", default=None, help="残した台本（渡すと Gemini を呼ばない）")
    parser.add_argument("--out", default=None, help="動画を置くフォルダ")
    parser.add_argument("--only", type=int, default=0, help="この番号の動画だけ作る")
    args = parser.parse_args(argv)
    if args.date and safety.safe_date(args.date) != args.date:
        parser.error("--date は YYYY-MM-DD で指定してください")

    cfg = load_config()
    if args.script:
        date_str, script = load_kept(Path(args.script).read_text(encoding="utf-8"),
                                     date_str=args.date)
    else:
        date_str = args.date or datetime.now().strftime("%Y-%m-%d")
        clients = build(mock=False, slack_channel=cfg.get("slack.channel"), models=cfg.get("models"))
        cands = load_candidates(clients.notes, date_str)
        if not cands:
            print("その日の一覧が見つかりません", file=sys.stderr)
            return 1
        script = write_script(clients.llms["gemini"], cands, date_str=date_str,
                              profile=reader_profile(cfg))
    out = Path(args.out or cfg.root / "out" / "short")
    for number, short in enumerate(script["shorts"], start=1):
        if args.only and number != args.only:
            continue
        video = make_video(short, make_voice(cfg), out / f"news-{date_str}-{number}.mp4",
                           date_str=date_str, number=number, count=len(script["shorts"]))
        print(f"動画: {video}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

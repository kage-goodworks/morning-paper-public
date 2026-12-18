"""毎日のニュースの「総まとめ」ショート動画（縦 1080x1920、目安 1〜3分）。

本人の方針（2026-12-18）:
- 朝刊の毎日の成果物は、この動画にする。記事化（紙面）はしない。読むのが苦手でも、
  世の中・AI・趣味の動きをざっと知れるようにする
- 集めた中身は今までどおり Vault に保存する（日次ノート・元記事のノート）。良いもの
  （動画で紹介した話題）は知識ノート（40_Knowledge/Tech）へ積み、環境の改善に使う
- 費用は基本無料。声は VOICEVOX のずんだもん
- 品質は少しずつ上げ、世に出せる水準を目指す

見た目と作りは、本人が参考に挙げた「かぷぷ | Midnight Cupcakes」の AI 動画編集の
やり方に寄せる（決まりは `templates/short.css` の頭）。

流れ（朝の処理 `main.run_morning` から `run_daily` を呼ぶ）:
1. 題材: その日の一覧の話題と、元記事の本文の冒頭（朝に集めたもの。外へは取りに行かない）
2. 台本: Gemini が1回で書く。冒頭の全体像（今日のポイント3つ）・分野ごとの紹介・
   「ほかにも」の見出し・紹介した話題の知識（主題・事実・活かし方）
3. 声: VOICEVOX ENGINE（Actions では Docker）。文ごとに速さをそろえ、間を詰める
4. 映像: HTML（CSS アニメーション）を Playwright で1コマずつ撮り、ffmpeg で MP4 に
5. 投稿: Slack の一覧のチャンネルへ動画1つ。作れなければ従来の一覧を出す（縮退）
6. 知識: 紹介した話題を知識ノートへ積む

PC での試作: VOICEVOX を起動して
`python -m src.short --date 2026-12-18 --script 台本.json --out 動画.mp4`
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
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import note as note_mod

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
HOOK_THEME = ("dots", "#1E2550", "#2D3670")       # 冒頭・締めは紺
OVERVIEW_THEME = ("check", "#2FA84F", "#45BD65")   # 今日のポイントは緑（すぐ後の AI のピンクと対になる色）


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

def build_script_prompt(cands: list[Candidate], *, date_str: str, profile: str = "",
                        picks: tuple[int, int] = (12, 16)) -> str:
    """台本を書かせる指示文。純粋関数。"""
    low, high = picks
    lines = [
        f"{date_str} の IT ニュース一覧（全{len(cands)}件）を、縦型ショート動画の「今日のニュース総まとめ」"
        "にする台本を書いてください。語り手は VOICEVOX の「ずんだもん」です。",
        "",
        "【目的】ニュースをじっくり読むのが苦手な人が、1〜3分で今日の世の中・AI・趣味の動きを"
        "ざっと知れるようにする。テンポよく、でも事実は正確に。見た人の頭に残ることを一番にする。",
        "【構成】hook（日付と件数）→ overview（今日のポイント3つ。最初に全体像をつかませる）"
        "→ 分野ごとの紹介 → outro。",
        "【全部を入れる】一覧の話題は**1件も落とさない**。分野（sections）ごとに、"
        f"大事な話題を合計 {low}〜{high} 件だけ items で一言ずつ紹介し、残りは全部 more に"
        "短い見出しで入れる（読み上げない。画面に流すだけ）。同じ出来事の重複は1つにまとめてよい。",
        "【選ぶ基準】影響を受ける人が多い／生活や仕事が変わる／大手の新製品・方針転換／"
        "すぐ対応が要る脆弱性／PROFILE の読み手の趣味や仕事に関わる。宣伝・資料配布だけの記事は more へ。",
        "【分野】一覧の分野をもとに、見る人に分かりやすい 4〜7 個の分野へまとめ直す"
        "（例: AI、世の中・業界、セキュリティ、開発、クラウド、ガジェット・趣味）。大事な分野を先に。"
        "分野の speech は「〇〇は△件なのだ。」のように件数を言う短い1文。",
        "【items の speech】1〜2文、35〜60字。「何が起きたか」と「だから何が変わるか」を"
        "やさしい言葉で。専門用語は言い換える。",
        "【ずんだもん口調】語尾は「〜のだ」「〜なのだ」。ただし事実・数字・固有名詞は"
        "渡した本文どおり。誇張しない。推測は書かない。",
        "【長さ】全体の speech 合計は 700〜1100 字。",
        "【読み上げ】speech は読み上げ用。英字の製品名・社名はカタカナ読みにし、語の間に「・」を"
        "入れない（例: Gemini Live→ジェミニライブ、GitHub→ギットハブ、AWS→エーダブリューエス）。"
        "caption は画面に出す字幕で、**speech と同じ文をそのまま**、英字の名前だけ元の表記に"
        "戻したもの（例: speech「ギットハブが新機能を出したのだ。」→ caption「GitHubが新機能を"
        "出したのだ。」）。見出しや体言止めにしない。文の数も同じにする。",
        "【見出し】headline は画面の主役。12字以内、2つの塊に分けて「/」で区切る"
        "（例: 「Gemini/話しながら聞く」）。emphasis は headline の中で一番大事な語"
        "（数字や固有名詞）を1つ、headline と同じ表記で。",
        "【知識】items ごとに、あとで読み返す知識メモも書く。topic は主題名（例: 「Gemini」"
        "「PHPの脆弱性」）。TOPICS にある主題に当たるならその名前をそのまま使い、"
        "当たるものが無ければ製品名・技術名・会社名で新しく付ける（「なし」とは書かない）。facts は本文から"
        "分かる事実を1〜3個（数字・日付・名前を残す）。use は PROFILE の読み手の環境・仕事・趣味に"
        "取り入れられる点を1文（無ければ空文字）。",
        "",
        "次の JSON だけを返してください（前後に説明を書かない）。",
        '{"hook": {"big": "ニュース総まとめ", "speech": "読み上げ", "caption": "字幕"},',
        ' "overview": {"points": ["ポイント1（14字以内）", "ポイント2", "ポイント3"],',
        '   "speech": "今日の大きな話題は3つなのだ。1つめ…。2つめ…。3つめ…。", "caption": "字幕"},',
        ' "sections": [{"genre": "分野名（6字以内）", "speech": "AIは12件なのだ。", "caption": "字幕",',
        '   "items": [{"story_id": "s_xxxxxx", "headline": "塊1/塊2", "emphasis": "大事な語",',
        '             "speech": "読み上げ", "caption": "字幕",',
        '             "topic": "主題名", "facts": ["事実"], "use": "活かし方"}],',
        '   "more": ["残りの話題の短い見出し（14字以内）", "..."]}],',
        ' "outro": {"big": "締めの大きな一言（8字以内）", "speech": "読み上げ", "caption": "字幕"}}',
        "",
        "overview の speech は「導入の1文」＋「ポイント1つにつき1文」の4文にする。",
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


def _say(part: dict) -> dict:
    part = dict(part or {})
    part["speech"] = str(part.get("speech") or part.get("caption") or "").strip()
    part["caption"] = str(part.get("caption") or part["speech"]).strip()
    return part


#: 紹介する話題の上限。多いと1本が長くなり、1件あたりの印象も薄れる
MAX_ITEMS = 16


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


def limit_items(sections: list[dict], limit: int = MAX_ITEMS) -> None:
    """紹介が多すぎるとき、件数の多い分野の後ろから「ほかにも」へ移す（話題は落とさない）。"""
    while sum(len(s["items"]) for s in sections) > limit:
        sec = max(sections, key=lambda s: len(s["items"]))
        sec["more"].insert(0, sec["items"].pop()["headline"].replace("/", " "))


def parse_script(raw: str, *, known_ids: set[str] | None = None) -> dict:
    """Gemini の返した台本を検証して整える。崩れていたら ValueError。純粋関数。

    - 一覧に無い story_id の項目は捨てる（作り話を出さない）
    - 項目も「ほかにも」も無い分野は捨てる
    - 今日のポイント（overview）は無くてもよい（その場合は出さない）
    """
    text = (raw or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("台本の JSON が見つからない")
    data = json.loads(m.group(0))
    if not data.get("sections"):
        raise ValueError("台本に分野が無い")
    sections = []
    for sec in data["sections"]:
        items = []
        for item in sec.get("items") or []:
            if not item.get("headline") or not (item.get("speech") or item.get("caption")):
                continue
            if known_ids is not None and item.get("story_id") not in known_ids:
                continue
            item = _say(item)
            item["caption"] = full_caption(item["speech"], item["caption"])
            item["facts"] = [str(f).strip() for f in item.get("facts") or [] if str(f).strip()][:3]
            items.append(item)
        more = [str(x).strip() for x in sec.get("more") or [] if str(x).strip()]
        if not items and not more:
            continue
        sec = _say(sec)
        sec.update(genre=str(sec.get("genre") or "ニュース"), items=items, more=more)
        sections.append(sec)
    limit_items(sections)
    if not any(s["items"] for s in sections):
        raise ValueError("台本に話題が無い")
    overview = data.get("overview") or {}
    points = [str(p).strip() for p in overview.get("points") or [] if str(p).strip()][:3]
    out = {"hook": _say(data.get("hook") or {"big": "ニュース総まとめ"}),
           "sections": sections,
           "outro": _say(data.get("outro") or {"big": "以上なのだ"})}
    if points and (overview.get("speech") or overview.get("caption")):
        out["overview"] = {**_say(overview), "points": points}
    return out


def count_stories(script: dict) -> int:
    return sum(len(s["items"]) + len(s["more"]) for s in script["sections"])


def write_script(llm, cands: list[Candidate], *, date_str: str, profile: str = "",
                 topics: list[str] | None = None) -> dict:
    prompt = build_script_prompt(cands, date_str=date_str, profile=profile)
    if topics:
        prompt += "\n\n--- TOPICS（既にある主題名） ---\n" + "、".join(topics)
    return parse_script(llm.complete(prompt, "short"),
                        known_ids={c.story_id for c in cands})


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


def even_speed(query: dict, *, rate: float, low: float = 1.0, high: float = 1.45) -> float:
    """1秒あたりのモーラ数が `rate` になる速さ。文ごとの速さのばらつきを消す。純粋関数。

    VOICEVOX は語によって読む速さが違い、同じ speedScale でも文ごとに速く・遅く
    聞こえる（試作2、本人の指摘「読み方の速度がおかしい」）。
    """
    moras = [m for p in query.get("accent_phrases") or [] for m in p.get("moras") or []]
    secs = sum((m.get("consonant_length") or 0.0) + (m.get("vowel_length") or 0.0) for m in moras)
    if not moras or secs <= 0:
        return low
    return max(low, min(high, rate * secs / len(moras)))


class VoicevoxVoice:
    """VOICEVOX ENGINE（無料）。既定はずんだもん（ノーマル、3番）。

    PC では VOICEVOX を起動しておく。Actions では Docker の
    voicevox/voicevox_engine を立てる（morning.yml）。
    使ったら動画と投稿に「VOICEVOX:ずんだもん」と書く（利用規約）。
    """

    name = "voicevox"

    def __init__(self, url: str = "http://127.0.0.1:50021", speaker: int = 3,
                 rate: float = 8.0, intonation: float = 1.1, pause: float = 0.4) -> None:
        self.url = url.rstrip("/")
        self.speaker = speaker
        self.rate = rate                # 1秒あたりのモーラ数（ニュースの読みでおよそ 7〜8）
        self.intonation = intonation
        self.pause = pause              # 読点などの間の長さの倍率

    def _post(self, path: str, params: dict, body: bytes | None = None) -> bytes:
        query = urllib.parse.urlencode(params)
        req = urllib.request.Request(f"{self.url}{path}?{query}", data=body or b"",
                                     method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as res:
            return res.read()

    def wait_ready(self, seconds: float = 240.0) -> None:
        import time
        end = time.monotonic() + seconds
        while True:
            try:
                with urllib.request.urlopen(f"{self.url}/version", timeout=5):
                    return
            except Exception:  # noqa: BLE001 - 起動待ち
                if time.monotonic() > end:
                    raise RuntimeError("VOICEVOX ENGINE に繋がりません")
                time.sleep(3)

    def synth(self, text: str, out: Path) -> float:
        query = json.loads(self._post("/audio_query",
                                      {"text": speech_text(text), "speaker": self.speaker}))
        query.update(speedScale=even_speed(query, rate=self.rate),
                     intonationScale=self.intonation, pauseLengthScale=self.pause,
                     prePhonemeLength=0.04, postPhonemeLength=0.06)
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
                             rate=float(config.get("short.voicevox_rate", 8.0)),
                             pause=float(config.get("short.voicevox_pause", 0.4)))
    # 有料の音声（ElevenLabs・Gemini の音声合成・vidIQ など）は使わない（本人の方針: 基本は無料）
    raise ValueError(f"使えない音声: {kind}")


# ---- 場面と時刻 --------------------------------------------------------------

@dataclass
class Cue:
    """字幕1つ分。start / end は秒。"""
    text: str
    start: float
    end: float


@dataclass
class Beat:
    """画面の1場面。kind: hook | overview | genre | item | outro"""
    kind: str
    start: float
    end: float
    data: dict
    section: int = -1        # 分野の番号（0始まり）。hook / overview / outro は -1
    index: int = 0           # 分野の中の項目の番号（1始まり）
    marks: list[float] = field(default_factory=list)   # 文ごとの読み始め（場面の頭からの秒）


def build_timeline(script: dict, voice, work: Path, *, gap: float = 0.12,
                   lead: float = 0.1, tail: float = 1.0
                   ) -> tuple[list[Beat], list[Cue], list[tuple[Path, float]], float]:
    """台本を文ごとに読み上げ、場面と字幕の時刻を決める。

    声の無い時間を作らない（試作2で「ほかにも」を流す 3〜5 秒が無音になり、
    「謎の間」と言われた）。「ほかにも」は分野の間ずっと上の帯に流す。
    """
    beats: list[Beat] = []
    cues: list[Cue] = []
    clips: list[tuple[Path, float]] = []
    t = 0.0
    parts: list[tuple[str, dict, int, int]] = [("hook", script["hook"], -1, 0)]
    if script.get("overview"):
        parts.append(("overview", script["overview"], -1, 0))
    for si, sec in enumerate(script["sections"]):
        parts.append(("genre", sec, si, 0))
        parts += [("item", item, si, i) for i, item in enumerate(sec["items"], start=1)]
    parts.append(("outro", script["outro"], -1, 0))

    n = 0
    for kind, part, si, index in parts:
        start = t
        t += lead
        marks: list[float] = []
        spoken = split_sentences(part.get("speech") or "")
        shown = split_sentences(part.get("caption") or "")
        if len(shown) != len(spoken):
            shown = [part.get("caption") or ""] + [""] * (len(spoken) - 1)
        for say, show in zip(spoken, shown):
            n += 1
            path = work / f"v{n:03d}.wav"
            secs = voice.synth(say, path)
            clips.append((path, t))
            marks.append(t - start)
            if show:
                cues.append(Cue(show, t, t + secs))
            elif cues:
                cues[-1].end = t + secs
            t += secs + gap
        if kind == "outro":
            t += tail
        beats.append(Beat(kind, start, t, part, si, index, marks))
    return beats, cues, clips, t


# ---- 映像 --------------------------------------------------------------------

def _esc(text: Any) -> str:
    return html_lib.escape(str(text or ""))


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


def _pop_words(text: str, emphasis: str, k0: float, step: float = 0.16) -> str:
    """見出しを塊ごとに弾ませる。「/」が塊の切れ目。大事な語は黄色で大きく。純粋関数。"""
    out = []
    chunks = [c for c in (text or "").split("/") if c.strip()] or [text or ""]
    for j, chunk in enumerate(chunks):
        chunk = chunk.strip()
        inner = _esc(chunk)
        if emphasis and emphasis in chunk:
            inner = inner.replace(_esc(emphasis), f'<em>{_esc(emphasis)}</em>', 1)
        size = fit_size(chunk, emphasis=emphasis)
        out.append(f'<span class="pop" style="--k:{k0 + step * j:.2f}s;font-size:{size}px">{inner}</span>')
    return "".join(out)          # 塊は縦に並ぶ（h1 が縦の flex）


def ticker_slots(titles: list[str], start: float, end: float, *,
                 min_each: float = 1.6) -> list[tuple[str, float, float]]:
    """「ほかにも」の見出しを、分野の間に1つずつ（多ければ2つずつ）出す時刻。純粋関数。"""
    if not titles or end <= start:
        return []
    span = end - start
    per = max(1, math.ceil(len(titles) * min_each / span))
    groups = [titles[i:i + per] for i in range(0, len(titles), per)]
    each = span / len(groups)
    return [(" ／ ".join(g), start + i * each, start + (i + 1) * each)
            for i, g in enumerate(groups)]


def _theme_css(theme: tuple[str, str, str]) -> str:
    return f"--bg:{theme[1]};--ink:{theme[2]}"


def build_html(script: dict, beats: list[Beat], cues: list[Cue], *,
               date_label: str, total: float, credit: str = CREDIT) -> str:
    """動画1本分の HTML。時刻は CSS アニメーションの遅れ（delay）で表す。純粋関数。

    撮影側はアニメーションを止め、1コマごとに currentTime を進めて撮る。
    """
    sections = script["sections"]
    n_total = count_stories(script)
    layers: list[str] = []
    blocks: list[str] = []
    tickers: list[str] = []

    # 背景は場面のまとまりごとに1枚（冒頭・今日のポイント・各分野・締め）
    def group(b: Beat) -> tuple[str, int]:
        if b.kind in ("genre", "item"):
            return ("sec", b.section)
        return (b.kind, -1)

    spans: list[tuple[tuple[str, int], float, float]] = []
    for b in beats:
        key = group(b)
        if spans and spans[-1][0] == key:
            spans[-1] = (key, spans[-1][1], b.end)
        else:
            spans.append((key, b.start, b.end))
    for (kind, si), s, e in spans:
        theme = (THEMES[si % len(THEMES)] if kind == "sec"
                 else OVERVIEW_THEME if kind == "overview" else HOOK_THEME)
        layers.append(
            f'<div class="bg {theme[0]}" style="--s:{s:.3f}s;--d:{e - s:.3f}s;{_theme_css(theme)}"></div>')
        if kind == "sec":
            for text, a, z in ticker_slots(sections[si]["more"], s + 0.6, e):
                tickers.append(f'<div class="tick" style="--s:{a:.3f}s;--d:{z - a:.3f}s">'
                               f'<b>ほかにも</b>{_esc(text)}</div>')

    for b in beats:
        style = f"--s:{b.start:.3f}s;--d:{b.end - b.start:.3f}s"
        d = b.data
        if b.kind == "hook":
            blocks.append(f"""
<section class="scene hook" style="{style}">
  <div class="date pop" style="--k:0.05s">{_esc(date_label)}</div>
  <div class="big pop" style="--k:0.2s">{_esc(d.get('big') or 'ニュース総まとめ')}</div>
  <div class="count pop" style="--k:0.4s">全<em>{n_total}</em>件をざっくり</div>
</section>""")
        elif b.kind == "overview":
            # ポイントは、それを読み上げる文の頭で出す（1文目は導入）
            marks = b.marks[1:] + [0.0] * 3
            cards = "".join(
                f'<li class="pop" style="--k:{max(0.2, marks[i]):.2f}s"><i>{i + 1}</i>{_esc(p)}</li>'
                for i, p in enumerate(d["points"]))
            blocks.append(f"""
<section class="scene overview" style="{style}">
  <div class="otitle pop" style="--k:0.05s">今日のポイント</div>
  <ol class="cards">{cards}</ol>
</section>""")
        elif b.kind == "genre":
            n = len(d["items"]) + len(d["more"])
            blocks.append(f"""
<section class="scene genre" style="{style}">
  <div class="no pop" style="--k:0.0s">{b.section + 1}<small>/{len(sections)}</small></div>
  <div class="gname pop" style="--k:0.1s;font-size:{fit_size(d['genre'], largest=170)}px">{_esc(d['genre'])}</div>
  <div class="gcount pop" style="--k:0.25s"><em>{n}</em>件</div>
</section>""")
        elif b.kind == "item":
            n_items = len(sections[b.section]["items"])
            blocks.append(f"""
<section class="scene item" style="{style}">
  <div class="topbar pop" style="--k:0.0s"><span class="chip">{_esc(sections[b.section]['genre'])}</span><span class="idx">{b.index}/{n_items}</span></div>
  <h1>{_pop_words(d.get('headline', ''), d.get('emphasis', ''), 0.06)}</h1>
</section>""")
        else:
            blocks.append(f"""
<section class="scene outro" style="{style}">
  <div class="big pop" style="--k:0.05s">{_esc(d.get('big') or '以上なのだ')}</div>
  <div class="hint pop" style="--k:0.4s">また明日なのだ</div>
</section>""")

    caps = "".join(
        f'<div class="cap" style="--s:{c.start:.3f}s;--d:{c.end - c.start + 0.12:.3f}s">{_esc(c.text)}</div>'
        for c in cues)
    css = (Path(__file__).resolve().parent.parent / "templates" / "short.css").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
<style>{css}</style></head><body>
<div class="frame">
  {''.join(layers)}
  {''.join(blocks)}
  <div class="ticker">{''.join(tickers)}</div>
  <div class="speaker"><i></i>ずんだもん</div>
  <div class="captions">{caps}</div>
  <div class="credit">{_esc(credit)}</div>
  <div class="progress"><i style="--d:{total:.3f}s"></i></div>
</div></body></html>"""


def capture_video(html: str, total: float, audio: Path, out: Path, work: Path,
                  *, fps: int = FPS, crf: int = 24) -> Path:
    """1コマずつ撮って ffmpeg へ流し、音声と合わせる。"""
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
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--disable-gpu"])
            try:
                page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
                page.goto(page_path.resolve().as_uri())
                page.evaluate("document.fonts.ready")
                page.evaluate("document.getAnimations().forEach(a => a.pause())")
                for i in range(frames):
                    ms = i * 1000.0 / fps
                    page.evaluate(
                        "ms => document.getAnimations().forEach(a => a.currentTime = ms)", ms)
                    proc.stdin.write(page.screenshot(type="jpeg", quality=90))
            finally:
                browser.close()
    finally:
        proc.stdin.close()
        proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg が失敗しました（{proc.returncode}）")
    return out


def mix_audio(clips: list[tuple[Path, float]], total: float, out: Path) -> Path:
    """文ごとの音声を読み始めの時刻に置いて1本にする。音量は YouTube の目安 -14 LUFS。"""
    ffmpeg = shutil.which("ffmpeg")
    inputs: list[str] = []
    filters: list[str] = []
    for i, (clip, start) in enumerate(clips):
        inputs += ["-i", str(clip)]
        ms = int(start * 1000)
        filters.append(f"[{i}:a]aresample=48000,adelay={ms}|{ms}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(clips)))
    filters.append(f"{mix}amix=inputs={len(clips)}:normalize=0,apad,atrim=0:{total:.3f},"
                   "loudnorm=I=-14:TP=-1.5:LRA=11[out]")
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", *inputs,
                    "-filter_complex", ";".join(filters), "-map", "[out]",
                    "-ac", "2", str(out)], check=True)
    return out


def make_video(script: dict, voice, out: Path, *, date_str: str) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="morning-short-"))
    try:
        beats, cues, clips, total = build_timeline(script, voice, work)
        audio = mix_audio(clips, total, work / "voice.wav")
        y, m, d = date_str.split("-")
        html = build_html(script, beats, cues, total=total, date_label=f"{int(m)}/{int(d)}")
        return capture_video(html, total, audio, out, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---- 知識（良いものを Vault の知識ノートへ） --------------------------------

def knowledge_entries(script: dict, cands: list[Candidate], *, date_str: str) -> list:
    """動画で紹介した話題を、知識ノートの項目にする。純粋関数。"""
    from . import knowledge

    by_id = {c.story_id: c for c in cands}
    out = []
    for sec in script["sections"]:
        for item in sec["items"]:
            cand = by_id.get(item.get("story_id"))
            facts = list(item.get("facts") or [])
            if cand is None or not facts:
                continue
            topic = knowledge.clean_topic(str(item.get("topic") or "")) or knowledge.UNSORTED
            out.append(knowledge.Entry(
                story_id=cand.story_id, date=date_str, category=cand.code or "misc",
                topic=topic, headline=str(item.get("caption") or cand.title),
                facts=facts, use=str(item.get("use") or "").strip(),
                sources=list(cand.urls), notes=list(cand.note_paths)))
    return out


# ---- 入口 --------------------------------------------------------------------

def post_text(date_str: str) -> str:
    """投稿の本文。日付だけで決まる（同じ日の二重投稿を本文で見分けるため）。"""
    y, m, d = date_str.split("-")
    return f":clapper: {int(m)}/{int(d)} のニュース総まとめ\n音声: {CREDIT}"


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
    except OSError:
        pass        # 記録が残らなくても動画は出す


def run_daily(run, state, *, shown: dict[str, list], articles_by_id: dict[str, Any],
              labels: dict[str, str]) -> list[dict]:
    """朝の処理の最後に、動画を作って一覧のチャンネルへ出す。知識ノートも積む。

    出せたら投稿の結果（ts 付き）を1つ入れたリストを返す。作れなければ空リスト
    （呼び出し側が従来の一覧を出す）。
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
    topics = (knowledge.topic_names(knowledge.load_index(run))
              if knowledge.enabled(config) else [])
    script = run.guarded(
        lambda: write_script(llm, cands, date_str=run.date_str,
                             profile=reader_profile(config), topics=topics),
        target="Gemini（動画の台本）", impact="今日は動画の代わりに一覧を出します",
        default=None, status="動画: 台本を書けませんでした")
    if script is None:
        return []
    out = Path(tempfile.mkdtemp(prefix="morning-short-out-")) / f"news-{run.date_str}.mp4"

    def render() -> Path:
        maker = getattr(run.clients, "video", None)    # 試験用の差し替え（モック）
        if maker is not None:
            return maker.make(script, out, date_str=run.date_str)
        keep_script(config.root, run.date_str, script)     # 本番だけ（モックは本物の state に触らない）
        voice = make_voice(config)
        if hasattr(voice, "wait_ready"):
            voice.wait_ready()
        return make_video(script, voice, out, date_str=run.date_str)

    video = run.guarded(render, target="動画の作成", impact="今日は動画の代わりに一覧を出します",
                        default=None, status="動画: 作れませんでした")
    if video is None:
        return []
    posted = run.guarded(
        slack_io.idempotent(run, text, lambda: run.clients.slack.upload_files([str(video)], text)),
        target="Slack（動画の投稿）", impact="今日は動画の代わりに一覧を出します",
        default=None, status="動画: 投稿できませんでした")
    if not posted:
        return []
    run.note_status(f"動画: {count_stories(script)}件をまとめて投稿しました")
    if knowledge.enabled(config):
        knowledge.save(run, state, knowledge_entries(script, cands, date_str=run.date_str),
                       run.date_str)
    return [posted]


def main(argv: list[str] | None = None) -> int:
    """PC での試作。台本 JSON を渡すと Gemini を呼ばない。投稿はしない。"""
    import argparse
    from datetime import datetime

    from .clients.factory import build
    from .config import load as load_config
    from .write import reader_profile

    parser = argparse.ArgumentParser(prog="python -m src.short")
    parser.add_argument("--date", default=None)
    parser.add_argument("--script", default=None, help="台本の JSON（渡すと Gemini を呼ばない）")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    cfg = load_config()
    date_str = args.date or datetime.now().strftime("%Y-%m-%d")
    out = Path(args.out or cfg.root / "out" / "short" / f"news-{date_str}.mp4")
    if args.script:
        raw = Path(args.script).read_text(encoding="utf-8")
        kept = json.loads(raw) if raw.lstrip().startswith("{") else {}
        script = parse_script(kept["script"] if isinstance(kept.get("script"), str) else raw)
    else:
        clients = build(mock=False, slack_channel=cfg.get("slack.channel"), models=cfg.get("models"))
        cands = load_candidates(clients.notes, date_str)
        if not cands:
            print("その日の一覧が見つかりません", file=sys.stderr)
            return 1
        script = write_script(clients.llms["gemini"], cands, date_str=date_str,
                              profile=reader_profile(cfg))
    video = make_video(script, make_voice(cfg), out, date_str=date_str)
    print(f"動画: {video}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

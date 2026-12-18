"""毎日のニュースの「総まとめ」ショート動画（縦 1080x1920、目安 1〜3分）。

朝刊が集めたその日の話題を**全部**、分野ごとにテンポよく流す縦動画にして、
一覧と同じチャンネルへ投稿する（本人の希望、2026-12-18）。内容をじっくり読むのが
苦手でも、世の中・AI・趣味の動きをざっと知れるようにする。見出し一覧・記事・
Vault への反映には触らない。ここが失敗しても朝の処理は止めない。

見た目と作りは、本人が参考に挙げた「かぷぷ | Midnight Cupcakes」の AI 動画編集の
やり方に寄せる（docs は `templates/short.css` の頭）:
- 見せたいもの（大きな見出し）を1つにしぼって中央付近（y 200〜1350）に置く
- 下（y 1350 より下）と右下（x 880 より右・y 1050 より下）は YouTube の UI が重なるので、
  小さい文字を置かない。サムネにしたいコマは上下 200px より内側
- 画面のどこかが常に動いている。文字は大きく弾ませ、大事な語は大きく・色を変える。
  分野が変わったら背景の色と模様をがらりと変える
- 台本・字幕・画面を1つの表（BRIEF）にしてから組む → ここでは Gemini の台本 JSON

流れ:
1. 題材: その日の日次ノート（Vault の 50_Logs/News/<日付>.md）の一覧と、元記事の
   ノートの冒頭を読む（外へは取りに行かない）
2. 台本: Gemini が全部の話題を分野ごとにまとめ、話題ごとの一言（ずんだもん口調）と
   「ほかにも」の見出しを書く（`build_script_prompt`）
3. 声: VOICEVOX のずんだもん（無料）。PC では起動中の VOICEVOX、Actions では
   VOICEVOX ENGINE の Docker を使う。クレジット「VOICEVOX:ずんだもん」を出す
4. 映像: HTML（CSS アニメーション）を Playwright で1コマずつ撮り、ffmpeg で
   音声と合わせて MP4 にする。画像生成AI・有料サービスは使わない
5. 投稿: Slack の一覧のチャンネルへ動画1つ

`python -m src.short --date 2026-12-18 --script 台本.json --no-post` で、
台本を手で渡して PC で試作できる。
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
HOOK_THEME = ("dots", "#1E2550", "#2D3670")    # 冒頭と締めは紺


# ---- 題材 --------------------------------------------------------------------

@dataclass
class Candidate:
    story_id: str
    title: str
    category: str
    article_titles: list[str] = field(default_factory=list)
    note_paths: list[str] = field(default_factory=list)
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
    """その日の一覧の話題と、元記事の冒頭。Vault から読むだけ。"""
    daily = notes.read(note_mod.daily_path(date_str)) or ""
    found = parse_daily(daily)[:limit]
    for cand in found:
        for path in cand.note_paths[:1]:
            text = notes.read(path if path.endswith(".md") else path + ".md")
            if text:
                cand.excerpt = note_excerpt(text)
    return found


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
        "ざっと知れるようにする。テンポよく、でも事実は正確に。",
        "【全部を入れる】一覧の話題は**1件も落とさない**。分野（sections）ごとに、"
        f"大事な話題を合計 {low}〜{high} 件だけ items で一言ずつ紹介し、残りは全部 more に"
        "短い見出しで入れる（読み上げない。画面に流すだけ）。同じ出来事の重複は1つにまとめてよい。",
        "【選ぶ基準】影響を受ける人が多い／生活や仕事が変わる／大手の新製品・方針転換／"
        "すぐ対応が要る脆弱性／PROFILE の読み手の趣味や仕事に関わる。宣伝・資料配布だけの記事は more へ。",
        "【分野】一覧の分野をもとに、見る人に分かりやすい 4〜7 個の分野へまとめ直す"
        "（例: AI、世の中・業界、セキュリティ、開発、クラウド、ガジェット・趣味）。"
        "大事な分野を先に。",
        "【ずんだもん口調】語尾は「〜のだ」「〜なのだ」。ただし事実・数字・固有名詞は"
        "渡した本文どおり。誇張しない。推測は書かない。",
        "【長さ】speech は1つ 35〜60 字（1〜2文）。全体の speech 合計は 700〜1100 字。",
        "【読み上げ】speech は読み上げ用。英字の製品名・社名はカタカナ読みにする"
        "（例: Gemini→ジェミニ、GitHub→ギットハブ、AWS→エーダブリューエス）。"
        "caption は画面に出す字幕で、表記は元のまま（英字のままでよい）。",
        "【見出し】headline は画面の主役。12字以内、2つの塊に分けて「/」で区切る"
        "（例: 「Gemini/話しながら聞く」）。emphasis は headline の中で一番大事な語"
        "（数字や固有名詞）を1つ、headline と同じ表記で。",
        "",
        "次の JSON だけを返してください（前後に説明を書かない）。",
        '{"hook": {"big": "今日のニュース", "speech": "読み上げ", "caption": "字幕"},',
        ' "sections": [{"genre": "分野名（6字以内）", "speech": "分野の入りの一言", "caption": "字幕",',
        '   "items": [{"story_id": "s_xxxxxx", "headline": "塊1/塊2", "emphasis": "大事な語",',
        '             "speech": "読み上げ", "caption": "字幕"}],',
        '   "more": ["残りの話題の短い見出し（14字以内）", "..."]}],',
        ' "outro": {"big": "締めの大きな一言（8字以内）", "speech": "読み上げ", "caption": "字幕"}}',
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


def parse_script(raw: str, *, known_ids: set[str] | None = None) -> dict:
    """Gemini の返した台本を検証して整える。崩れていたら ValueError。純粋関数。

    - 一覧に無い story_id の項目は捨てる（作り話を出さない）
    - 項目も「ほかにも」も無い分野は捨てる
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
            items.append(_say(item))
        more = [str(x).strip() for x in sec.get("more") or [] if str(x).strip()]
        if not items and not more:
            continue
        sec = _say(sec)
        sec.update(genre=str(sec.get("genre") or "ニュース"), items=items, more=more)
        sections.append(sec)
    if not any(s["items"] for s in sections):
        raise ValueError("台本に話題が無い")
    return {"hook": _say(data.get("hook") or {"big": "今日のニュース"}),
            "sections": sections,
            "outro": _say(data.get("outro") or {"big": "以上なのだ"})}


def count_stories(script: dict) -> int:
    return sum(len(s["items"]) + len(s["more"]) for s in script["sections"])


def write_script(llm, cands: list[Candidate], *, date_str: str, profile: str = "") -> dict:
    prompt = build_script_prompt(cands, date_str=date_str, profile=profile)
    return parse_script(llm.complete(prompt, "short"),
                        known_ids={c.story_id for c in cands})


# ---- 声 ----------------------------------------------------------------------

def split_sentences(text: str) -> list[str]:
    """字幕と声の単位（文）に分ける。純粋関数。"""
    parts = re.split(r"(?<=[。！？!?])", text or "")
    return [p.strip() for p in parts if p.strip()]


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


class VoicevoxVoice:
    """VOICEVOX ENGINE（無料）。既定はずんだもん（ノーマル、3番）。

    PC では VOICEVOX を起動しておく。Actions では Docker の
    voicevox/voicevox_engine を立てる（`.github/workflows`）。
    使ったら動画と投稿に「VOICEVOX:ずんだもん」と書く（利用規約）。
    """

    name = "voicevox"

    def __init__(self, url: str = "http://127.0.0.1:50021", speaker: int = 3,
                 speed: float = 1.2, intonation: float = 1.15) -> None:
        self.url = url.rstrip("/")
        self.speaker = speaker
        self.speed = speed
        self.intonation = intonation

    def _post(self, path: str, params: dict, body: bytes | None = None) -> bytes:
        query = urllib.parse.urlencode(params)
        req = urllib.request.Request(f"{self.url}{path}?{query}", data=body or b"",
                                     method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as res:
            return res.read()

    def synth(self, text: str, out: Path) -> float:
        query = json.loads(self._post("/audio_query", {"text": text, "speaker": self.speaker}))
        query.update(speedScale=self.speed, intonationScale=self.intonation,
                     prePhonemeLength=0.05, postPhonemeLength=0.08)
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
                             speed=float(config.get("short.voicevox_speed", 1.2)))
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
    """画面の1場面。kind: hook | genre | item | outro"""
    kind: str
    start: float
    end: float
    data: dict
    section: int = -1        # 分野の番号（0始まり）。hook / outro は -1
    index: int = 0           # 分野の中の項目の番号（1始まり）


def build_timeline(script: dict, voice, work: Path, *, gap: float = 0.18,
                   lead: float = 0.15, tail: float = 1.0
                   ) -> tuple[list[Beat], list[Cue], list[Path], float]:
    """台本を文ごとに読み上げ、場面と字幕の時刻を決める。"""
    beats: list[Beat] = []
    cues: list[Cue] = []
    clips: list[Path] = []
    t = 0.0
    parts: list[tuple[str, dict, int, int]] = [("hook", script["hook"], -1, 0)]
    for si, sec in enumerate(script["sections"]):
        parts.append(("genre", sec, si, 0))
        parts += [("item", item, si, i) for i, item in enumerate(sec["items"], start=1)]
    parts.append(("outro", script["outro"], -1, 0))

    n = 0
    for kind, part, si, index in parts:
        start = t
        t += lead
        spoken = split_sentences(part.get("speech") or "")
        shown = split_sentences(part.get("caption") or "")
        if len(shown) != len(spoken):
            shown = [part.get("caption") or ""] + [""] * (len(spoken) - 1)
        for say, show in zip(spoken, shown):
            n += 1
            path = work / f"v{n:03d}.wav"
            secs = voice.synth(say, path)
            clips.append(path)
            if show:
                cues.append(Cue(show, t, t + secs))
            elif cues:
                cues[-1].end = t + secs
            t += secs + gap
        if kind == "genre" and part.get("more"):
            # 「ほかにも」の見出しを流す時間。1件 0.35 秒、2〜5 秒
            t += min(5.0, max(2.0, 0.35 * len(part["more"])))
        if kind == "outro":
            t += tail
        beats.append(Beat(kind, start, t, part, si, index))
    return beats, cues, clips, t


# ---- 映像 --------------------------------------------------------------------

def _esc(text: Any) -> str:
    return html_lib.escape(str(text or ""))


def _pop_words(text: str, emphasis: str, k0: float, step: float = 0.16) -> str:
    """見出しを塊ごとに弾ませる。「/」が塊の切れ目。大事な語は黄色で大きく。純粋関数。"""
    out = []
    chunks = [c for c in (text or "").split("/") if c.strip()] or [text or ""]
    for j, chunk in enumerate(chunks):
        inner = _esc(chunk.strip())
        if emphasis and emphasis in chunk:
            inner = inner.replace(_esc(emphasis), f'<em>{_esc(emphasis)}</em>', 1)
        out.append(f'<span class="pop" style="--k:{k0 + step * j:.2f}s">{inner}</span>')
    return "".join(out)          # 塊は縦に並ぶ（h1 が縦の flex）


def _theme_css(theme: tuple[str, str, str]) -> str:
    pattern, base, ink = theme
    return f"--bg:{base};--ink:{ink}"


def build_html(script: dict, beats: list[Beat], cues: list[Cue], *,
               date_label: str, total: float, credit: str = "VOICEVOX:ずんだもん") -> str:
    """動画1本分の HTML。時刻は CSS アニメーションの遅れ（delay）で表す。純粋関数。

    撮影側はアニメーションを止め、1コマごとに currentTime を進めて撮る。
    """
    sections = script["sections"]
    n_total = count_stories(script)
    layers: list[str] = []
    blocks: list[str] = []

    # 背景は分野ごとに1枚。分野の入りから次の分野の入りまで出す
    spans: list[tuple[int, float, float]] = []
    for b in beats:
        key = b.section if b.kind in ("genre", "item") else -1
        if spans and spans[-1][0] == key and b.kind != "outro":
            spans[-1] = (key, spans[-1][1], b.end)
        else:
            spans.append((key, b.start, b.end))
    for key, s, e in spans:
        theme = HOOK_THEME if key < 0 else THEMES[key % len(THEMES)]
        layers.append(
            f'<div class="bg {theme[0]}" style="--s:{s:.3f}s;--d:{e - s:.3f}s;{_theme_css(theme)}"></div>')

    for b in beats:
        style = f"--s:{b.start:.3f}s;--d:{b.end - b.start:.3f}s"
        d = b.data
        if b.kind == "hook":
            blocks.append(f"""
<section class="scene hook" style="{style}">
  <div class="date pop" style="--k:0.05s">{_esc(date_label)}</div>
  <div class="big pop" style="--k:0.25s">{_esc(d.get('big') or '今日のニュース')}</div>
  <div class="count pop" style="--k:0.5s">全<em>{n_total}</em>件をざっくり</div>
  <div class="genres">{''.join(f'<span class="chip pop" style="--k:{0.75 + 0.1 * i:.2f}s">{_esc(s["genre"])}</span>' for i, s in enumerate(sections))}</div>
</section>""")
        elif b.kind == "genre":
            n = len(d["items"]) + len(d["more"])
            ticker = "".join(f"<li>{_esc(x)}</li>" for x in d["more"])
            run = max(2.0, b.end - b.start - 0.6)
            blocks.append(f"""
<section class="scene genre" style="{style}">
  <div class="no pop" style="--k:0.0s">{b.section + 1}<small>/{len(sections)}</small></div>
  <div class="gname pop" style="--k:0.12s">{_esc(d['genre'])}</div>
  <div class="gcount pop" style="--k:0.3s"><em>{n}</em>件</div>
  {f'<div class="more pop" style="--k:0.5s"><b>ほかにも</b><div class="window"><ul class="ticker" style="--k2:0.9s;--run:{run:.2f}s">{ticker}</ul></div></div>' if ticker else ''}
</section>""")
        elif b.kind == "item":
            n_items = len(sections[b.section]["items"])
            blocks.append(f"""
<section class="scene item" style="{style}">
  <div class="topbar pop" style="--k:0.0s"><span class="chip">{_esc(sections[b.section]['genre'])}</span><span class="idx">{b.index}/{n_items}</span></div>
  <h1>{_pop_words(d.get('headline', ''), d.get('emphasis', ''), 0.08)}</h1>
</section>""")
        else:
            blocks.append(f"""
<section class="scene outro" style="{style}">
  <div class="big pop" style="--k:0.05s">{_esc(d.get('big') or '以上なのだ')}</div>
  <div class="hint pop" style="--k:0.4s">気になる話題は<br>朝刊の一覧から記事にできるのだ</div>
</section>""")

    caps = "".join(
        f'<div class="cap" style="--s:{c.start:.3f}s;--d:{c.end - c.start + 0.15:.3f}s">{_esc(c.text)}</div>'
        for c in cues)
    css = (Path(__file__).resolve().parent.parent / "templates" / "short.css").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
<style>{css}</style></head><body>
<div class="frame">
  {''.join(layers)}
  {''.join(blocks)}
  <div class="speaker"><i></i>ずんだもん</div>
  <div class="captions">{caps}</div>
  <div class="credit">{_esc(credit)}</div>
  <div class="progress"><i style="--d:{total:.3f}s"></i></div>
</div></body></html>"""


def capture_video(html: str, total: float, audio: Path, out: Path, work: Path,
                  *, fps: int = FPS) -> Path:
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
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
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


def mix_audio(clips: list[Path], starts: list[float], total: float, out: Path) -> Path:
    """文ごとの音声を開始時刻に置いて1本にする。音量は YouTube の目安 -14 LUFS。"""
    ffmpeg = shutil.which("ffmpeg")
    inputs: list[str] = []
    filters: list[str] = []
    for i, (clip, start) in enumerate(zip(clips, starts)):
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


def clip_starts(script: dict, beats: list[Beat], clips: list[Path], *, gap: float = 0.18,
                lead: float = 0.15) -> list[float]:
    """各音声の開始時刻を、場面の開始と音声の長さから計算し直す。"""
    starts: list[float] = []
    i = 0
    for b in beats:
        t = b.start + lead
        for _ in split_sentences(b.data.get("speech") or ""):
            starts.append(t)
            t += wav_seconds(clips[i]) + gap
            i += 1
    return starts


def make_video(script: dict, voice, out: Path, *, date_str: str) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="morning-short-"))
    try:
        beats, cues, clips, total = build_timeline(script, voice, work)
        audio = mix_audio(clips, clip_starts(script, beats, clips), total, work / "voice.wav")
        y, m, d = date_str.split("-")
        html = build_html(script, beats, cues, total=total, date_label=f"{int(m)}/{int(d)}")
        return capture_video(html, total, audio, out, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---- 入口 --------------------------------------------------------------------

def post_text(date_str: str) -> str:
    """投稿の本文。日付だけで決まる（同じ日の二重投稿を本文で見分けるため）。"""
    y, m, d = date_str.split("-")
    return f":clapper: {int(m)}/{int(d)} のニュース総まとめ（ショート動画）\n音声: VOICEVOX:ずんだもん"


def main(argv: list[str] | None = None) -> int:
    import argparse
    from datetime import datetime

    from .clients.factory import build
    from .config import load as load_config
    from .write import reader_profile

    parser = argparse.ArgumentParser(prog="python -m src.short")
    parser.add_argument("--date", default=None)
    parser.add_argument("--script", default=None, help="台本の JSON（渡すと Gemini を呼ばない）")
    parser.add_argument("--out", default=None)
    parser.add_argument("--no-post", action="store_true", help="Slack へ投稿しない")
    args = parser.parse_args(argv)

    cfg = load_config()
    if not cfg.get("short.enabled", False) and not (args.script or args.no_post):
        print("short.enabled が false のため作りません")
        return 0
    date_str = args.date or datetime.now().strftime("%Y-%m-%d")
    out = Path(args.out or cfg.root / "out" / "short" / f"short-{date_str}.mp4")
    clients = build(mock=False, slack_channel=cfg.get("slack.channel"), models=cfg.get("models"))

    if not args.no_post:
        try:
            if clients.slack.find_message(post_text(date_str), within_hours=30):
                print("今日の動画はもう投稿済みです")
                return 0
        except Exception as exc:  # noqa: BLE001 - 履歴を読めなくても作る（読めないだけ）
            print(f"履歴を読めません: {type(exc).__name__}")

    try:
        if args.script:
            script = parse_script(Path(args.script).read_text(encoding="utf-8"))
        else:
            cands = load_candidates(clients.notes, date_str)
            if not cands:
                print("その日の一覧が見つからないため作りません")
                return 0
            script = write_script(clients.llms["gemini"], cands, date_str=date_str,
                                  profile=reader_profile(cfg))
        video = make_video(script, make_voice(cfg), out, date_str=date_str)
        print(f"動画: {video}")
        if not args.no_post:
            clients.slack.upload_files([str(video)], post_text(date_str))
    except Exception as exc:  # noqa: BLE001 - 動画が作れなくても朝刊の本体は止めない
        print(f"[失敗] ショート動画: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

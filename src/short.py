"""毎日のニュースのショート動画（縦 1080x1920、30〜60秒）。

朝刊が集めたその日の話題から大事なものを数本選び、文字とナレーションで
要約した縦動画にして、一覧と同じチャンネルへ投稿する（本人の希望、2026-12-18）。
見出し一覧・記事・Vault への反映には触らない。ここが失敗しても朝の処理は止めない。

流れ:
1. 題材: その日の日次ノート（Vault の 50_Logs/News/<日付>.md）の一覧と、
   元記事のノートの冒頭を読む（外へは取りに行かない）
2. 台本: Gemini に大事な話題を選ばせ、JSON の台本を書かせる（`build_script_prompt`）
3. 声: 台本の文ごとに音声を作る。既定は Windows の音声合成（無料、PC 用）。
   有料の音声サービスは本人の OK が出るまで使わない
4. 映像: HTML（CSS アニメーション）を Playwright で1コマずつ撮り、ffmpeg で
   音声と合わせて MP4 にする。画像生成AI は使わない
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

#: 台本の形（Gemini に返させる JSON）
SCRIPT_KEYS = ("intro", "items", "outro")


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


def note_excerpt(text: str, limit: int = 400) -> str:
    """記事ノートの「本文」の冒頭。純粋関数。"""
    body = (text or "").split("## 本文", 1)[-1]
    body = body.split("\n## ", 1)[0]
    lines = [ln.strip() for ln in body.splitlines()
             if ln.strip() and not ln.lstrip().startswith((">", "#", "!", "|"))]
    return " ".join(lines)[:limit]


def load_candidates(notes, date_str: str, *, limit: int = 60) -> list[Candidate]:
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

def build_script_prompt(cands: list[Candidate], *, date_str: str, count: int,
                        seconds: tuple[int, int] = (35, 55)) -> str:
    """台本を書かせる指示文。純粋関数。"""
    low, high = seconds
    lines = [
        f"{date_str} の IT ニュース一覧から、IT に詳しくない個人が知っておくと役に立つ"
        f"大事な話題を {count} 本選び、縦型ショート動画（{low}〜{high}秒）の台本を書いてください。",
        "選ぶ基準: 影響を受ける人が多い／生活や仕事が変わる／大手の新製品・方針転換・重大な脆弱性。"
        "宣伝や資料配布だけの記事は選ばない。",
        "書き方: 渡した本文にあることだけを書く。数字・固有名詞は本文どおり。誇張しない。",
        "ナレーションは全体で 250〜330 字（1本あたり 70〜95 字）。です・ます調。",
        "speech は読み上げ用。英字の製品名はカタカナ読みにする（例: Gemini→ジェミニ）。",
        "",
        "次の JSON だけを返してください（前後に説明を書かない）。",
        '{"intro": {"text": "冒頭の一言（20字以内）", "speech": "読み上げ"},',
        ' "items": [{"story_id": "s_xxxxxx", "label": "分野（6字以内）",',
        '   "headline": "見出し（16字以内）", "points": ["要点（18字以内）", "...", "..."],',
        '   "source": "出典のサイト名", "narration": "ナレーション", "speech": "読み上げ"}],',
        ' "outro": {"text": "締めの一言（24字以内）", "speech": "読み上げ"}}',
        "",
    ]
    for c in cands:
        lines.append(f"--- {c.story_id} [{c.category}] {c.title}")
        if c.article_titles:
            lines.append("  元記事: " + c.article_titles[0])
        if c.excerpt:
            lines.append("  本文: " + c.excerpt)
    return "\n".join(lines)


def parse_script(raw: str, *, known_ids: set[str] | None = None) -> dict:
    """Gemini の返した台本を検証する。崩れていたら ValueError。純粋関数。"""
    text = (raw or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("台本の JSON が見つからない")
    data = json.loads(m.group(0))
    if not all(k in data for k in SCRIPT_KEYS):
        raise ValueError("台本の項目が足りない")
    items = [i for i in data.get("items") or []
             if i.get("headline") and (i.get("narration") or i.get("speech"))]
    if known_ids is not None:
        items = [i for i in items if i.get("story_id") in known_ids]
    if not items:
        raise ValueError("台本に話題が無い")
    data["items"] = items
    for part in (data["intro"], data["outro"], *items):
        part.setdefault("speech", part.get("narration") or part.get("text") or "")
        part["points"] = list(part.get("points") or [])[:3]
    return data


def write_script(llm, cands: list[Candidate], *, date_str: str, count: int) -> dict:
    prompt = build_script_prompt(cands, date_str=date_str, count=count)
    return parse_script(llm.complete(prompt, "short"),
                        known_ids={c.story_id for c in cands})


# ---- 声 ----------------------------------------------------------------------

def split_sentences(text: str) -> list[str]:
    """字幕と声の単位（文）に分ける。純粋関数。"""
    parts = re.split(r"(?<=[。！？])", text or "")
    return [p.strip() for p in parts if p.strip()]


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


class SapiVoice:
    """Windows の音声合成（無料）。PC での試作と、PC から作るとき用。"""

    name = "sapi"

    def __init__(self, voice: str = "Microsoft Haruka Desktop", rate: int = 1) -> None:
        self.voice = voice
        self.rate = rate

    def synth(self, text: str, out: Path) -> float:
        script = (
            "Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            f"$s.SelectVoice('{self.voice}');$s.Rate={int(self.rate)};"
            "$s.SetOutputToWaveFile($env:SHORT_OUT);"
            "$s.Speak([IO.File]::ReadAllText($env:SHORT_TEXT,[Text.Encoding]::UTF8));$s.Dispose()")
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                         encoding="utf-8") as f:
            f.write(text)
            text_path = f.name
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True,
                           env={**os.environ, "SHORT_OUT": str(out), "SHORT_TEXT": text_path},
                           capture_output=True, timeout=120)
        finally:
            os.unlink(text_path)
        return wav_seconds(out)


def make_voice(config) -> Any:
    kind = str(config.get("short.voice", "sapi"))
    if kind == "sapi":
        return SapiVoice(voice=str(config.get("short.sapi_voice", "Microsoft Haruka Desktop")),
                         rate=int(config.get("short.sapi_rate", 1)))
    # 有料の音声（Gemini の音声合成・vidIQ など）は、1本あたりの費用を示して
    # 本人の OK を取ってから足す（2026-12-18 の指示）
    raise ValueError(f"使えない音声: {kind}")


# ---- 映像 --------------------------------------------------------------------

@dataclass
class Cue:
    """字幕1つ分。start / end は秒。"""
    text: str
    start: float
    end: float


@dataclass
class Scene:
    kind: str            # intro | item | outro
    start: float
    end: float
    data: dict
    index: int = 0       # item の番号（1始まり）


def build_timeline(script: dict, voice, work: Path, *, gap: float = 0.35,
                   lead: float = 0.4, tail: float = 1.2) -> tuple[list[Scene], list[Cue], list[Path], float]:
    """台本を文ごとに読み上げ、場面と字幕の時刻を決める。"""
    scenes: list[Scene] = []
    cues: list[Cue] = []
    clips: list[Path] = []
    t = 0.0
    parts = [("intro", script["intro"], 0)]
    parts += [("item", item, i) for i, item in enumerate(script["items"], start=1)]
    parts += [("outro", script["outro"], 0)]
    n = 0
    for kind, part, index in parts:
        start = t
        t += lead
        # 字幕は読み上げと同じ文にする。narration（表記つき）が無ければ読み上げそのもの
        shown = split_sentences(part.get("narration") or part.get("speech") or part.get("text") or "")
        spoken = split_sentences(part.get("speech") or "")
        if len(spoken) != len(shown):
            spoken, shown = [part.get("speech") or ""], [" ".join(shown)]
        for say, show in zip(spoken, shown):
            n += 1
            path = work / f"v{n:03d}.wav"
            secs = voice.synth(say, path)
            clips.append(path)
            cues.append(Cue(show, t, t + secs))
            t += secs + gap
        if kind == "outro":
            t += tail
        scenes.append(Scene(kind, start, t, part, index))
    return scenes, cues, clips, t


def _esc(text: Any) -> str:
    return html_lib.escape(str(text or ""))


def build_html(script: dict, scenes: list[Scene], cues: list[Cue], *,
               date_label: str, total: float) -> str:
    """動画1本分の HTML。時刻は CSS アニメーションの遅れ（delay）で表す。純粋関数。

    撮影側はアニメーションを止め、1コマごとに currentTime を進めて撮る。
    """
    n_items = len(script["items"])
    blocks: list[str] = []
    for s in scenes:
        dur = s.end - s.start
        style = f"--s:{s.start:.3f}s;--d:{dur:.3f}s"
        if s.kind == "intro":
            blocks.append(f"""
<section class="scene intro" style="{style}">
  <div class="kicker in" style="--k:0.1s">朝刊ショート</div>
  <div class="date in" style="--k:0.25s">{_esc(date_label)}</div>
  <div class="lead in" style="--k:0.45s">{_esc(s.data.get('text'))}</div>
  <ol class="toc">{''.join(f'<li class="in" style="--k:{0.7 + 0.18 * i:.2f}s"><b>{i}</b>{_esc(it.get("headline"))}</li>' for i, it in enumerate(script['items'], start=1))}</ol>
</section>""")
        elif s.kind == "item":
            pts = "".join(
                f'<li class="in" style="--k:{1.2 + 0.9 * j:.2f}s">{_esc(p)}</li>'
                for j, p in enumerate(s.data.get("points") or []))
            blocks.append(f"""
<section class="scene item" style="{style}">
  <div class="topbar"><span class="no">{s.index}<small>/{n_items}</small></span>
    <span class="label">{_esc(s.data.get('label'))}</span></div>
  <h1 class="in" style="--k:0.15s">{_esc(s.data.get('headline'))}</h1>
  <ul class="points">{pts}</ul>
  <div class="source in" style="--k:0.6s">出典：{_esc(s.data.get('source'))}</div>
</section>""")
        else:
            blocks.append(f"""
<section class="scene outro" style="{style}">
  <div class="lead in" style="--k:0.1s">{_esc(s.data.get('text'))}</div>
  <div class="hint in" style="--k:0.5s">詳しい記事は、朝刊の一覧から<br>「記事を作成」で届きます</div>
  <div class="kicker in" style="--k:0.8s">朝刊ショート ・ {_esc(date_label)}</div>
</section>""")
    caps = "".join(
        f'<div class="cap" style="--s:{c.start:.3f}s;--d:{c.end - c.start + 0.25:.3f}s">{_esc(c.text)}</div>'
        for c in cues)
    css = (Path(__file__).resolve().parent.parent / "templates" / "short.css").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
<style>{css}</style></head><body>
<div class="frame" style="--total:{total:.3f}s">
  {''.join(blocks)}
  <div class="captions">{caps}</div>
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
                    proc.stdin.write(page.screenshot(type="jpeg", quality=92))
            finally:
                browser.close()
    finally:
        proc.stdin.close()
        proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg が失敗しました（{proc.returncode}）")
    return out


def mix_audio(clips: list[Path], cues: list[Cue], total: float, out: Path) -> Path:
    """文ごとの音声を字幕の開始時刻に置いて1本にする。"""
    ffmpeg = shutil.which("ffmpeg")
    inputs: list[str] = []
    filters: list[str] = []
    for i, (clip, cue) in enumerate(zip(clips, cues)):
        inputs += ["-i", str(clip)]
        ms = int(cue.start * 1000)
        filters.append(f"[{i}:a]aresample=48000,adelay={ms}|{ms}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(clips)))
    filters.append(f"{mix}amix=inputs={len(clips)}:normalize=0,apad,atrim=0:{total:.3f},"
                   "loudnorm=I=-16:TP=-1.5:LRA=11[out]")
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", *inputs,
                    "-filter_complex", ";".join(filters), "-map", "[out]",
                    "-ac", "2", str(out)], check=True)
    return out


def make_video(script: dict, voice, out: Path, *, date_str: str) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="morning-short-"))
    try:
        scenes, cues, clips, total = build_timeline(script, voice, work)
        audio = mix_audio(clips, cues, total, work / "voice.wav")
        y, m, d = date_str.split("-")
        html = build_html(script, scenes, cues, total=total,
                          date_label=f"{int(m)}月{int(d)}日")
        return capture_video(html, total, audio, out, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---- 入口 --------------------------------------------------------------------

def post_text(script: dict, date_str: str) -> str:
    y, m, d = date_str.split("-")
    heads = " / ".join(i.get("headline", "") for i in script["items"])
    return f":clapper: {int(m)}/{int(d)} の朝刊ショート（{len(script['items'])}本）: {heads}"


def main(argv: list[str] | None = None) -> int:
    import argparse
    from datetime import datetime

    from .clients.factory import build
    from .config import load as load_config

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

    try:
        if args.script:
            script = parse_script(Path(args.script).read_text(encoding="utf-8"))
        else:
            cands = load_candidates(clients.notes, date_str)
            if not cands:
                print("その日の一覧が見つからないため作りません")
                return 0
            script = write_script(clients.llms["gemini"], cands, date_str=date_str,
                                  count=int(cfg.get("short.count", 3)))
        video = make_video(script, make_voice(cfg), out, date_str=date_str)
        print(f"動画: {video}")
        if not args.no_post:
            clients.slack.upload_files([str(video)], post_text(script, date_str))
    except Exception as exc:  # noqa: BLE001 - 動画が作れなくても朝刊の本体は止めない
        print(f"[失敗] ショート動画: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

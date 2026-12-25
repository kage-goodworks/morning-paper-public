"""その日のニュースを1本にまとめる動画の台本（章立て・Gemini への指示・検査・組み立て）。

本人の指示（2026-12-21）: 自分で見るだけなので、30分くらいまでなら1本にまとめてよい。
世の中のニュースから自分の趣味・仕事に関わるものまで、今日の情報をできるだけ知りたい。

- 章（分野）はこちらで決め、話題を15件ずつ Gemini に渡して全部の台本を書かせる。
  一度に全部書かせると出力が長すぎて途中で切れ、話題も落ちる
- 大事な話題は長く、小さな話題は1文で。セールと、同じ出来事の2つ目は読まずに「ほかにも」へ
- 1章の台本が書けなくても、残りの章で動画を作る
"""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from typing import Any

from .retry import NonRetryable
from . import script_check
from . import visuals as visuals_mod
from .short import (MAX_SENTENCE_LENGTH, Candidate, _entry, _rows, _said, _say, _source, _titles,
                    grounded_number, load_json, split_sentences)

#: 章の順番。(分野の種類, 章の名前)。種類は `script_check.topic_kind` が決める
CHAPTERS = [
    ("world", "世の中"),
    ("ai", "AI"),
    ("dev", "開発・クラウド"),
    ("security", "セキュリティ"),
    ("industry", "IT業界・仕事"),
    ("life", "ガジェット"),
    ("music", "音楽"),
    ("hobby", "ゲーム・アニメ・3D"),
]
#: 章ごとに足す指示（本人の要望、2026-12-23）
CHAPTER_RULES = {
    "ガジェット": "【この章】商品は、メーカー名と商品名を speech で必ず言う。何が便利になるか、だれに向くか、いくらかを言う。値下げの記事は skip にせず、"
                  "元の値段・今の値段・いつまでかを言う。割引率（30％オフなど）が本文にあれば必ず言う。本文に無ければ、セールとは言わない。本文に「チャンネル:」がある話題は YouTube の動画。"
                  "だれのおすすめかを最初に言い、すすめる理由を言う（弱い点は、本文にあるときだけ）。メーカーの提供品なら、そう言う。"
                  "商品が2つ以上なら size は big にし、speech では一番の推しと値段を言って、残りは products に任せる。",
    "音楽": "【この章】ライブなら日程・会場、チケットなら受付や発売の日を、本文にあれば必ず言う。"
            "本文の無い話題は、題名にあることだけを small で言う。曲やアルバムなら、曲名・配信日・何の主題歌かを言う。チケットの受付は宣伝として skip にしない。",
    "ゲーム・アニメ・3D": "【この章】ゲームの新作は、どんなジャンルで、何が新しい遊びなのかを最初に言う。"
                          "人気の話なら、評価や売れた数などの根拠を言う。個人や少人数が作ったもの、AI を使ったものなら、"
                          "そのことも言う。アニメは、放送や公開の日と、どこが注目されているかを言う。",
}

#: Gemini に1回で渡す話題の数。1件の台本は400トークンほど
BATCH = 15
#: 書き直させる回数の上限（1まとまりにつき）
MAX_REWRITES = 2

#: 中身の無い話の指摘の目印
EMPTY = "中身が無い"
#: 当てはまらなければ直さなくてよい指摘の目印。1回だけ確かめさせる
OPTIONAL = "なら、そのままでよい"

#: 価格を必ず言う章（商品とゲーム）
PRICED = ("life", "hobby")
#: 本文に金額があれば、商品の値段かどうかを確かめさせる章（投資額や被害額のこともある）
MAYBE_PRICED = ("ai", "dev", "industry")
#: 同じ出来事かもしれない組として、AI に確かめさせる似かたの下限と数
ALIKE, MAX_ALIKE = 0.14, 20
#: 題名だけで話しても中身の無い、音楽のまとめページ
_INDEX_PAGE = re.compile(r"^(?!.*(?:発売|決定|受付|配信|開催)).*(?:セットリスト|セトリ|歌詞|まとめ(?![たてる]))")
#: 同時に頼む数
PARALLEL = 3
#: 本文が無くても話す音楽の話題の、題名の長さの下限
TITLE_ONLY = 24
#: 大きさごとの文の数。(下限, 上限)
SIZES = {"big": (3, 4), "normal": (2, 3), "small": (2, 2)}
#: 読み上げの速さの目安（字/秒）。動画の長さの見積りに使う
CHARS_PER_SECOND = 7.0


def chapter_of(cand: Candidate) -> str:
    """話題の入る章の種類。純粋関数。"""
    if cand.code == "gadget" and any("//forest.watch.impress.co.jp/" in u for u in cand.urls):
        # 窓の杜はソフトの記事。ガジェットの章を商品の話に空ける
        kind = script_check.topic_kind(_titles(cand))
        return kind if kind in ("ai", "security") else "dev"
    if cand.code == "hobby" and script_check.is_thing(cand.title):
        return "life"                       # ゲームの情報元に載った周辺機器（値下げも知らせる）
    kind = script_check.topic_kind(_titles(cand), cand.code, cand.category)
    if kind == "life" and cand.code == "gadget" and not any("youtube.com/" in u for u in cand.urls) \
            and script_check.is_ai_software(_titles(cand), cand.excerpt):
        return "ai"
    return kind if kind in dict(CHAPTERS) else "industry"


def plan(cands: list[Candidate]) -> list[tuple[str, list[Candidate]]]:
    """話題を章に分け、(章の名前, 話題) のまとまりにする。1件も落とさない。純粋関数。"""
    groups: dict[str, list[Candidate]] = {}
    for cand in cands:
        groups.setdefault(chapter_of(cand), []).append(cand)
    out = []
    for kind, name in CHAPTERS:
        rows = groups.get(kind, [])
        parts = -(-len(rows) // BATCH)              # 端数が1件だけのまとまりを作らず、均等に分ける
        for i in range(parts):
            out.append((name, rows[i::parts]))
    return out


def build_prompt(genre: str, cands: list[Candidate], *, date_str: str, profile: str = "") -> str:
    """1まとまり分の台本を書かせる指示文。純粋関数。"""
    lines = [
        f"{date_str} のニュース動画の「{genre}」の章の台本を書いてください（{len(cands)}件）。"
        "語り手は VOICEVOX の「ずんだもん」、見る人は PROFILE の1人だけです。",
        "",
        "【目的】ニュースをじっくり読むのが苦手な人が、今日の動きをひととおり知れるようにする。"
        "テンポよく、でも事実は正確に。",
        "【全部書く】一覧の話題は1件も落とさず items に入れる。例外は3つだけで、skip に story_id を入れる: "
        "①宣伝・セール・資料配布だけの記事 ②同じ出来事の2件目以降（詳しい方を items に残す）"
        " ③読者の意見や体験談を募るだけの記事。",
        "【size】話題の大きさ。big=影響を受ける人が多い・生活や仕事が変わる・見る人に深く関わる（1〜3件）、"
        "normal=ふつう、small=小さな更新や、知らなくても困らないもの。",
        "【score】0〜100。見る人にとっての大事さ。",
        f"【mine】PROFILE にある道具・仕事・制作・趣味そのものの話題だけ true（この一覧では多くて{max(1, len(cands) // 5)}件）。"
        "true なら最後の文で、見る人にどう関わるかを具体的に言う（例: 「朝の自動処理にも使えそうなのだ。」）。"
        "「参考になる」「大切なのだ」のような、どの話題にも言える結び方はしない。false の話題では見る人に触れない。",
        "【speech】読み上げ。big は3〜4文、normal は2〜3文、small は2文。何が起きたか → 具体的な中身"
        "（数字・名前・いつから）→ だから何が変わるか、の順。背景を知らない人にも分かるよう、"
        "専門用語はやさしく言い換える。題名のくり返しだけで終わらせない。",
        "【結果まで言う】「〜を発表したのだ」「〜の記事なのだ」「〜を解説したのだ」で終わらせない。"
        "何ができるようになったか、何が分かったか、結論・数字・誰に何が変わるかを、本文から必ず言う。"
        "調査・検証・レビュー・解説の記事なら、その結果や結論を言う。"
        "ランキング・投票なら、本文にある1位や上位の名前を言う。",
        "【価格】商品・ゲーム・ソフト・サービスの話題で、本文に価格（円・ドル）があれば、speech で必ず言い、"
        "number にも入れる（例: 「4,580円」）。無料なら「無料」と言う。値引きがあり、元の値段も本文にあれば、"
        "number は今の値段、was は元の値段にし、speech で両方言う（例: 「9,990円が、今は7,490円なのだ。」）。"
        "元の値段が本文に無ければ was は空文字。計算や推測で出さない。",
        "【products】1つの話題で商品を2つ以上すすめているときだけ、5つまで入れる。name は24字以内の商品名、"
        "price は今の値段、was は元の値段。本文に無い値段は空文字。それ以外の話題は空の配列。",
        "【日付】本文の「明日（12月24日）」のような語は、記事が出た日から見た言い方で、この動画の日とは"
        "ずれる。「明日」「今日」「昨日」とは言わず、かっこの中の日付で言う。日付が分からなければ言わない。",
        *([CHAPTER_RULES[genre]] if genre in CHAPTER_RULES else []),
        f"【1文の長さ】どの文も15〜32字（長くても{MAX_SENTENCE_LENGTH}字）。長くなるなら2文に分ける。",
        "【ずんだもん口調】語尾は「〜のだ」「〜なのだ」。事件・事故・災害・訃報では、ふざけず淡々と。"
        "事実・数字・固有名詞は渡した本文どおり。誇張しない。推測は書かない。本文から分からない"
        "ことには触れない。",
        "【読み上げの表記】speech は英字の製品名・社名をカタカナ読みにし、語の間に「・」を入れない"
        "（例: Gemini Live→ジェミニライブ、AWS→エーダブリューエス）。読みにくい人名・地名はひらがなにする。"
        "caption は画面に出す字幕で、**speech と同じ文をそのまま**、名前だけ元の表記に戻したもの。"
        "文の数も同じにする。",
        "【keys】speech の1文につき1つ、その文の要点になる語（10字以内。数字や固有名詞。元の表記）。",
        *visuals_mod.prompt_lines(),
        "【見出し】headline は12字以内、2つの塊に分けて「/」で区切る（例: 「Gemini/話しながら聞く」）。"
        "emphasis は headline の中で一番大事な語を1つ、headline と同じ表記で。",
        "【number】その話題で一番効く数字を単位つきで（例: 「39件」。7字以内）。本文か題名に"
        "書いてある数字だけ。日付や版番号しか無ければ空文字。",
        "【note】見出しに添える補足（18字以内。誰の発表か、どこの話かなど）。",
        "【point】動画の最初の「今日のポイント」で言う、名詞で終わる20字以内の短い言い方"
        "（例: 「北陸新幹線の運転再開」）。speech と caption で表記を分ける。",
        "【知識】big と normal には、あとで読み返す知識メモも書く。topic は主題名（TOPICS にあればその名前を"
        "そのまま、無ければ製品名・技術名・会社名。「なし」とは書かない）。facts は本文から分かる事実を"
        "1〜3個。use は見る人の環境・仕事・趣味に取り入れられる点を1文（無ければ空文字）。",
        "",
        "次の JSON だけを返してください（前後に説明を書かない）。",
        '{"items": [{"story_id": "s_xxxxxx", "size": "normal", "score": 60, "mine": false,',
        '   "headline": "塊1/塊2", "emphasis": "大事な語", "number": "", "was": "", "note": "補足",',
        '   "products": [{"name": "商品名", "price": "", "was": ""}],',
        '   "speech": "読み上げ", "caption": "字幕", "keys": ["要点"],',
        '   "visuals": [{"act": "動き", "a": {"icon": "物", "label": "札"}, "b": null}],',
        '   "point": {"speech": "読み上げ", "caption": "字幕"},',
        '   "topic": "主題名", "facts": ["事実"], "use": "活かし方"}],',
        ' "skip": ["s_xxxxxx"]}',
        "",
    ]
    if profile.strip():
        lines.append("--- PROFILE（見る人） ---")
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


def _point(raw: Any, cand: Candidate) -> dict:
    """「今日のポイント」で言う短い言い方。使えなければ空。"""
    raw = raw if isinstance(raw, dict) else {}
    say = re.sub(r"な?のだ$", "", str(raw.get("speech") or "").strip().rstrip("。"))
    show = re.sub(r"な?のだ$", "", str(raw.get("caption") or say).strip().rstrip("。"))
    if not say or script_check.relative_days(say + " " + show) or max(len(say), len(show)) > 40 or "。" in say + show \
            or script_check.wrong_names(say + " " + show, _source(cand)) \
            or not script_check.covered(show, _source(cand)):
        return {}
    return {"speech": say, "caption": show}


def read_reply(raw: str) -> dict:
    """AI の返事の JSON を読む。途中が壊れていたら、読める話題だけを拾う。1件も読めなければ ValueError。純粋関数。

    15件のうち1か所の書き間違いで全部を捨て、半分に分けて頼み直しても同じことが起きて、
    ガジェットの章の半分が見出しだけになった（2026-12-23）。拾えなかった話題は書き足させる。
    """
    text = (raw or "").strip()
    decoder = json.JSONDecoder(strict=False)        # 文字列の中の生の改行は許す
    if "{" not in text:
        raise ValueError("台本の JSON が見つからない")
    try:
        data = decoder.raw_decode(text, text.index("{"))[0]     # 後ろに続く余計な文字は見ない
        if isinstance(data, dict) and ("items" in data or "skip" in data):
            return load_json(json.dumps(data))
        broken = ValueError("台本の JSON に items が無い")
    except json.JSONDecodeError as exc:
        broken = exc
    rows, at = [], text.find("{")
    while at >= 0:                              # 外側の括弧から順に、読める話題を拾う
        step = at + 1
        try:
            row, end = decoder.raw_decode(text, at)
            if isinstance(row, dict) and row.get("story_id"):
                rows.append(row)
                step = end
        except json.JSONDecodeError:
            pass
        at = text.find("{", step)
    if not rows:
        raise broken
    skip = re.search(r'"skip"\s*:\s*\[([^\[\]{}]*)\]', text)
    return load_json(json.dumps({"items": rows,
                                 "skip": re.findall(r'"([^"]+)"', skip[1]) if skip else []}))


def read_products(raw: Any, source: str) -> list[dict]:
    """すすめている商品の一覧。元の文に無い名前と値段は使わない。2つ未満なら空。純粋関数。"""
    out: list[dict] = []
    for row in _rows(raw):
        name = " ".join(str(row.get("name") or "").split())[:30] if isinstance(row, dict) else ""
        if not name or script_check.covered(name, source) < 0.7 or name in [g["name"] for g in out]:
            continue
        price, was = script_check.price_near(name, row.get("price"), row.get("was"), source)
        out.append({"name": name, "price": price, "was": was})
    # 工作の部品のように、値段が1つも分からない2件だけの一覧は出さない
    return out[:5] if len(out) >= 3 or len(out) == 2 and any(g["price"] for g in out) else []


def _speak(item: dict, cand: Candidate) -> dict:
    """読み上げと字幕の言い方のうち、機械で直せるものを直す。純粋関数。"""
    fixed = {k: script_check.zunda(script_check.drop_day_word(str(item.get(k) or "")))
             for k in ("speech", "caption")}
    # 字幕に読み上げ用の「5点6」が残ったら 5.6 に戻す
    source = _source(cand)
    known = script_check.numbers(source)
    shown = script_check.point_numbers(fixed["caption"], source)
    if script_check.numbers(shown) <= known | script_check.numbers(fixed["caption"]):
        fixed["caption"] = shown
    return {**item, **fixed}


def parse_items(raw: str, cands: list[Candidate], problems: list[str] | None = None) -> list[dict]:
    """Gemini の返した1まとまり分を検査し、話題の場面の列にする。読めなければ ValueError。純粋関数。

    一覧に無い話題、元記事に無い会社名を言う場面、セールは使わない。`problems` には、
    指示どおりでなかった点を書き足す（書き直しの依頼に使う）。
    """
    problems = problems if problems is not None else []
    data = read_reply(raw)
    by_id = {c.story_id: c for c in cands}
    out: list[dict] = []
    used: set[str] = set()
    for item in _rows(data.get("items")):
        sid = str(item.get("story_id")) if isinstance(item, dict) else ""
        if sid not in by_id or sid in used:
            continue
        cand = by_id[sid]
        if script_check.is_sale(_titles(cand), "gadget" if cand.code == "hobby" and chapter_of(cand) == "life" else cand.code):
            used.add(sid)
            continue
        item = _speak(item, cand)
        size = str(item.get("size"))
        size = size if size in SIZES else "normal"
        least, most = SIZES[size]
        said = split_sentences(str(item.get("speech") or ""))
        shown = split_sentences(str(item.get("caption") or ""))
        if len(said) > most:                    # 長すぎる説明は頭から使う（文の途中では切らない）
            item = {**item, "speech": "".join(said[:most]),
                    "caption": "".join(shown[:most]) if len(shown) == len(said) else "",
                    "keys": _rows(item.get("keys"))[:most]}
        try:
            part = _say(item)
        except (TypeError, ValueError, AttributeError):     # 絵の指定の型違いで、まとまり全部を失わない
            part = _say({**item, "visuals": []})
        if not part["headline"] or not part["speech"]:
            problems.append(f"{sid}: headline か speech が空")
            continue
        names = script_check.wrong_names(_said(part), _source(cand))
        if names:
            problems.append(f"{sid}: {'・'.join(names)} は題名と本文に出てこない。別の話題と混ざっている")
            continue
        odd = script_check.wrong_numbers(_said({**part, "keys": []}), _source(cand))
        if odd:
            problems.append(f"{sid}: 数字 {'・'.join(dict.fromkeys(odd))} が題名と本文に無い")
        said = split_sentences(part["speech"])
        if script_check.only_news(said):
            problems.append(f"{sid}: 「発表した・公開した」だけで{EMPTY}。何ができるか・何が分かったか・"
                            "結論を本文から言う")
        cost = script_check.prices(_source(cand)) if chapter_of(cand) in PRICED else []
        number = grounded_number(part["number"], [cand])
        if re.fullmatch(r"(?:19|20)\d\d年", number):       # 年だけを大きく出しても意味が伝わらない
            number = ""
        source = _source(cand)
        if chapter_of(cand) == "life":
            rate = script_check.missed_discount(part["speech"], source)
            if rate:
                problems.append(f"{sid}: 本文に{rate}オフとある。この商品の値引きなら speech で言う（別の商品の話{OPTIONAL}）")
            if script_check.false_sale(part["speech"], source):
                problems.append(f"{sid}: 値引きの話が本文に見当たらない。無ければ、セールや値下げとは言わない（値引きの話が本文にある{OPTIONAL}）")
        free = "無料" in part["number"] and "無料" in source
        if free:
            number = "無料"
        now, was = script_check.price_pair(number, item.get("was"), source) if chapter_of(cand) in PRICED else ("", "")
        goods = read_products(item.get("products"), source) if chapter_of(cand) == "life" else []
        if chapter_of(cand) in PRICED and not was and not goods and script_check.looks_discounted(source):
            problems.append(f"{sid}: 本文に値段が2つ以上ある。元の値段と今の値段なら、was と number に入れて"
                            f"speech で両方言う（別の商品や別の型の値段{OPTIONAL}）")
        elif was and not script_check.same_price(part["speech"], was):
            problems.append(f"{sid}: 元の値段（{was}）も speech で言う")
        elif item.get("was") and not was and chapter_of(cand) in PRICED \
                and script_check.same_price(part["speech"], str(item["was"])):
            problems.append(f"{sid}: {item['was']} は元の値段と確かめられない。元の値段としては言わず、was も空にする")
        if cost and not (free and "無料" in part["speech"]) and not (script_check.same_price(part["speech"], _source(cand))
                         and script_check.same_price(number, _source(cand))):
            problems.append(f"{sid}: 本文にある価格（{cost[0]}）を speech で言い、number にも入れる")
        elif not cost and chapter_of(cand) in MAYBE_PRICED and not script_check.prices(part["speech"]):
            money = script_check.prices(_source(cand))
            if money:
                problems.append(f"{sid}: 本文に金額（{'・'.join(money[:3])}）がある。商品やサービスの価格なら"
                                f"speech で言う（投資額や被害額{OPTIONAL}）")
        if script_check.not_zunda(said):
            problems.append(f"{sid}: 語尾が「〜のだ」「〜なのだ」でない文がある")
        days = script_check.relative_days(" ".join([part["headline"], part["speech"], part["caption"]]))
        if days:
            problems.append(f"{sid}: 「{'・'.join(days)}」は動画の日とずれる。「12月24日」のような日付で言う")
        kana = script_check.kana_names(part["caption"], part["speech"], _titles(cand))
        if kana:
            problems.append(f"{sid}: caption がカタカナ読みのまま。{'・'.join(kana)} など名前は元の表記にする")
        if len(said) < least:
            problems.append(f"{sid}: {size} なのに speech が{len(said)}文しか無い。{least}文にする")
        if any(len(x) > MAX_SENTENCE_LENGTH for x in said):
            problems.append(f"{sid}: {MAX_SENTENCE_LENGTH}字を超える文がある。2文に分ける")
        used.add(sid)
        try:
            score = max(0.0, min(100.0, float(item.get("score"))))
        except (TypeError, ValueError):
            score = 50.0
        out.append({**{k: part[k] for k in ("headline", "emphasis", "number", "note", "speech",
                                            "caption", "keys", "visuals")},
                    "kind": "item", "story_id": sid, "size": size, "score": score,
                    "mine": item.get("mine") is True, "image": cand.image_url,
                    "number": number, "was": was, "products": goods,
                    "point": _point(item.get("point"), cand),
                    "entry": {**_entry({**item, "story_id": sid, "score": score}, part["caption"]),
                              "price": now, "was": was, "products": goods}})
    skipped = {str(x) for x in _rows(data.get("skip"))}
    missing = [c.story_id for c in cands if c.story_id not in used and c.story_id not in skipped]
    problems.extend(f"{sid}: items に無い。書き足す" for sid in missing)
    if not out and not skipped:
        raise ValueError("台本に話題が無い")
    return out


def write_batch(llm, genre: str, cands: list[Candidate], *, date_str: str, profile: str = "",
                topics: list[str] | None = None, until: float | None = None) -> dict:
    """1まとまりの台本を書かせ、検査で見つけた点を返して書き直させる。

    書き直しで消えた話題は、前の台本の分を使う（直して話題が減ることをなくす）。
    """
    def ask_for(rows: list[Candidate]) -> str:
        text = build_prompt(genre, rows, date_str=date_str, profile=profile)
        return text + ("\n\n--- TOPICS（既にある主題名） ---\n" + "、".join(topics) if topics else "")

    def rank(notes: list[str]) -> tuple[bool, int]:     # 中身の無い版は、いちばん後回し
        return any(EMPTY in x for x in notes), sum(OPTIONAL not in x for x in notes)

    kept: dict[str, dict] = {}
    faults: dict[str, list[str]] = {}       # 話題ごとの、いま使う版に残っている指摘
    written: dict[str, dict] = {}           # 話題ごとの、AI が返したままの台本
    rows, ask, model = cands, ask_for(cands), ""
    for turn in range(1 + MAX_REWRITES):
        if turn and until is not None and time.monotonic() > until:
            break
        problems: list[str] = []
        try:
            raw = llm.complete(ask, "short")
            items = parse_items(raw, rows, problems)
        except Exception as exc:
            if not turn:
                raise                       # 1回目から書けないときは、呼び出し側のやり直しに任せる
            if isinstance(exc, ValueError):     # 返事が崩れただけなら、もう1回頼む
                continue
            break
        model = str(getattr(llm, "last_model", "") or "")
        found = {c.story_id: [p for p in problems if p.startswith(f"{c.story_id}:")
                              and not (turn and OPTIONAL in p)] for c in rows}
        got = {p["story_id"]: p for p in items}
        replies = {str(x.get("story_id")): x for x in _rows(read_reply(raw).get("items"))
                   if isinstance(x, dict)}
        for sid, notes in found.items():    # 指摘が前の版より増えた話題は、前の版を使う
            if sid in got and (sid not in kept or rank(notes) <= rank(faults.get(sid, []))):
                kept[sid], faults[sid] = got[sid], notes
                written[sid] = replies.get(sid, {})
            elif sid not in kept:
                faults[sid] = notes
        # 直す話題だけを頼み直す。全部を書き直させると返事が長く、崩れたり別の所が変わったりする
        if turn:                            # 価格かどうかの確かめは1回で終える
            faults = {sid: [x for x in notes if OPTIONAL not in x] for sid, notes in faults.items()}
        rows = [c for c in cands if faults.get(c.story_id)]
        if not rows:
            break
        before = [written[c.story_id] for c in rows if written.get(c.story_id)]
        ask = (ask_for(rows) + "\n\n--- 前回の台本 ---\n"
               + json.dumps({"items": before}, ensure_ascii=False) + "\n\n--- 直す所 ---\n"
               + "\n".join(f"- {p}" for c in rows for p in faults[c.story_id])
               + "\n\n直す所だけを直し、ほかはそのまま、この一覧の話題を全部入れた JSON を返してください。")
    # 書き直しても「発表した」だけの話は、話す中身が無いので見出しだけにする
    return {"items": [p for sid, p in kept.items() if not any(EMPTY in x for x in faults[sid])],
            "problems": [x for notes in faults.values() for x in notes], "model": model}


def seconds_of(part: dict) -> float:
    """1場面の長さの見積り（秒）。純粋関数。"""
    return len(part["speech"]) / CHARS_PER_SECOND + 0.2


def trim(items: list[dict], limit_seconds: float) -> list[dict]:
    """長さの上限に収まるよう、大事な話題から残す。純粋関数。"""
    total, keep = 0.0, set()
    for part in sorted(items, key=lambda p: -p["score"]):
        if total + seconds_of(part) <= limit_seconds:
            total += seconds_of(part)
            keep.add(part["story_id"])
    return [p for p in items if p["story_id"] in keep]


def pick_points(chapters: list[dict]) -> list[dict]:
    """「今日のポイント」の3つ。世の中から1つ、自分向けから1つ、残りは大事な順。純粋関数。"""
    rows = [(s["genre"], p) for s in chapters for p in s["parts"] if p.get("point")]
    rows.sort(key=lambda r: -r[1]["score"])
    world = [r for r in rows if r[0] == CHAPTERS[0][1]][:1]
    mine = [r for r in rows if r[1]["mine"] and r not in world][:1]
    rest = [r for r in rows if r not in world and r not in mine]
    return [p for _, p in (world + mine + rest)[:3]]


def likely_same(items: list[dict]) -> list[tuple[str, str]]:
    """言葉の重なりが多い話題の組。似ている順。純粋関数。

    90件を一度に見せるだけでは、市議の問責の話が2回、同じハッカー集団の起訴が2回残った（2026-12-23）。
    """
    texts = {p["story_id"]: f"{p['headline']} {p['caption']} {p.get('note') or ''}" for p in items}
    scored = [(max(script_check.covered(texts[a], texts[b]), script_check.covered(texts[b], texts[a])), a, b)
              for a, b in combinations(texts, 2)]
    return [(a, b) for score, a, b in sorted(scored, reverse=True)[:MAX_ALIKE] if score >= ALIKE]


def _same_reply(raw: str) -> dict:
    data = json.JSONDecoder(strict=False).raw_decode(raw, raw.index("{"))[0]
    return data if isinstance(data, dict) else {}


def same_events(llm, items: list[dict], rest: list[Candidate] = (),
                links: dict[str, set[str]] | None = None) -> list[list[str]]:
    """別々の章やまとまりに分かれた、同じ出来事の話題の組（story_id）。

    台本はまとまりごとに書かせるので、同じ発表が2回出ることを、書いた AI は知らない。
    `rest` は台本に入らなかった話題（題名だけを見せる）。組には入れず、`links` に
    {story_id: 同じ出来事の、台本のある話題} を書き足す（題名だけの話題が間に入って、話す話題どうしがつながらないように）。
    """
    known = {p["story_id"] for p in items}
    titled = {c.story_id for c in rest}
    alike = likely_same(items)
    prompt = "\n".join([
        "次はニュース動画で話す話題の一覧です。同じ出来事・同じ発表を伝えている話題の組を見つけてください。",
        "1つの事件や災害の続報（新しい目撃者・捜査・会見・報告の内容など）も、同じ組にする。",
        "同じ政策や同じ議題の、決まったことのニュースと解説・論点の記事も、同じ組にする（例: 医療費の負担見直しの見送りと、その解説）。",
        "同じ会社や同じ分野というだけの、別の出来事は組にしない。迷ったら組にしない。",
        '次の JSON だけを返す: {"same": [["story_id", "story_id"]]}（無ければ空の配列）', "",
        *(f"{p['story_id']} {p['headline'].replace('/', ' ')}: {p['caption']}" for p in items),
        *(f"{c.story_id} （題名だけ） {' '.join(c.title.split())}" for c in rest),
        *(["", "次の組は言葉が似ています。1組ずつ、同じ出来事かどうかを必ず確かめてください（似ているだけの別の話も混ざっています）。",
           *(f"{a} と {b}" for a, b in alike)] if alike else [])])
    groups: list[list[str]] = []
    for row in _rows(_same_reply(llm.complete(prompt, "short")).get("same")):
        ids = list(dict.fromkeys(x for x in _rows(row)
                                 if isinstance(x, str) and x in known))
        if links is not None and len(ids) <= 5:
            for x in _rows(row):
                if isinstance(x, str) and x in titled:
                    links.setdefault(x, set()).update(ids)
        for other in [g for g in groups if set(g) & set(ids)]:      # [A,B] と [B,C] は1組にする
            groups.remove(other)
            ids = list(dict.fromkeys(other + ids))
        groups.append(ids)
    return [g for g in groups if 2 <= len(g) <= 5]      # 大きすぎる組は、分野でまとめてしまった誤り


def drop_repeats(items: list[tuple[str, dict]], groups: list[list[str]]) -> list[tuple[str, dict]]:
    """同じ出来事の組から、一番詳しい話題だけを残す。純粋関数。"""
    by_id = {p["story_id"]: p for _, p in items}
    drop = set()
    for ids in groups:
        best = max(ids, key=lambda i: (len(by_id[i]["speech"]), by_id[i]["score"]))
        drop.update(i for i in ids if i != best)
    return [(g, p) for g, p in items if p["story_id"] not in drop]


def _date_words(date_str: str) -> str:
    _, m, d = date_str.split("-")
    return f"{int(m)}月{int(d)}日"


def assemble(items: list[tuple[str, dict]], cands: list[Candidate], *, date_str: str,
             limit_seconds: float, same: dict[str, set[str]] | None = None) -> dict:
    """書けた話題を章に組み、{"shorts": [章]} にする。話題が1つも無ければ ValueError。純粋関数。

    読まない話題（セール・重複・書けなかったもの・長さからあふれたもの）は、その章の「ほかにも」へ入れる。
    `same` は {story_id: 同じ出来事の話題}。相手を実際に話すなら、動画には出さず、スレッドにだけ載せる。
    """
    told = {p["story_id"] for p in trim([p for _, p in items], limit_seconds)}
    if not told:
        raise ValueError("台本に話題が無い")
    names = dict(CHAPTERS)
    chapters = []
    for _, name in CHAPTERS:
        parts = sorted((p for g, p in items if g == name and p["story_id"] in told),
                       key=lambda p: -p["score"])
        more = [{"story_id": c.story_id, "title": c.title,
                 "same": bool(told & (same or {}).get(c.story_id, set()))} for c in cands
                if names[chapter_of(c)] == name and c.story_id not in told]
        if parts:
            chapters.append({"kind": "genre", "genre": name, "parts": parts, "more": more,
                             "entries": [p.pop("entry") for p in parts]})
        elif more:                          # 話せる話題の無い章は作らず、見出しは前の章に付ける
            (chapters[-1] if chapters else {"more": []})["more"].extend(more)
    listed = {x["story_id"] for s in chapters for x in s["entries"] + s["more"]}
    chapters[0]["more"] += [{"story_id": c.story_id, "title": c.title} for c in cands
                            if c.story_id not in listed]

    points = pick_points(chapters)
    day = _date_words(date_str)
    opening = [{**_say({"headline": f"{day}/今日のニュース", "emphasis": day,
                        "speech": f"{day}のニュースを、{len(told)}件まとめてお届けするのだ。"}), "kind": "hook"}]
    if points:
        intro = f"今日のポイントは{len(points)}つなのだ。"
        said, shown = (intro + "".join(f"{i}つめは、{p['point'][k]}なのだ。" for i, p in enumerate(points, 1))
                       for k in ("speech", "caption"))
        opening.append({**_say({"speech": said, "caption": shown}), "kind": "overview",
                        "points": [p["point"]["caption"] for p in points]})
    for i, chapter in enumerate(chapters):
        genre = chapter["genre"]
        lead = "まずは" if not i else "最後は" if i == len(chapters) - 1 else "続いては"
        chapter["parts"].insert(0, {**_say({
            "headline": f"{genre}/{len(chapter['parts'])}件", "emphasis": genre,
            "speech": f"{lead}、{genre.replace('・', '、')}のニュースなのだ。",
            "caption": f"{lead}、{genre}のニュースなのだ。"}), "kind": "next"})
    chapters[-1]["parts"].append({**_say({"headline": "また/明日なのだ", "emphasis": "明日",
                                          "speech": "今日のニュースは以上なのだ。"}), "kind": "next"})
    return {"shorts": [{"kind": "top", "genre": "今日のポイント", "parts": opening, "entries": [],
                        "more": []}, *chapters]}


def add_notices(script: dict, notices: list[dict]) -> None:
    """セールの予告を、動画の最初（今日のポイントの後）に入れる。"""
    if notices:
        opening = script["shorts"][0]
        opening["parts"] += [{**_say(n), "kind": "next"} for n in notices]
        opening["notices"] = [{"title": n["title"], "url": n["url"]} for n in notices]


def write_script(llm, cands: list[Candidate], *, date_str: str, profile: str = "",
                 topics: list[str] | None = None, until: float | None = None,
                 limit_minutes: float = 25.0) -> dict:
    """その日の全部の台本。書けないまとまりがあっても、残りで作る。全部書けなければ例外。

    `until`（monotonic）を過ぎたら、まだ頼んでいないまとまりと書き直しは頼まない。
    """
    # 本文が無い・別の記事の本文が付いた話題は、話す中身が無いので見出しだけにする
    # 追う歌手の話題は、検索が題名しか返さない。題名に中身があるので、その範囲で話す
    batches = plan([c for c in cands if script_check.has_own_body(_titles(c), c.excerpt)
                    or c.code == "music" and not c.excerpt.strip()
                    and not _INDEX_PAGE.search(c.title)
                    and max(map(len, [c.title, *c.article_titles])) >= TITLE_ONLY])
    if not batches:
        raise NonRetryable("本文のある話題が無い")

    def work(batch) -> dict:
        genre, rows = batch
        if until is not None and time.monotonic() > until:
            return {"items": [], "problems": [f"{genre}: 時間切れで書けなかった"], "model": ""}
        try:
            return write_batch(llm, genre, rows, date_str=date_str, profile=profile,
                               topics=topics, until=until)
        except Exception as exc:  # noqa: BLE001 - 1まとまりの失敗で全部を失わない
            return {"items": [], "problems": [f"{genre}: 台本を書けなかった（{type(exc).__name__}"
                                             + (f" {exc.msg} {exc.pos}/{len(exc.doc)}字"
                                                if isinstance(exc, json.JSONDecodeError) else "") + "）"],
                    "model": "", "error": exc}

    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        results = list(pool.map(work, batches))
        # 書けなかったまとまりは、半分ずつに分けて1回だけ頼み直す（混雑や、長い返事が崩れた日）
        again = [i for i, r in enumerate(results) if r.get("error") and len(batches[i][1]) > 1]
        if again and (until is None or time.monotonic() < until):
            halves = [(batches[i][0], half) for i in again
                      for half in (batches[i][1][::2], batches[i][1][1::2])]
            redone = list(pool.map(work, halves))
            for k, i in enumerate(again):
                pair = redone[2 * k:2 * k + 2]
                if any(r["items"] for r in pair):
                    results[i] = {"items": [p for r in pair for p in r["items"]],
                                  "problems": [p for r in pair for p in r["problems"]],
                                  "model": next((r["model"] for r in pair if r["model"]), "")}
    if not any(r["items"] for r in results):
        # 半分ずつの頼み直しまで済んでいる。外側の再試行でもう一度全部を頼まない
        cause = next((r["error"] for r in results if r.get("error")), None)
        raise NonRetryable(f"台本を書けなかった（{type(cause).__name__ if cause else '話題が無い'}）")
    items = [(genre, p) for (genre, _), r in zip(batches, results) for p in r["items"]]
    problems = [p for r in results for p in r["problems"]]
    same: dict[str, set[str]] = {}
    if len(items) > 1 and (until is None or time.monotonic() < until):
        try:
            told = {p["story_id"] for _, p in items}
            groups = same_events(llm, [p for _, p in items], [c for c in cands if c.story_id not in told], same)
            items = drop_repeats(items, groups)
            for ids in groups:
                for i in ids:
                    same.setdefault(i, set()).update(ids)
            for i, others in same.items():      # 題名だけの話題の相手が、重複で落ちた話題のこともある
                others.update(*(ids for ids in groups if others & set(ids)))
        except Exception as exc:  # noqa: BLE001 - 重複が残るだけなので、動画は作る
            problems.append(f"同じ出来事の話題をまとめられなかった（{type(exc).__name__}）")
    script = assemble(items, cands, date_str=date_str, limit_seconds=limit_minutes * 60, same=same)
    return {**script, "problems": problems,
            "model": "・".join(sorted({r["model"] for r in results if r["model"]}))}

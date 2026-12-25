"""動画の台本の検査。AI が指示を守らなかった所を見つける（純粋関数だけ）。

2026-12-20 の初回で、指示文に書いてあっても守られないことが分かった:
OpenAI の新モデルを見出しで「グーグル新モデル」と書く、セールを冒頭に出す、3場面の説明を
1場面で済ませる、セキュリティの欄に旅行用品が並ぶ。見つけた点は `digest.write_batch` が
AI へ返して書き直させ、直らなければ `digest.parse_items` がその話題を使わない。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone

#: 会社と製品の呼び名。同じ行は同じもの。行の先頭が会社名
_NAMES = [
    ["OpenAI", "オープンAI", "オープンエーアイ", "ChatGPT", "チャットGPT", "チャットジーピーティー"],
    ["Google", "グーグル", "Gemini", "ジェミニ", "ジェミナイ"],
    ["Anthropic", "アンソロピック", "Claude", "クロード"],
    ["Microsoft", "マイクロソフト", "Windows", "ウィンドウズ", "Copilot", "コパイロット"],
    ["Apple", "アップル", "iPhone", "アイフォーン", "アイフォン"],
    ["Amazon", "アマゾン", "AWS", "エーダブリューエス"],
    ["Meta", "メタ社"],
    ["NVIDIA", "エヌビディア"],
    ["GitHub", "ギットハブ"],
    ["テスラ", "Tesla"],
    ["ソニー", "Sony"],
    ["任天堂", "Nintendo"],
    ["サムスン", "Samsung"],
]


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower()


def _has(name: str, text: str) -> bool:
    name = _plain(name)
    if re.fullmatch(r"[a-z0-9 ]+", name):       # 英字は語として（Meta が metal に当たらない）
        return bool(re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", text))
    if re.fullmatch(r"[ァ-ヶー]+", name):       # 「ワークロード」の中の「クロード」に当てない
        return bool(re.search(rf"(?<![ァ-ヶー]){name}", text))
    return name in text


def wrong_names(text: str, source: str) -> list[str]:
    """台本の文に出てくる会社のうち、元の題名・本文に出てこないもの。純粋関数。"""
    said, given = _plain(text), _plain(source)
    return [row[0] for row in _NAMES
            if any(_has(n, said) for n in row) and not any(_has(n, given) for n in row)]


#: 桁の字も含める（30万 と 30億 を同じにしない）
#: 「1.2.3」は1つの版番号。「3D」の3は数えない
_NUMBER = re.compile(r"\d+(?:\.\d+)*[万億兆]?(?!\d|\.\d|[Dd](?![A-Za-z]))")
#: 丸めた数・合計・数え上げは、本文の数字と一致しなくてよい
_ROUGH_BEFORE = re.compile(r"(?:約|およそ|合わせて|ほぼ)[^\d]{0,3}$")
_ROUGH_AFTER = re.compile(r"^[万億兆千百\d]*[^\d]{0,3}(?:以上|超|余り|あまり|近く|台|強|弱)|^つ")


def numbers(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKC", text or "")
    found = set(_NUMBER.findall(re.sub(r"(?<=\d),(?=\d)", "", plain)))
    # 「7.4.1」を「7.4」と言うのは正しい
    return found | {n.rsplit(".", i)[0] for n in found for i in range(1, n.count("."))}


def point_numbers(text: str, source: str) -> str:
    """読み上げの「5点6」を「5.6」に戻す。元の本文に「3点2」とあるものは、そのまま。純粋関数。"""
    return re.sub(r"\d+(?:点\d+)+", lambda m: m[0] if m[0] in source else m[0].replace("点", "."), text)


def wrong_numbers(text: str, source: str) -> list[str]:
    """台本の文の数字のうち、元の題名・本文に無いもの（丸めた数は除く）。純粋関数。"""
    plain = re.sub(r"(?<=\d),(?=\d)", "", unicodedata.normalize("NFKC", text or ""))
    plain = point_numbers(plain, source)
    given = numbers(source)
    return [m.group() for m in _NUMBER.finditer(plain)
            if m.group() not in given and not _ROUGH_BEFORE.search(plain[:m.start()])
            and not _ROUGH_AFTER.search(plain[m.end():])]


_SALE = re.compile(r"セール(?!ス)|お買い得|特価|クーポン|[%％]\s*(?:オフ|OFF|還元)|円引き|半額")


#: 「30％オフ」の割合。「30％引き上げ」「オフライン」は値引きではない
_OFF = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d+)?)\s*%\s*(?:オフ(?![ァ-ヶー])|off(?![a-z])|引き(?![上下続])|割引|値下げ)", re.I)
_CHEAPER = re.compile(r"セール(?!ス)|値下げ|割引|値引|特価|お買い得|円引き|半額|%\s*引き(?![上下続])|クーポン|還元|安[いく]|改定"
                      r"|オフ(?![ァ-ヶー])|(?<![a-z])(?:sale|off|save|discount|deals?|price drop)(?![a-z])", re.I)


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def discount_lines(text: str) -> str:
    """動画の説明欄のうち、値引きを知らせる文（2つまで）。純粋関数。

    「今は30％オフ」と題名と説明欄にあるのに、値段だけを読んだ（2026-12-25 のキーボード）。
    """
    rows = [s.strip() for s in re.split(r"[\n。！!]", text or "")]
    return "。".join([s for s in rows if _OFF.search(_nfkc(s)) and "#" not in s and "http" not in s][:2])


def missed_discount(speech: str, source: str) -> str:
    """元の文にあるのに、読み上げに無い割引率（「30％」）。純粋関数。"""
    rates = list(dict.fromkeys(_OFF.findall(_nfkc(source))))
    said = _nfkc(speech)

    def told(rate: str) -> bool:
        point = re.escape(rate).replace(r"\.", "[.点]")
        return bool(re.search(rf"(?<![\d.]){point}\s*(?:%|パーセント)", said)
                    or rate.endswith("0") and f"{rate[:-1]}割" in said or rate == "50" and "半額" in said)
    return "" if not rates or any(map(told, rates)) else f"{rates[0]}％"


def false_sale(speech: str, source: str) -> bool:
    """元の文に値引きの話が無いのに、セールや値下げと言っているか。純粋関数。"""
    return bool(re.search(r"セール(?!ス)|値下げ|割引", speech or "")) and not _CHEAPER.search(_nfkc(source))


def is_sale(titles: str, code: str = "") -> bool:
    """題名が安売りの話題か。読み上げには選ばず「ほかにも」だけに出す。純粋関数。

    本文は見ない（記事の途中に広告の語が混じる）。偽クーポンの詐欺などの注意喚起は安売りではない。
    """
    if code in ("gadget", "keyboard"):      # 欲しそうな物の値下げは知らせる（本人の要望。題名の選別は src/interest.py）
        return False
    return bool(_SALE.search(titles or "")) and not re.search(r"詐欺|偽|注意", titles) \
        and not _SECURITY.search(titles)


def covered(text: str, by: str) -> float:
    """`text` の2文字の並びのうち、`by` にもあるものの割合（0〜1）。純粋関数。"""
    def pairs(text: str) -> set[str]:
        t = re.sub(r"[\s、。！？!?・「」]|なのだ|のだ", "", _plain(text))
        return {t[i:i + 2] for i in range(len(t) - 1)}
    x = pairs(text)
    return len(x & pairs(by)) / len(x) if x else 0.0


# ---- 言い方 ------------------------------------------------------------------

_DAY = r"(?<![一-龥])(?:明日|あす|昨日|きのう|本日|今日|きょう)"
_DAY_BEFORE_DATE = re.compile(_DAY + r"[、の]?(?=\s?\d{1,2}月\s?\d{1,2}日)")
_RELATIVE_DAY = re.compile(r"(?<![一-龥])(?:明日(?!香)|あす(?=[はにのも、午一-龥\d]|から|まで)|一?昨日|きのう|明後日|あさって|本日|今日"
                           r"|きょう(?=[はにのも、午一-龥\d]|から|まで)|昨夜|今夜)")
_DAY_SHIFT = {"明日": 1, "あす": 1, "明後日": 2, "あさって": 2, "昨日": -1, "きのう": -1, "一昨日": -2,
              "本日": 0, "今日": 0, "きょう": 0}


def drop_day_word(text: str) -> str:
    """「明日12月23日」を「12月23日」にする。純粋関数。

    記事の出た日から見た「明日」は、次の朝の動画では今日になる（2026-12-23 のウマ娘の話題）。
    """
    return _DAY_BEFORE_DATE.sub("", text or "")


def relative_days(text: str) -> list[str]:
    """文中の「明日」「昨日」など、見る日によって意味の変わる語。純粋関数。"""
    return list(dict.fromkeys(_RELATIVE_DAY.findall(text or "")))


def date_day_words(text: str, published: str) -> str:
    """元記事の「明日」を、記事の出た日から数えて「明日（12月24日）」にする。純粋関数。

    AI には記事の日付が分からず、日付で言えと頼んでも当てずっぽうになる。
    """
    try:
        when = datetime.fromisoformat((published or "").replace("Z", "+00:00"))
    except ValueError:
        return text
    if when.tzinfo:
        when = when.astimezone(timezone(timedelta(hours=9)))

    def put(m: re.Match) -> str:
        shift = _DAY_SHIFT.get(m[0])
        if shift is None or re.match(r"[、の]?\s?[（(]?\d{1,2}(?:月|日)", text[m.end():]):
            return m[0]                         # もう日付が付いている
        day = when + timedelta(days=shift)
        return f"{m[0]}（{day.month}月{day.day}日）"
    return _RELATIVE_DAY.sub(put, text)


def _balanced(s: str) -> bool:
    return all(s.count(a) == s.count(b) for a, b in ("「」", "『』", "（）", "()"))


_ENDED = re.compile(r"(?:[だたるすいうくんかねよむぶつぬぐ]。|[^。])$")
_PARTICLE = re.compile(r"[のがを、]|は(?!じ)|に(?!も)|と(?![てにく])|も(?!っと|し|う|ち)|で(?!も|す|は|き)|から")


def whole_sentences(text: str) -> list[str]:
    """文に分ける。かぎかっこの中や「Yahoo!ニュース」の「！」では切らない。純粋関数。"""
    out: list[str] = []
    for s in re.split(r"(?<=。)|(?<=のだ[！!])|(?<=[！？!?])(?![のがをはにでとも、。！？!?])(?<![!?](?=[A-Za-zァ-ヴー一-龥]))", text or ""):
        # 「。」で終わる名前（「雨のまちへ。の新曲」）では切らない。文の終わりの形のあとは、助詞に見えても切る
        if out and (not _balanced(out[-1]) or not _ENDED.search(out[-1]) and _PARTICLE.match(s)):
            out[-1] += s
        elif s:
            out.append(s)
    return out


def _zunda_sentence(s: str) -> str:
    m = re.fullmatch(r"(.*?)([。！!]?)", s, re.S)
    body, end = m.group(1), m.group(2)
    if not body or re.search(r"のだ.{0,2}$", body) or body[-1] in "？?」』）)":
        return s
    if re.search(r"(?:ます|ました|ません|でした|でしょう|ください)$", body):
        return s                                # 機械では直せない。書き直させる
    if re.search(r"(?:[たるいな]ん|の)(?:です|だ)$", body):
        return re.sub(r"[んの](?:です|だ)$", "のだ", body) + end
    if re.search(r"[いただ]です$", body):       # 「少ないです」と「違いです」は見分けられない
        return s
    if re.search(r"(?:である|です)$", body):
        return re.sub(r"(?:である|です)$", "なのだ", body) + end
    if body.endswith("いだ"):                   # 「防いだ」と「違いだ」も同じ
        return s
    if body.endswith("だ"):                     # 「読んだ」は動詞、「ツールだ」は名詞
        return (body + "のだ" if body.endswith("んだ") else body[:-1] + "なのだ") + end
    if re.search(r"[たるいうくすむぶつぬぐ]$", body):
        return body + "のだ" + end
    if re.search(r"[一-龥々ァ-ヴーA-Za-z0-9％%]$", body):
        return body + "なのだ" + end
    return s


def zunda(text: str) -> str:
    """文の終わりを「〜のだ」「〜なのだ」にそろえる。直せない文はそのまま。純粋関数。

    予備のモデルが書いた章が、まるごと「〜した。」で終わっていた（2026-12-23 のゲームの章）。
    """
    return "".join(_zunda_sentence(s) for s in whole_sentences(text))


def not_zunda(sentences: list[str]) -> bool:
    """「のだ」で終わらない文があるか。問いかけは除く。純粋関数。"""
    return any(not re.search(r"のだ.{0,2}$", s.rstrip("。！!")) and s[-1:] not in "？?」』）)"
               for s in sentences if s)


def kana_names(caption: str, speech: str, titles: str) -> list[str]:
    """字幕が読み上げの写しで、カタカナ読みのままになっている英字の名前。純粋関数。"""
    if caption not in (speech, re.sub(r"(?<=\d)点(?=\d)", ".", speech)) or not re.search(r"[ァ-ヴー]{4,}", caption):
        return []
    names = dict.fromkeys(re.findall(r"[A-Za-z][A-Za-z0-9.]{2,}", titles))
    return [n for n in names if n.lower() not in caption.lower()][:3]


# ---- 分野の仕分け ------------------------------------------------------------

_AI = re.compile(r"(?<![A-Za-z])(?:AI|LLM|GPT)(?![A-Za-z])|ChatGPT|Claude|Gemini|OpenAI|Anthropic|生成AI|機械学習|エージェント")
_SECURITY = re.compile(r"脆弱性|不正アクセス|漏えい|漏洩|流出|侵害|ハッカー|マルウェア|ランサム|サイバー|セキュリティ(?!ー?カメラ)"
                       r"|インシデント|フィッシング|バックドア|2FA|CVE")
_DEV = re.compile(r"開発|プログラ|クラウド|インフラ|GitHub|AWS|Kubernetes|PostgreSQL|データベース|Linux|Python|Rust")
_LIFE = re.compile(r"ガジェット|ゲーム|スマホ|スマートフォン|モニター|マウス|キーボード|イヤホン|旅行|ギフト|充電|家電"
                   r"|暮らし|くらし|生活|趣味|買い物|セール(?!ス)")
#: 使う物の題名。ゲームの記事の元に載った周辺機器を、ガジェットの章で話す
_THING = re.compile(r"ディスプレイ|モニター|キーボード|(?<!ミッキー)(?<!ミニー)マウス(?!ピース|[：:])|ヘッドセット|ヘッドホン|イヤホン|ルーター|SSD|グラボ"
                    r"|グラフィックボード|ゲーミング(?:PC|チェア|ノート)|充電器|Stream Deck|周辺機器")
#: 物の名前があっても、ゲームや作品の話
_WORK = re.compile(r"新作|RPG|タイピング|マウス(?:操作|対応|に対応)|フィギュア|店頭|アクション|シミュレ|Steam(?!\s?(?:Deck|Machine))|映画|アニメ")
_SURE = re.compile(r"ゲーミング(?:PC|チェア|ノート|マウス|キーボード|モニター|ディスプレイ|ルーター|ヘッドセット|イヤホン)|Stream Deck")
_HARD = re.compile(r"PC(?![A-Za-z])|パソコン|ノートブック|GPU|RTX|チップ|アクセラレータ|スマホ|スマートフォン|グラス|録音|レコーダー|翻訳機|カメラ"
                   r"|デバイス|ロボット|スピーカー|家電|ウォッチ|端末|タブレット|スマートリング|イヤフォン|掃除機|テレビ|プリンター|MacBook|iPad"
                   r"|AI搭載(?!アプリ|サービス|ソフト)")
#: 物ではないと言える語。これが無ければ、ガジェットの章に残す
_SOFT = re.compile(r"エージェント|アプリ|LLM|言語モデル|AIモデル|エンジニア|活用|ビジネス|サービス|生成AI|チャット|ChatGPT|Claude|Gemini|OpenAI|Anthropic")
_FEE = re.compile(r"(?:(?:月額|年額|月々)[^。、\d$＄]{0,6}|(?<!\d)[月年]\s?)[$＄]?\s?[0-9][0-9,.]*[万千]?[0-9,]*\s*(?:円|ドル)"
                  r"|(?:月額|年額|月々)[^。、\d$＄]{0,6}[$＄]\s?[0-9][0-9,.]*"
                  r"|[$＄]\s?[0-9][0-9,.]*\s*(?:/|per )\s*(?:mo(?:nth)?|year|yr)", re.I)


def is_thing(title: str) -> bool:
    """手に取って使う物の話題か。純粋関数。"""
    title = title or ""
    return bool(_SURE.search(title) or _THING.search(title) and not _WORK.search(title))


def is_ai_software(title: str, body: str) -> bool:
    """ガジェットの情報元に載った、物ではない AI の話題か（利用料でない値段があれば商品とみなす）。純粋関数。"""
    title = title or ""
    return bool(_AI.search(title) and _SOFT.search(title)) and not _THING.search(title) \
        and not _HARD.search(title) and not prices(_FEE.sub("", body or ""))


_BY_CODE = {"ai": "ai", "lang": "dev", "devtools": "dev", "infra": "dev", "security": "security",
            "gadget": "life", "keyboard": "life"}


def _words(text: str) -> set[str]:
    """突き合わせに使う語（英数字の語と、漢字・カタカナの2字ずつ）。"""
    text = text.lower()
    out = set(re.findall(r"[a-z][a-z0-9.+#-]{2,}|[0-9]{2,}", text))
    for run in re.findall(r"[一-龥々]{2,}|[ァ-ヴー]{2,}", text):
        out |= {run[i:i + 2] for i in range(len(run) - 1)}
    return out


def has_own_body(titles: str, body: str) -> bool:
    """本文があり、題名の話をしているか。純粋関数。

    動画付きのニュースのページでは、同じページに載る別の事件の速報を本文として拾うことがある
    （2026-12-21、トンネル火災の話題に自衛隊の事件の本文が付いた）。
    題名と重なる語が1つも無い本文は、その話題のものとみなさない。
    """
    if not (body or "").strip():
        return False
    return bool(_stems(titles) & _stems(body))


def _stems(text: str) -> set[str]:
    """`_words` の英語の語を、語尾（s・ing・ed）を落とした形にそろえる。

    英語の題名「Agent Is Testing Its Own Assumptions」と本文の「agents」「tests」が
    別の語になり、本文のある話題が見出しだけになっていた（2026-12-22）。
    """
    out: set[str] = set()
    for w in _words(text):
        out.add(w)
        if w.isascii() and len(w) > 4:
            out |= {w[:-len(end)] for end in ("s", "es", "ing", "ed", "d") if w.endswith(end)}
    return out


#: 価格の書き方（円・ドル）
_PRICE = re.compile(r"(?:[$＄]\s?[0-9][0-9,.]*|[0-9][0-9,.]*(?:\s?[億万千]\s?[0-9,]*)*\s?(?:円|ドル))")

#: 「何かが出た」とだけ言う文の終わり方
_ONLY_NEWS = re.compile(r"(?:発表|公開|紹介|開始|発売|登場|決定|配信|リリース|掲載|開催|追加|解説)"
                        r"(?:し|され)?た(?:(?:の|ん)?だ)?$|(?:記事|レポート|特集|連載|資料)(?:な(?:の|ん)?)?だ$")


def prices(text: str) -> list[str]:
    """文中の価格。純粋関数。"""
    return [m.group(0).replace(" ", "") for m in _PRICE.finditer(text or "")]


def price_spans(text: str) -> list[tuple[int, int]]:
    """価格の書かれた位置。純粋関数。"""
    return [m.span() for m in _PRICE.finditer(text or "")]


def same_price(text: str, source: str) -> bool:
    """`text` に、`source` にあるのと同じ金額があるか（「4,580円」と「4580円」は同じ）。純粋関数。"""
    return bool({price_value(p) for p in prices(text)} & {price_value(p) for p in prices(source)})


def price_value(price: str) -> tuple[bool, float]:
    """(円かどうか, 金額)。「12万8000円」と「128,000円」は同じになる。純粋関数。"""
    price, total = price.replace(",", ""), 0.0
    for number, unit in re.findall(r"(\d+(?:\.\d+)?)\s?([億万千]?)", price):
        total += float(number) * {"億": 1e8, "万": 1e4, "千": 1e3}.get(unit, 1)
    return "円" in price, round(total, 4)


#: 値段の前にあれば、それは元の値段（「通常価格は税込9,990円」「down from $50」）
_WAS_BEFORE = re.compile(r"(?:通常(?:価格|販売価格)?|定価|元の(?:値段|価格)|希望小売価格|参考価格|過去価格|従来価格|値引き前)"
                         r"[^。、\d円]{0,10}$|(?:down from|usually|regularly|normally|originally|list price(?: of)?)\s*$", re.I)
#: 値段の後ろにあり、そのすぐ先に今の値段が来れば、元の値段（「9,990円のところ、25％オフの7,490円」）
_WAS_AFTER = re.compile(r"^\s*(?:[（(][^）)]{0,12}[）)])?\s*(?:のところ|から|が|→|⇒|➡|より)")
#: 値段の後ろにあれば、値段ではなく値引きの額（「2,000円オフ」）
_CUT_AMOUNT = re.compile(r"^\s*(?:分)?\s*(?:オフ|off\b|引き|割引|安く|お得|還元|クーポン|ポイント)", re.I)
_GOODS = re.compile(r"商品[:：]")


def _spots(price: str, text: str) -> list[tuple[int, int]]:
    """その金額が、値引きの額ではなく値段として書かれている位置。"""
    value = price_value(price)
    return [(m.start(), m.end()) for m in _PRICE.finditer(text)
            if price_value(m.group()) == value and not _CUT_AMOUNT.match(text[m.end():])]


def goods_rows(source: str) -> list[list[str]]:
    """動画の要約の「商品: 名前 ／ 今の値段 ／ 元の値段 ／ 理由」の行。純粋関数。"""
    return [[c.strip() for c in part.split("／")] for part in _GOODS.split(source)[1:] if part.count("／") >= 2]


def price_pair(now: str, was: str, source: str) -> tuple[str, str]:
    """(今の値段, 元の値段)。確かめられない値段は空にする。純粋関数。

    金額が元の文にあるだけでは足りない（別の商品の値段を「元の値段」と言ってしまう）。元の値段は、
    「通常」などの語が付くか、すぐ後ろに今の値段が続くか、同じ商品の行にあるときだけ使う。
    """
    now, was = str(now or ""), str(was or "")
    if "無料" in now:
        now = "無料" if "無料" in source else ""
    else:
        now = next((p for p in prices(now)[:1] if _spots(p, source)), "")
    was = next(iter(prices(was)), "")
    if not (now and was):
        return now, ""
    a, b = price_value(now), price_value(was)
    if now != "無料" and (a[0] != b[0] or b[1] <= a[1]):
        return now, ""
    if any(same_price(row[1], now) and same_price(row[2], was) for row in goods_rows(source)):
        return now, was
    for start, end in _spots(was, source):
        near = source[end:end + 60]
        if _WAS_BEFORE.search(source[max(0, start - 24):start]) \
                or _WAS_AFTER.match(near) and ("無料" in near if now == "無料" else bool(_spots(now, near))):
            return now, was
    return now, ""


def price_near(name: str, now: str, was: str, source: str) -> tuple[str, str]:
    """1つの商品の (今の値段, 元の値段)。その商品のところに書いてある値段だけ。純粋関数。"""
    rows = goods_rows(source)
    if rows:
        row = max(rows, key=lambda r: covered(name, r[0]))
        if covered(name, row[0]) < 0.7:
            return "", ""
        return price_pair(now, was, "商品: " + " ／ ".join(row[:3])) if same_price(row[1], str(now or "")) else ("", "")
    for found in re.finditer(re.escape(name), source, re.I):
        pair = price_pair(now, was, re.split(r"[。\n]", source[found.end():], maxsplit=1)[0][:120])
        if pair[0]:
            return pair
    pair = price_pair(now, was, source)     # 離れた所に書いてあっても、値引き前と後の組で確かめられれば使う
    return pair if pair[1] else ("", "")


def looks_discounted(source: str) -> bool:
    """元の値段が書いてあるか（書き方から分かるときだけ）。純粋関数。"""
    return len({price_value(p) for p in prices(source)}) >= 2 and any(
        _WAS_BEFORE.search(source[max(0, m.start() - 24):m.start()]) for m in _PRICE.finditer(source))


def only_news(sentences: list[str]) -> bool:
    """どの文も「〜を発表したのだ」のように、出来事の名前だけで中身が無いか。純粋関数。

    数字（価格・日付・性能）を言っている文は中身がある。
    """
    return bool(sentences) and all(_ONLY_NEWS.search(s.rstrip("。！!")) and not re.search(r"[0-9０-９]", s)
                                   for s in sentences)


#: AI の製品・会社の名前。一般ニュースの題名にあれば AI の話題とする（2026-12-22、
#: Yahoo! の「Claude新モデルに利用制限」が世の中の章の先頭に来た）
_AI_NAMES = re.compile(r"Claude|ChatGPT|OpenAI|Anthropic|Gemini|Copilot|生成AI|クロード|チャットGPT",
                       re.I)


def topic_kind(title: str, code: str = "", category: str = "") -> str:
    """話題の分野（world / hobby / security / ai / dev / life。分からなければ空）。題名の語を先に見る。純粋関数。"""
    if code == "world" and _AI_NAMES.search(title):
        return "ai"                         # 一般ニュースに載った Claude などの話は AI の章で話す
    if code in ("world", "hobby", "music"):          # 「人権侵害」などを IT の話題に混ぜない
        return code
    if _SECURITY.search(title):
        return "security"
    if code in _BY_CODE and _BY_CODE[code] != "security":
        return _BY_CODE[code]
    for kind, rule in (("ai", _AI), ("life", _LIFE), ("dev", _DEV)):
        if rule.search(title):
            return kind
    if code:
        return _BY_CODE.get(code, "")
    return next(iter(genre_kinds(category)), "")


def genre_kinds(genre: str) -> list[str]:
    """動画の分野名が受け持つ分野。純粋関数。"""
    return [kind for kind, rule in (("security", _SECURITY), ("ai", _AI), ("dev", _DEV), ("life", _LIFE))
            if rule.search(genre or "")]

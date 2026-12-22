"""動画の台本の検査。AI が指示を守らなかった所を見つける（純粋関数だけ）。

2026-12-20 の初回で、指示文に書いてあっても守られないことが分かった:
OpenAI の新モデルを見出しで「グーグル新モデル」と書く、セールを冒頭に出す、3場面の説明を
1場面で済ませる、セキュリティの欄に旅行用品が並ぶ。見つけた点は `digest.write_batch` が
AI へ返して書き直させ、直らなければ `digest.parse_items` がその話題を使わない。
"""

from __future__ import annotations

import re
import unicodedata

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
_NUMBER = re.compile(r"\d+(?:\.\d+)?[万億兆]?")
#: 丸めた数・合計・数え上げは、本文の数字と一致しなくてよい
_ROUGH_BEFORE = re.compile(r"(?:約|およそ|合わせて|ほぼ)[^\d]{0,3}$")
_ROUGH_AFTER = re.compile(r"^[万億兆千百\d]*[^\d]{0,3}(?:以上|超|余り|あまり|近く|台|強|弱)|^つ")


def numbers(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKC", text or "")
    return set(_NUMBER.findall(re.sub(r"(?<=\d),(?=\d)", "", plain)))


def wrong_numbers(text: str, source: str) -> list[str]:
    """台本の文の数字のうち、元の題名・本文に無いもの（丸めた数は除く）。純粋関数。"""
    plain = re.sub(r"(?<=\d),(?=\d)", "", unicodedata.normalize("NFKC", text or ""))
    given = numbers(source)
    return [m.group() for m in _NUMBER.finditer(plain)
            if m.group() not in given and not _ROUGH_BEFORE.search(plain[:m.start()])
            and not _ROUGH_AFTER.search(plain[m.end():])]


_SALE = re.compile(r"セール(?!ス)|お買い得|特価|クーポン|[%％]\s*(?:オフ|OFF|還元)|円引き|半額")


def is_sale(titles: str) -> bool:
    """題名が安売りの話題か。読み上げには選ばず「ほかにも」だけに出す。純粋関数。

    本文は見ない（記事の途中に広告の語が混じる）。偽クーポンの詐欺などの注意喚起は安売りではない。
    """
    return bool(_SALE.search(titles or "")) and not re.search(r"詐欺|偽|注意", titles) \
        and not _SECURITY.search(titles)


def covered(text: str, by: str) -> float:
    """`text` の2文字の並びのうち、`by` にもあるものの割合（0〜1）。純粋関数。"""
    def pairs(text: str) -> set[str]:
        t = re.sub(r"[\s、。！？!?・「」]|なのだ|のだ", "", _plain(text))
        return {t[i:i + 2] for i in range(len(t) - 1)}
    x = pairs(text)
    return len(x & pairs(by)) / len(x) if x else 0.0


# ---- 分野の仕分け ------------------------------------------------------------

_AI = re.compile(r"(?<![A-Za-z])(?:AI|LLM|GPT)(?![A-Za-z])|ChatGPT|Claude|Gemini|OpenAI|Anthropic|生成AI|機械学習|エージェント")
_SECURITY = re.compile(r"脆弱性|不正アクセス|漏えい|漏洩|流出|侵害|ハッカー|マルウェア|ランサム|サイバー|セキュリティ"
                       r"|インシデント|フィッシング|バックドア|2FA|CVE")
_DEV = re.compile(r"開発|プログラ|クラウド|インフラ|GitHub|AWS|Kubernetes|PostgreSQL|データベース|Linux|Python|Rust")
_LIFE = re.compile(r"ガジェット|ゲーム|スマホ|スマートフォン|モニター|マウス|キーボード|イヤホン|旅行|ギフト|充電|家電"
                   r"|暮らし|くらし|生活|趣味|買い物|セール(?!ス)")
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
_PRICE = re.compile(r"(?:[$＄]\s?[0-9][0-9,.]*|[0-9][0-9,.]*\s?(?:万|千)?\s?(?:円|ドル))")

#: 「何かが出た」とだけ言う文の終わり方
_ONLY_NEWS = re.compile(r"(?:発表|公開|紹介|開始|発売|登場|決定|配信|リリース|掲載|開催|追加|解説)"
                        r"(?:し|され)?た(?:(?:の|ん)?だ)?$|(?:記事|レポート|特集|連載|資料)(?:な(?:の|ん)?)?だ$")


def prices(text: str) -> list[str]:
    """文中の価格。純粋関数。"""
    return [m.group(0).replace(" ", "") for m in _PRICE.finditer(text or "")]


def same_price(text: str, source: str) -> bool:
    """`text` に、`source` にあるのと同じ金額があるか（「4,580円」と「4580円」は同じ）。純粋関数。"""
    def norm(p: str) -> str:
        return p.replace(",", "").replace("，", "").replace("＄", "$")
    return bool({norm(p) for p in prices(text)} & {norm(p) for p in prices(source)})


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
    if code in ("world", "hobby"):          # 「人権侵害」などを IT の話題に混ぜない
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

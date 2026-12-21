"""ショート動画の下段に出す「出来事を演じる絵」。

本人の指示（2026-12-19）: 画面の下を空けず、内容が見て分かる物を置いて動かす
（例: AI のアイコンが AWS のアイコンに攻撃を仕掛けて侵入する）。参考にした
「かぷぷ | Midnight Cupcakes」の動画も、言葉ごとに物の絵を出し、つなぐ・飛び出す・
比べるなどの動きで話を見せている。

- 絵は全部ここで描いた SVG（外の素材や会社のロゴは使わない。名前は札で添える）
- 台本は「動きの型（act）」と「物（icon）」を選ぶだけ。動きは `templates/short.css` にある
- 選ばれなかった・知らない名前だったときは、文の言葉から選ぶ（絵の無い場面を作らない）
"""

from __future__ import annotations

import html as html_lib
from typing import Any

_INK = "#1B1838"


def _svg(body: str) -> str:
    return (f'<svg viewBox="0 0 200 200" fill="none" stroke="{_INK}" stroke-width="9" '
            f'stroke-linejoin="round" stroke-linecap="round">{body}</svg>')


def _eyes(x1: int, x2: int, y: int, r: int = 8) -> str:
    return (f'<g fill="{_INK}" stroke="none"><circle cx="{x1}" cy="{y}" r="{r}"/>'
            f'<circle cx="{x2}" cy="{y}" r="{r}"/></g>')


#: 物の絵。名前 → SVG の中身（200×200）
_BODIES = {
    "ai": ('<path d="M100 45V22"/><circle cx="100" cy="18" r="9" fill="#FFE135"/>'
           '<rect x="35" y="45" width="130" height="98" rx="26" fill="#8C7BFF"/>'
           '<rect x="52" y="64" width="96" height="50" rx="20" fill="#FFFFFF"/>' + _eyes(80, 120, 89, 10)
           + '<path d="M84 128h32M22 84v24M178 84v24"/><path d="M62 143v30h76v-30" fill="#B9AEFF"/>'),
    "hacker": ('<path d="M34 180c0-44 18-60 30-66C50 60 76 20 100 20s50 40 36 94c12 6 30 22 30 66z" fill="#4A4670"/>'
               '<path d="M66 92c0-30 14-46 34-46s34 16 34 46c0 18-16 30-34 30S66 110 66 92z" fill="#1B1838"/>'
               '<g fill="#FF4D5E" stroke="none"><path d="M78 80l18 8-16 8zM122 80l-18 8 16 8z"/></g>'
               '<rect x="58" y="136" width="84" height="44" rx="8" fill="#C9D2E8"/>'),
    "person": ('<circle cx="100" cy="66" r="40" fill="#FFD9B8"/><path d="M60 62c0-60 80-60 80 0-20 0-36-8-46-20-6 12-18 20-34 20z" fill="#6B4A3A"/>'
               + _eyes(86, 114, 74, 6) + '<path d="M28 180c0-46 32-62 72-62s72 16 72 62z" fill="#2BA8F0"/>'),
    "cloud": ('<path d="M52 152c-52-4-44-70 2-66 4-56 84-60 94-12 54-2 54 76 4 78z" fill="#FFFFFF"/>'
              '<path d="M74 118h52M74 134h34" stroke="#FF9A2B"/>'),
    "server": ('<rect x="38" y="24" width="124" height="46" rx="10" fill="#C9D2E8"/><rect x="38" y="78" width="124" height="46" rx="10" fill="#C9D2E8"/>'
               '<rect x="38" y="132" width="124" height="46" rx="10" fill="#C9D2E8"/><path d="M60 47h44M60 101h44M60 155h44"/>'
               '<g fill="#34D07A" stroke-width="5"><circle cx="138" cy="47" r="8"/><circle cx="138" cy="101" r="8"/><circle cx="138" cy="155" r="8"/></g>'),
    "shield": '<path d="M100 18l68 24v50c0 46-30 74-68 90-38-16-68-44-68-90V42z" fill="#34B8F0"/><path d="M68 98l24 26 42-50" stroke="#FFFFFF" stroke-width="16"/>',
    "lock": '<path d="M62 92V62c0-52 76-52 76 0v30"/><rect x="40" y="90" width="120" height="90" rx="18" fill="#FFC21A"/><circle cx="100" cy="126" r="12" fill="#1B1838"/><path d="M100 130v24"/>',
    "key": '<circle cx="62" cy="100" r="40" fill="#FFC21A"/><circle cx="62" cy="100" r="14" fill="#FFFFFF"/><path d="M102 100h78v28M152 100v22" stroke-width="16"/>',
    "phone": '<rect x="52" y="14" width="96" height="172" rx="20" fill="#2B2850"/><rect x="64" y="36" width="72" height="118" rx="6" fill="#8CE0FF"/><path d="M78 62h44M78 84h30"/><circle cx="100" cy="170" r="5" fill="#FFFFFF"/>',
    "pc": '<rect x="34" y="36" width="132" height="92" rx="12" fill="#2B2850"/><rect x="48" y="50" width="104" height="64" rx="4" fill="#8CE0FF"/><path d="M16 150h168l-12 20H28z" fill="#C9D2E8"/>',
    "code": '<rect x="20" y="32" width="160" height="136" rx="16" fill="#2B2850"/><path d="M20 62h160"/><g stroke-width="8"><path d="M44 88h50" stroke="#FF7DB1"/><path d="M60 110h70" stroke="#5BE0C0"/><path d="M60 132h40" stroke="#FFE135"/></g><g stroke="none"><circle cx="42" cy="47" r="6" fill="#FF5C6C"/><circle cx="62" cy="47" r="6" fill="#FFC21A"/><circle cx="82" cy="47" r="6" fill="#34D07A"/></g>',
    "chip": '<path d="M70 20v30M100 20v30M130 20v30M70 150v30M100 150v30M130 150v30M20 70h30M20 100h30M20 130h30M150 70h30M150 100h30M150 130h30"/><rect x="46" y="46" width="108" height="108" rx="14" fill="#21B8A0"/><rect x="74" y="74" width="52" height="52" rx="8" fill="#FFFFFF"/>',
    "keyboard": '<rect x="12" y="58" width="176" height="92" rx="16" fill="#FFFFFF"/><g fill="#8C7BFF" stroke-width="5"><rect x="28" y="74" width="24" height="22" rx="5"/><rect x="60" y="74" width="24" height="22" rx="5"/><rect x="92" y="74" width="24" height="22" rx="5"/><rect x="124" y="74" width="46" height="22" rx="5" fill="#FF7DB1"/><rect x="28" y="110" width="30" height="22" rx="5" fill="#FFE135"/><rect x="66" y="110" width="68" height="22" rx="5"/><rect x="142" y="110" width="28" height="22" rx="5"/></g>',
    "game": '<path d="M58 56h84c44 0 52 100 22 102-18 0-24-26-34-26H70c-10 0-16 26-34 26C6 156 14 56 58 56z" fill="#FF5C9A"/><path d="M66 78v36M48 96h36"/><g fill="#FFE135" stroke-width="6"><circle cx="134" cy="84" r="9"/><circle cx="150" cy="108" r="9"/></g>',
    "blocks": '<rect x="28" y="20" width="144" height="162" rx="10" fill="#2B2850"/><g stroke-width="6"><path d="M72 36h28v28h28v28H72z" fill="#B07CFF"/><path d="M42 148h28v-28h28v56H42z" fill="#FFC21A"/><path d="M98 148h58v28H98z" fill="#34D07A"/><path d="M128 120h28v28h-28z" fill="#FF5C6C"/></g>',
    "train": '<path d="M44 28h112c16 0 24 14 24 30v68c0 18-12 28-28 28H48c-16 0-28-10-28-28V58c0-16 8-30 24-30z" fill="#34C46A"/><path d="M40 52h120v42H40z" fill="#DDF6FF"/><path d="M100 52v42M56 154l-20 28M144 154l20 28"/><g fill="#FFE135"><circle cx="54" cy="124" r="10"/><circle cx="146" cy="124" r="10"/></g>',
    "shop": '<path d="M34 92h132v88H34z" fill="#FFFFFF"/><path d="M22 36h156l12 46c0 24-34 24-34 4 0 22-36 22-36 0 0 22-40 22-40 0 0 22-36 22-36 0 0 20-34 20-34-4z" fill="#34B8F0"/><path d="M52 118h40v62H52z" fill="#FFC21A"/><path d="M112 118h36v32h-36z" fill="#DDF6FF"/>',
    "bank": '<path d="M100 18l82 46H18z" fill="#FFC21A"/><path d="M42 80v66M80 80v66M120 80v66M158 80v66" stroke-width="18"/><path d="M42 80v66M80 80v66M120 80v66M158 80v66" stroke="#FFFFFF" stroke-width="6"/><path d="M22 152h156v26H22z" fill="#C9D2E8"/>',
    "building": '<path d="M36 182V34h84v148z" fill="#8CB8FF"/><path d="M120 182V82h46v100z" fill="#C9D2E8"/><path d="M58 60h12M86 60h12M58 90h12M86 90h12M58 120h12M86 120h12M140 108h8M140 134h8M16 182h168"/>',
    "car": '<path d="M16 132V98l28-8 24-38h66l28 38 22 10v32z" fill="#FF5C6C"/><path d="M78 64h22v28H60zM112 64h16l18 28h-34z" fill="#DDF6FF" stroke-width="6"/><g fill="#4A4670"><circle cx="56" cy="136" r="22"/><circle cx="146" cy="136" r="22"/></g>',
    "doc": '<path d="M46 16h74l36 36v132H46z" fill="#FFFFFF"/><path d="M120 16v36h36M68 84h66M68 110h66M68 136h40"/>',
    "box": '<path d="M100 22l76 36v80l-76 40-76-40V58z" fill="#FFB65C"/><path d="M24 58l76 38 76-38M100 96v82M62 40l76 38"/>',
    "robot_arm": '<path d="M30 180h74v-24H30z" fill="#C9D2E8"/><path d="M66 156V96l66-44" stroke-width="22"/><path d="M66 156V96l66-44" stroke="#FF9A2B" stroke-width="9"/><circle cx="66" cy="96" r="14" fill="#FFE135"/><path d="M132 52l30-14M132 52l32 18"/>',
    "chart": '<path d="M24 20v156h156"/><g fill="#34B8F0"><path d="M46 120h28v56H46z"/><path d="M90 84h28v92H90z" fill="#FFC21A"/><path d="M134 44h28v132h-28z" fill="#FF5C9A"/></g>',
    "money": '<circle cx="100" cy="100" r="78" fill="#FFC21A"/><circle cx="100" cy="100" r="56" fill="#FFE135" stroke-width="6"/><path d="M74 62l26 38 26-38M100 100v42M76 106h48M76 124h48"/>',
    "globe": '<circle cx="100" cy="100" r="78" fill="#5BC0F8"/><path d="M22 100h156M100 22c-52 46-52 110 0 156 52-46 52-110 0-156M36 58h128M36 142h128" stroke-width="7"/>',
    "bug": '<path d="M60 70L30 50M140 70l30-20M52 108H18M148 108h34M60 142l-28 26M140 142l28 26M80 46L66 22M120 46l14-24"/><ellipse cx="100" cy="112" rx="50" ry="62" fill="#FF5C6C"/><path d="M100 64v110M58 82h84"/>',
    "brain": '<path d="M96 36c-30-22-58 4-50 28-30 10-30 48-4 60-2 34 34 48 54 28zM104 36c30-22 58 4 50 28 30 10 30 48 4 60 2 34-34 48-54 28z" fill="#FF9CC4"/><path d="M96 74c-14 0-20-8-20-16M104 110c14 0 22-6 24-18"/>',
    "camera": '<path d="M20 56h40l14-24h52l14 24h40v112H20z" fill="#C9D2E8"/><circle cx="100" cy="108" r="36" fill="#2B2850"/><circle cx="100" cy="108" r="16" fill="#8CE0FF"/>',
    "mic": '<rect x="70" y="16" width="60" height="100" rx="30" fill="#FF5C9A"/><path d="M44 88c0 74 112 74 112 0M100 144v34M66 180h68M70 50h22M70 74h22"/>',
    "glasses": '<circle cx="54" cy="104" r="38" fill="#8CE0FF"/><circle cx="146" cy="104" r="38" fill="#8CE0FF"/><path d="M92 100c4-10 12-10 16 0M16 100L8 70M184 100l8-30"/>',
    "school": '<path d="M100 34l88 40-88 40L12 74z" fill="#2B2850"/><path d="M48 94v44c30 26 74 26 104 0V94l-52 24z" fill="#8C7BFF"/><path d="M180 78v58"/><circle cx="180" cy="146" r="9" fill="#FFE135"/>',
    "news": '<path d="M24 34h126v140H40c-10 0-16-8-16-18z" fill="#FFFFFF"/><path d="M150 72h28v84c0 24-28 24-28 0z" fill="#C9D2E8"/><path d="M44 58h84M44 84h36v38H44zM96 88h32M96 112h32M44 146h84" stroke-width="7"/>',
    "database": '<path d="M36 46v108c0 34 128 34 128 0V46z" fill="#8C7BFF"/><ellipse cx="100" cy="46" rx="64" ry="26" fill="#B9AEFF"/><path d="M36 84c0 34 128 34 128 0M36 120c0 34 128 34 128 0"/>',
    "clock": '<circle cx="100" cy="100" r="78" fill="#FFFFFF"/><path d="M100 54v48l34 22"/><circle cx="100" cy="100" r="6" fill="#1B1838"/>',
    "gear": '<path d="M86 18h28l6 24 20 8 22-12 18 20-12 22 8 20 8 14-8 14-8 2-8 20 12 22-18 18-22-12-20 8-6 16H86l-6-16-20-8-22 12-18-18 12-22-8-20-8-8V92l8-12 8-20-12-22 18-20 22 12 20-8z" fill="#C9D2E8" transform="translate(100 100) scale(.92) translate(-100 -100)"/><circle cx="100" cy="100" r="28" fill="#FFFFFF"/>',
    # 飛んでいく物・札に使う小さいもの
    "bolt": '<path d="M116 12L44 112h46l-14 76 80-104h-48z" fill="#FFE135"/>',
    "heart": '<path d="M100 176C-30 92 44-6 100 52c56-58 130 40 0 124z" fill="#FF4D7E"/>',
    "check": '<circle cx="100" cy="100" r="80" fill="#34C46A"/><path d="M60 102l30 32 54-64" stroke="#FFFFFF" stroke-width="20"/>',
    "cross": '<path d="M44 44l112 112M156 44L44 156" stroke-width="56"/><path d="M44 44l112 112M156 44L44 156" stroke="#FF3344" stroke-width="34"/>',
    "warn": '<path d="M100 20l88 156H12z" fill="#FFE135"/><path d="M100 74v48" stroke-width="16"/><circle cx="100" cy="148" r="5"/>',
    "boom": '<path d="M100 8l20 44 44-24-10 48 40 16-38 24 22 46-50-8-20 40-26-38-44 22 8-48-40-18 40-22-18-46 48 12z" fill="#FF9A2B"/><path d="M100 62l12 24 26 4-18 18 4 26-24-12-24 12 4-26-18-18 26-4z" fill="#FFE135" stroke-width="6"/>',
    "wrench": '<path d="M172 46l-32 30-24-4-4-24 32-30c-46-14-74 28-58 62L20 146c-10 22 14 44 34 34l66-68c34 16 70-16 52-66z" fill="#C9D2E8"/>',
    "bubble": '<path d="M24 28h152v104H92l-38 40v-40H24z" fill="#FFFFFF"/><g fill="#1B1838" stroke="none"><circle cx="66" cy="80" r="10"/><circle cx="100" cy="80" r="10"/><circle cx="134" cy="80" r="10"/></g>',
    "up": '<path d="M100 16l72 78h-40v88H68V94H28z" fill="#FF4D5E"/>',
    "down": '<path d="M100 184l72-78h-40V18H68v88H28z" fill="#2B8CF0"/>',
}

ICONS = {name: _svg(body) for name, body in _BODIES.items()}

#: 台本が選べる物（小物は動きの型の側で使う）
OBJECTS = {
    "ai": "AI・ロボット", "hacker": "攻撃者", "person": "人・利用者", "cloud": "クラウド",
    "server": "サーバー・サイト", "shield": "守り", "lock": "鍵・パスワード", "key": "権限の鍵",
    "phone": "スマホ・アプリ", "pc": "パソコン", "code": "プログラム・開発ツール", "chip": "半導体・メモリ",
    "keyboard": "キーボード", "game": "ゲーム", "blocks": "落ち物パズル", "train": "鉄道", "shop": "店・通販",
    "bank": "銀行", "building": "会社・役所", "car": "車", "doc": "書類・データ", "box": "製品・箱・仮想環境",
    "robot_arm": "機械・工場", "chart": "市場・統計", "money": "お金", "globe": "ネット・世界",
    "bug": "不具合・ウイルス", "brain": "知能・学習", "camera": "カメラ・映像", "mic": "声・音声",
    "glasses": "眼鏡型端末", "school": "学習・教育", "news": "発表・記事", "database": "データベース",
    "clock": "時間・期限", "gear": "設定・仕組み",
}

#: 動きの型。値は (説明, 相手 b が要るか)
ACTS = {
    "attack": ("a が b を攻撃する", True),
    "block": ("a の攻撃を b が防ぐ", True),
    "leak": ("a から書類が盗まれる・漏れる（b は持っていく相手。居なければ省く）", False),
    "give": ("a が b へ物を渡す・送る・つなぐ", True),
    "love": ("a が b に夢中になる・人気", True),
    "talk": ("a と b が話す", True),
    "vs": ("a と b を比べる・争う", True),
    "up": ("a が増える・上がる", False),
    "down": ("a が減る・下がる", False),
    "fix": ("a を直す・更新する", False),
    "launch": ("a が新しく出る", False),
    "stop": ("a が止まる・終わる", False),
    "fast": ("a が速くなる", False),
    "ask": ("a に疑問・うわさ・注意", False),
}

#: 文の言葉から選ぶときの手がかり。上から順に見る
_ICON_WORDS = [
    ("blocks", "テトリス パズル"), ("train", "えきねっと JR 鉄道 電車 新幹線"), ("bank", "銀行 口座 金融"),
    ("hacker", "ハッカー 攻撃者 犯人"), ("keyboard", "キーボード HHKB"), ("chip", "メモリ 半導体 GPU SSD NAND NVIDIA チップ"),
    ("shop", "ファミリーマート ファミマ 店舗 店 通販 Amazonセール"), ("car", "自動車 テスラ 車 ロボタクシー"),
    ("game", "ゲーム"), ("mic", "音声 声 ボイス"), ("camera", "カメラ 動画 映像"), ("lock", "パスワード 1Password 暗号"),
    ("bug", "脆弱性 穴 不具合 ウイルス バグ 障害"), ("cloud", "AWS クラウド Azure"), ("database", "データベース SQL 集計"),
    ("ai", "AI ChatGPT Claude Gemini Copilot Muse エージェント"), ("code", "開発 プログラム GitHub TypeScript Rust Node.js"),
    ("box", "VirtualBox 仮想"), ("phone", "スマホ アプリ iPhone Android"), ("pc", "Windows パソコン PC"),
    ("server", "サーバ サイト"), ("money", "価格 値段 円 ドル 投資"), ("school", "学習 学び 教育"),
    ("shield", "セキュリティ 安全"), ("shop", "くらし 買い物"), ("person", "人 利用者"),
]
_ACT_WORDS = [
    ("leak", "漏 流出 盗ま 不正アクセス"), ("attack", "攻撃 侵入 ハッキング"), ("stop", "終了 停止 中止 廃止 失効"),
    ("fix", "修正 更新 直す 直し パッチ"), ("down", "下が 下落 安く 減"), ("up", "増え 上が 高騰 急増"),
    ("fast", "速く 高速 倍"), ("ask", "？ ? 注意 おそれ うわさ"),
    ("launch", "発表 公開 登場 始ま 出した 新し"),
]


def _find(table: list[tuple[str, str]], text: str, default: str) -> str:
    for name, words in table:
        if any(w in text for w in words.split()):
            return name
    return default


def guess(text: str) -> dict:
    """文の言葉から絵を選ぶ。純粋関数。"""
    act = _find(_ACT_WORDS, text, "launch")
    icon = _find(_ICON_WORDS, text, "news")
    out = {"act": act, "a": {"icon": icon, "label": ""}, "b": None}
    if act == "attack":
        out.update(a={"icon": "hacker", "label": ""}, b={"icon": icon if icon != "hacker" else "server", "label": ""})
    return out


def _object(raw: Any) -> dict | None:
    if not isinstance(raw, dict) or raw.get("icon") not in OBJECTS:
        return None
    return {"icon": raw["icon"], "label": str(raw.get("label") or "").strip()[:14]}


def clean(raw: Any, sentences: list[str], hint: str = "") -> list[dict]:
    """台本の `visuals` を、文ごとに1つの絵にそろえる。使えない所は文の言葉から選ぶ。純粋関数。"""
    rows = raw if isinstance(raw, list) else []
    out = []
    for i, sentence in enumerate(sentences):
        row = rows[i] if i < len(rows) and isinstance(rows[i], dict) else {}
        act, a, b = row.get("act"), _object(row.get("a")), _object(row.get("b"))
        if act not in ACTS or a is None or (ACTS[act][1] and b is None):
            found = guess(sentence)
            if found["a"]["icon"] == "news" and hint:
                found["a"]["icon"] = guess(hint)["a"]["icon"]
            out.append(found)
        else:
            out.append({"act": act, "a": a, "b": b})
    return out


def step_of(visual: dict, step: int, steps: int) -> dict:
    """長い文を分けたときの、`step` 番目の絵。純粋関数。

    2つの物が出る絵は、先に片方だけを見せてから2つの動きを見せる。1つの物の絵はそのまま出し直す。
    """
    if steps > 1 and step == 0 and visual.get("b"):
        act = "launch" if ACTS[visual["act"]][1] else visual["act"]
        return {"act": act, "a": visual["a"], "b": None}
    return visual


def prompt_lines() -> list[str]:
    """台本の指示文に入れる、絵の選び方。"""
    return [
        "【visuals】speech の1文につき1つ、その文の出来事を演じる絵。画面の下3分の1で動く。"
        "見ただけで話が分かるように、act（動き）と、a・b（登場する物）を選ぶ。label は物の名前の札"
        "（10字以内。会社名・製品名など）。b が要らない動きでは b を null にする。"
        "同じ場面の2文では、なるべく違う絵にする。",
        '  例: 「AIがAWSに侵入した」→ {"act": "attack", "a": {"icon": "ai", "label": "攻撃AI"}, '
        '"b": {"icon": "cloud", "label": "AWS"}}',
        "  act: " + " / ".join(f"{k}={v[0]}" for k, v in ACTS.items()),
        "  icon: " + " / ".join(f"{k}={v}" for k, v in OBJECTS.items()),
    ]


# ---- HTML --------------------------------------------------------------------

def _obj_html(cls: str, obj: dict) -> str:
    label = f'<b>{html_lib.escape(obj["label"])}</b>' if obj["label"] else ""
    return f'<div class="obj {cls}"><div class="pic">{ICONS[obj["icon"]]}</div>{label}</div>'


def _fx(name: str, cls: str, i: int = 0) -> str:
    return f'<div class="fx {cls}" style="--i:{i}">{ICONS[name]}</div>'


def stage_html(visual: dict, start: float, seconds: float) -> str:
    """1文分の絵。純粋関数。"""
    act, a, b = visual["act"], visual["a"], visual.get("b")
    fx = ""
    if act in ("attack", "block"):
        fx = "".join(_fx("bolt", "shot", i) for i in range(3)) + _fx("boom" if act == "attack" else "shield", "hit")
    elif act == "leak":
        fx = "".join(_fx("doc", "shot" if b else "burst", i) for i in range(3 if b else 5))
        fx += _fx("warn", "mark")
    elif act == "give":
        fx = '<div class="lane"></div>' + "".join(_fx("doc", "shot", i) for i in range(2))
    elif act == "love":
        fx = "".join(_fx("heart", "rise", i) for i in range(4))
    elif act == "talk":
        fx = _fx("bubble", "say", 0) + _fx("bubble", "say r", 1)
    elif act == "vs":
        fx = '<div class="fx versus">VS</div>'
    elif act in ("up", "down"):
        fx = _fx(act, "arrow", 0) + _fx(act, "arrow r", 1)
    elif act == "fix":
        fx = _fx("wrench", "tool") + _fx("check", "mark late")
    elif act == "launch":
        fx = '<div class="rays"></div>'
    elif act == "stop":
        fx = _fx("cross", "stamp")
    elif act == "fast":
        fx = "".join(f'<i class="line" style="--i:{i}"></i>' for i in range(6))
    elif act == "ask":
        fx = "".join(f'<div class="fx q" style="--i:{i}">？</div>' for i in range(2))
    pair = " pair" if b else ""
    return (f'<div class="stage {act}{pair}" style="--s:{start:.3f}s;--d:{seconds:.3f}s"><div class="spot"></div>'
            + (fx if act in ("launch", "fast") else "")
            + _obj_html("a", a) + (_obj_html("b", b) if b else "")
            + ("" if act in ("launch", "fast") else fx) + "</div>")

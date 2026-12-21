# morning-paper（朝刊パイプライン）

毎朝 IT ニュースの見出し一覧を Slack へ送り、選んだ話題だけを解説記事の紙面（PDF）にして返す自動化。

## 仕組み

| 役割 | 場所 |
|---|---|
| 収集・記事化・紙面づくり | GitHub Actions（このリポジトリ） |
| 時計（毎朝 04:40 JST）と Slack ボタンの中継 | Cloudflare Workers（`workers/`） |
| 執筆 | Claude Code（`claude -p`）。落ちたら Gemini |
| 知識ノート | Obsidian Vault のリポジトリへ deploy key で push |

## 公開してよいもの・しないもの

このリポジトリにはプログラムと情報源の設定だけを置く。次は**置かない**。

- 読み手の像（記事の「自分との関係」の材料）、既読・投稿の記録 … 非公開の別リポジトリ（Actions が `private/` に取り込む。`DATA_DEPLOY_KEY`）
- 紙面そのもの … Slack にだけ届ける。やり直し用の控えは暗号化して成果物に残す（7日）
- 鍵 … GitHub Secrets
- 実行ログの失敗理由 … 見出しだけ出す（`MORNING_PAPER_PUBLIC_LOG`、`src/pipeline.py`）

## Secrets

| 名前 | 必須 | 用途 |
|---|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | ○ | 執筆（`claude setup-token`） |
| `GEMINI_API_KEY` | ○ | 翻訳・要約・執筆の予備 |
| `SLACK_BOT_TOKEN` | ○ | 一覧と紙面の投稿 |
| `VAULT_DEPLOY_KEY` | ○ | 知識ノートの push |
| `DATA_DEPLOY_KEY` | ○ | 非公開データの読み書き・紙面の控えの暗号化 |
| `YOUTUBE_API_KEY` / `FIRECRAWL_API_KEY` / `XAI_API_KEY` / `ANTHROPIC_API_KEY` | 任意 | 無くても縮退して動く |

## 開発

Python 3.12。

```
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe -m pytest              # 外部通信なしの自動テスト
.venv\Scripts\python.exe -m src.simulate full   # モックで3日分を通す
```

Workers: `cd workers && node --test && npx wrangler@4 deploy`

## 毎日の成果物＝ニュース総まとめのショート動画（2026-12-18〜）

本人の方針で、毎朝の成果物は**ショート動画（1日最大5本）**にした（記事化・紙面はしない）。集めた中身は今までどおり Vault に保存し、動画で紹介した話題は知識ノート（`40_Knowledge/Tech`）へ積む。

- 分け方: トップ1本（一番驚く1話題。つかみ → 今日のポイント3つ → 説明）と、分野ごとに最大4本（各4件まで一言ずつ）。1本60秒以内
- 漏らさない: 一覧の話題は**全部**、読み上げか上の帯の「ほかにも」のどちらかに1回出す。Gemini が落とした話題は `parse_script` が足す。元記事のリンクは投稿のスレッドに全件並べる
- 大きな数字は、渡した題名と本文にあるものだけ出す（`grounded_number`）
- 声: VOICEVOX のずんだもん（無料）。文ごとに読む速さをそろえ、名前の途中の「・」で止まらないようにしている。クレジット「VOICEVOX:ずんだもん」を出す
- 見た目: 本人が参考に挙げた「かぷぷ | Midnight Cupcakes」の AI 動画編集のやり方に寄せた（決まりは `templates/short.css` の頭）。上に見出し（1字ずつ飛び込む）、中央に要点の語と字幕、下3分の1に**出来事を演じる絵**（`src/visuals.py`。1文ごとに替わる）
- 絵: 台本が「動きの型（攻撃・漏れ・修正など14種）」と「物（AI・クラウド・銀行など36種）」を選ぶ。絵は自作の SVG で、会社のロゴは使わず名前の札を添える。選べていない文は、文の言葉から選ぶ
- 効果音と BGM: 自作（`scripts/build_audio.py` で合成して `assets/audio/` に置く。素材サイトの音は再配布が制限され、公開リポジトリに置けない）。曲は分野ごとに5曲、どの音をどこで鳴らすかは `src/sfx.py`、混ぜ方は `short.mix_audio`（声がある間は BGM を下げる）
- 台本の検査（`src/script_check.py`）: 元記事に無い会社名・数字、セールの話題、短すぎる説明、長すぎる文、動画に出てこない話題の予告を見つけ、Gemini に最大2回書き直させる。会社名の違う場面とセールは、直らなければ使わない。「ほかにも」は話題の分野で仕分けし、合う動画が無いものはトップの動画に出す
- 作り: 朝の処理（`src/main.py` → `src/short.py` の `run_daily`）。Gemini が全部の動画の台本と知識メモを1回で書く → VOICEVOX（Actions では Docker）→ HTML を Playwright で1コマずつ撮り ffmpeg で MP4（2本ずつ同時に）→ 一覧のチャンネルへ1通で投稿
- 縮退: 一部だけ作れなかった日は作れた分を出す。1本も作れない日は従来の一覧（記事化のボタン付き）を出す。`short.enabled: false` で従来の一覧だけに戻る
- PC での試作: VOICEVOX を起動して `python -m src.short --script state/short.json --out 出力フォルダ`（`--only 2` で2本目だけ）
- 品質は少しずつ上げ、世に出せる水準を目指す（本人の方針）

### 将来 YouTube に出すときの手順（メモ。今はしない）

1. YouTube Data API を有効にした Google Cloud のプロジェクトで OAuth クライアントを作り、本人のチャンネルで認可して更新トークンを取る（本人の操作）
2. 更新トークンを GitHub Secrets に置く（本人の操作）
3. `src/short.py` の投稿に `videos.insert`（`snippet.title`・`description`・`#Shorts`、`status.privacyStatus: private` で始める）を足す
4. 説明欄に出典の URL を並べ、合成音声のクレジットが要る声なら書く
5. 非公開で数日流して見た目と内容を本人が確かめてから、公開に切り替える

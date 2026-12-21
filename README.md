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

## 毎日の成果物＝ニュースのまとめ動画（2026-12-18〜、1本化は 2026-12-21）

本人の方針で、毎朝の成果物は**まとめ動画1本（縦、10〜25分）**にした（記事化・紙面はしない）。集めた中身は今までどおり Vault に保存し、大事な話題は知識ノート（`40_Knowledge/Tech`）へ積む。

**この動画は本人が自分で見るためのもの。記事の写真を使っているので、YouTube などに公開しない。**公開用に作るときは `short.photos: false` にする。

- 章: 今日のポイント3つ → 世の中 → AI → 開発・クラウド → セキュリティ → IT業界・仕事 → ガジェット → ゲーム・アニメ・3D（`src/digest.py`）。大事な話題は3〜4文、小さな話題は1文。本人の像（非公開側の `profile.md`）に関わる話題には「きみ向け」を付け、どう関わるかまで話す
- 漏らさない: 一覧の話題は全部話す。セールと、同じ出来事の2件目だけは、上の帯の「ほかにも」に見出しを出す。投稿のスレッドに、全話題の元記事リンクと動画の中の時刻を並べる
- 写真（`src/photos.py`）: 記事の代表画像。取った画像は必ず作り直した JPEG だけを使い、出どころを添える。別々の話題に同じ画像が付いていたらサイトの印とみなして使わない。無い話題は描いた絵を出す
- 大きな数字は、渡した題名と本文にあるものだけ出す（`grounded_number`）
- 声: VOICEVOX のずんだもん（無料）。文ごとに読む速さをそろえ、名前の途中の「・」で止まらないようにしている。クレジット「VOICEVOX:ずんだもん」を出す
- 見た目: 本人が参考に挙げた「かぷぷ | Midnight Cupcakes」の AI 動画編集のやり方に寄せた（決まりは `templates/short.css` の頭）。上に見出し（1字ずつ飛び込む）、中央に要点の語と字幕、下3分の1に**出来事を演じる絵**（`src/visuals.py`。1文ごとに替わる）
- 絵: 台本が「動きの型（攻撃・漏れ・修正など14種）」と「物（AI・クラウド・銀行など36種）」を選ぶ。絵は自作の SVG で、会社のロゴは使わず名前の札を添える。選べていない文は、文の言葉から選ぶ
- 効果音と BGM: 自作（`scripts/build_audio.py` で合成して `assets/audio/` に置く。素材サイトの音は再配布が制限され、公開リポジトリに置けない）。曲は分野ごとに5曲、どの音をどこで鳴らすかは `src/sfx.py`、混ぜ方は `short.mix_audio`（声がある間は BGM を下げる）
- 台本の検査（`src/script_check.py`・`digest.parse_items`）: 元記事に無い会社名・数字、セール、短すぎる説明、長すぎる文、書き落としを見つけ、Gemini に1回書き直させる。会社名の違う話題とセールは使わない
- 作り: 朝の処理（`src/main.py` → `src/short.py` の `run_daily`）。章ごとに Gemini が台本と知識メモを書く → 写真を集める → VOICEVOX（Actions では Docker）→ HTML を Playwright で1コマずつ撮り ffmpeg で MP4（3章ずつ同時に）→ 1本につないで一覧のチャンネルへ投稿
- 縮退: 台本や動画を作れなかった章は抜いて、残りをつなぐ。1章も作れない日は従来の一覧（記事化のボタン付き）を出す。`short.enabled: false` で従来の一覧だけに戻る
- PC での試作: VOICEVOX を起動して `python -m src.short --script state/short.json --out 出力フォルダ`（`--only 2` で2章目だけ）
- 品質は少しずつ上げる（本人の方針）

### 将来 YouTube に出すときの手順（メモ。今はしない）

1. YouTube Data API を有効にした Google Cloud のプロジェクトで OAuth クライアントを作り、本人のチャンネルで認可して更新トークンを取る（本人の操作）
2. 更新トークンを GitHub Secrets に置く（本人の操作）
3. `src/short.py` の投稿に `videos.insert`（`snippet.title`・`description`・`#Shorts`、`status.privacyStatus: private` で始める）を足す
4. 説明欄に出典の URL を並べ、合成音声のクレジットが要る声なら書く
5. 非公開で数日流して見た目と内容を本人が確かめてから、公開に切り替える

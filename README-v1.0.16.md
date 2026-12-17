# v1.0.16 — 差分巡回＋動的検索で育つ情報源台帳

最新版は `src.weekly_v116` を入口とします。既存の `data/pilot/crawl.sqlite3` 内の simple_events / simple_pages、および月間費用メーターを継承します。.env、過去の収集データ、認証情報はZIPに入れていません。

## 主な変更

1. 既存32固定入口を情報源台帳へ初回登録。次回以降も同じSQLiteにURL、ETag、Last-Modified、本文とリンクのSHA-256ハッシュ、確認日時を保存します。
2. ETag があれば If-None-Match、なければ Last-Modified があれば If-Modified-Since。304なら一覧本文のダウンロード・構造化を省略。非対応サイトは毎回HTMLを取得し、広告・ナビゲーション等を除いた本文とリンクを比較。28日以上304が続けば通常取得で再確認。取得エラーは同一判定しません。
3. 初回と変更一覧、新規または掲載内容が変わった詳細URLだけを解析待ち行列へ追加。すでに解析済みの個別URLを初回移行でむやみに再取得しない。解析失敗・予算不足は待ち行列に残し、次回処理。本文は新たに永続保存しません。
4. 動的検索は毎回の対象日で検索し、予約開始・締切・週末・地域別の検索語を順番にローテーション。過去の検索ファイルがあれば初回取り込み。結果URLは台帳に残し、許可範囲のイベント詳細を収集候補に。実際のページから「イベント一覧」等のリンクを見つけ、一覧として妥当性を確認（複数の詳細リンク）したものを固定巡回に自動追加。単発詳細ページそのものは固定巡回に追加しない。未承認のドメイン・施設範囲は review_required に保存し、自動取得しない。明示的に config/multi_sources.json を設定した固定入口は従来の個人試験範囲。
5. AIは変更ページを定型JSONへ変換。Pythonが蓄積DBから週末・来週の予約開始/終了・直近締切・受付中などを抽出。候補の公式詳細ページを条件付きではない最新GETで取得し、AIで確認・修正して再分類。確認できたもののみLINEプレビューに採用。新規・変更イベントの詳細取得はDB構造化の一部として行いますが、解析済み個別ページの毎週全件再確認はしません。

## Macで一連の処理を実行（初回）

ダウンロードしたZIPを既存のプロジェクトに上書き展開するだけで、既存データは残ります。

```bash
cd ~/Desktop/kodomo-weekend-navi
unzip -o ~/Downloads/kodomo-weekend-navi-v1.0.16-full.zip
source .venv/bin/activate
python -m pytest -q &&
python -m ruff check . &&
python -m src.weekly_v116 run --personal-pilot --allow-paid --max-fixed 40 --max-queries 1 --max-pages 16 --max-extract-calls 4 --max-verify-calls 4 --run-limit-yen 60
```

費用上限は既存月間800円と今回の推定60円の両方。API予約額（検索30円、構造化/確認12円）で実行前に判定し、利用量で精算する推定管理です。実請求額の厳密な保証ではありません。旧月間予算の基準額が不明の場合は有料処理を停止します。上限に達したら未処理を繰り越します。初回は固定一覧の比較基準を作るため、32ページ以上を取得する可能性があります。2回目以降は差分効果が出ます。

## 確認したい場合のオプション

- 無料の差分巡回だけ: `python -m src.weekly_v116 scan --personal-pilot`
- ネット通信なしの台帳確認: `python -m src.weekly_v116 plan --personal-pilot`
- 動的検索なし: run に `--max-queries 0`。
- 一覧を見ずにDBから配信候補の再確認だけ: run に `--max-fixed 0 --max-queries 0 --max-extract-calls 0`。
- 最新プレビューに確認済みイベントがある場合だけLINE形式検証: `python -m src.simple_pilot validate`。LINEへの自動送信は行いません。

## 出力

- `data/pilot/weekly-report.json`: 固定巡回の件数・結果、今回見なかった一覧、動的検索、解析待ち、実行回数、推定費用、配信件数
- `data/pilot/source-registry.json`: 固定一覧、動的発見、未承認、未解析候補の台帳
- `data/pilot/simple-report.json`: 累積イベントDB、抽出・確認結果
- `data/pilot/simple-preview.json`: 今回確認済みのLINEメッセージ

固定巡回の `not_modified` は304、`same_hash` は200応答だが内容同一、`changed` は初回または変更、`failed` は取得失敗。別の `pending_count` が残っていれば、取得済み一覧でもその詳細のAI解析がまだ完了していません。`page_fetches` は固定一覧巡回とは別の構造化用取得・最終確認用取得の回数。

## 運用と制限

- 現在は開発中なので実行のたびに処理します。将来の水曜集約に備え `scripts/weekly.sh collect` を新入口へ切替済み。既存スケジュールのインストール操作は行っていません。木曜自動送信はライブ試験完了まで無効。
- 固定一覧が増えたら `--max-fixed` で上限を調整（最大100）。未巡回は確認日時の古い順に回し、報告書に件数を明記。
- 一覧が変わらず、かつ配信候補にもならなかった詳細ページに突然新しい申込期限が掲載された場合は、動的検索などで再発見されない限り取りこぼしうる。毎週全詳細を取得しない設計上の制約です。
- JavaScriptのみで表示されるイベントや画像のみのチラシ、巨大PDF・多数行の広報誌（AI出力上限に達する場合）は追加対応が必要です。取得・解析できなかったものは報告します。未知ドメインを公開配信に使用するには別途利用条件等の確認が必要です。
- 実ネットワークでのETag対応率・AIによる抽出精度・本番費用・LINE実送信は、Macでの試験が必要です。


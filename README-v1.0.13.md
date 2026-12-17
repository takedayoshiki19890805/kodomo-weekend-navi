# v1.0.13-simple — 構造化と配信前確認の独立試験

目的：Web上のイベント情報を定型フォーマットに変換して蓄積する。登録時は形式と明白な矛盾のみ確認し、LINE配信候補について最新の公式ページを取得しAIで確認する。

## 試験手順（Mac）

既存プロジェクトへZIPを上書き展開する。`.env`、既存DB、既存キャッシュは同梱しない。既存の `src.unified` と週次スケジュールは変更しない。

```bash
cd ~/Desktop/kodomo-weekend-navi
unzip -o ~/Downloads/kodomo-weekend-navi-v1.0.13-full.zip
source .venv/bin/activate
python -m pytest -q &&
python -m src.simple_pilot run --personal-pilot --allow-paid --fresh-extract --max-pages 8 --max-extract-calls 3 --max-verify-calls 4 --run-limit-yen 60
```

`--fresh-extract` は選択したページを再取得する。省略時は既存の取得済み文章を利用し、配信前確認時はどちらの場合も最新ページを取得する。無料の計画表示は `python -m src.simple_pilot plan --personal-pilot`。個別ページを指定するには `--url https://...` を繰り返す（既存の個人試験許可範囲のみ）。

## 仕組み

1. 既存巡回結果とキャッシュから少数の公式ページを選ぶ。旧DBの来週の予約日を持つページを優先する。新しいWeb検索は行わない。
2. 最大4ページ、合計約24,000文字を1回のAI構造化にまとめる。JSON Schemaで型を統一する。原文引用は要求しない。自動再試行なし。長すぎるページは試験対象外として報告する。
3. `crawl.sqlite3` 内の新規テーブル `simple_events` / `simple_pages` に登録する。旧 `events` は変更しない。不明値はnull。明白な不正日付は項目単位で無効化し、イベントは候補として残す。新規テーブルに原文全文を保存しない。既存キャッシュは削除しない。
4. Pythonで今週末・予約開始・予約終了・直近締切・受付中を抽出する。今回の試験は予約日を優先。配信候補の公式ページを再取得し、同じURLの候補をまとめて1回のAI確認にかける。確認できなければ配信しない。
5. 訂正内容は新規DBに反映し、訂正後の条件で再抽出する。今回確認できたイベントだけでLINE用JSONを生成する。未確認のイベントは配信件数に含めない。

## 結果

- `data/pilot/simple-report.json`：抽出前後の件数、呼出回数、費用推定、抽出結果、確認結果、変更前後の値、LINEデータ。
- `data/pilot/simple-preview.json`：同じ試験結果とLINEデータ。旧 `v1-preview.json` は更新しない。
- `python -m src.simple_pilot validate`：LINE APIの形式検証のみ。配信はしない。確認済みカードがない場合は停止する。

## 制限と安全策

- 個人試験の既存許可範囲、robots.txt、同一ホストのHTTPS取得制限を継承する。公開・商用の許諾確認は別途必要。
- 月800円の既存推定費用台帳を共有する。1回の試験は既定60円、構造化3回・最終確認4回を上限とし、構造化には試験予算の半分を割り当てる。API実請求額の厳密な上限ではない。エラー時の自動有料再試行なし。
- 検索網羅性やAIの正答率はこの少数ページ試験だけでは保証できない。候補に入らなかったイベントは最終確認で救済されない。新規検索・長いPDFの分割・全地域運用への統合はこの試験結果を見て行う。
- 自動配信や旧方式への切替は行わない。API・公式サイトの実接続はユーザーのMacで確認する。ローカルテストではAIとWeb取得を模擬する。

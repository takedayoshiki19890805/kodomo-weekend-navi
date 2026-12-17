# こども週末ナビ v1.1.0 個人用統合版

既存の `.env`・SQLite DB・費用台帳・データを保持。ZIPを上書き展開して利用。現在の開発中は手動実行、将来は水曜収集・木曜配信を想定。

## 最初の一括実行（AI費用ゼロ）
```sh
cd ~/Desktop/kodomo-weekend-navi
unzip -o ~/Downloads/kodomo-weekend-navi-v1.1.0-full.zip
source .venv/bin/activate
python -m pip install -r requirements.txt &&
python -m ruff check . &&
python -m pytest -q &&
python -m src.weekly run --personal-pilot &&
python -m src.weekly validate --personal-pilot
```

`run` は固定サイト差分・発見済みURL・公式定型欄の解析・累積DB・配信候補の最新確認・LINEプレビューをまとめて実行。支出ゼロの初期設定。APIのWeb動的検索は `--allow-paid` のときだけ、定型欄に合わないページのAI構造化と最終確認も同様。月800円の既存台帳と1回の上限60円（変更可）は維持し、残額不足では呼び出さない。費用は推計で、請求額そのものではない。

`run` で候補概要とLINEカード内容、確認用SHA256を表示。再表示は `python -m src.weekly preview --personal-pilot`。送信しない検証は `python -m src.weekly validate --personal-pilot`。LINE画面での個人試験配信を行う場合のみ、表示を確認して以下を実行（SHA256を置換）。

```sh
python -m src.weekly send --personal-pilot --reviewed SHA256
```

LINE_USER_IDは既存.envの個人IDのみ。最新版、同日かつ24時間以内、確認済みイベントあり、同一内容未送信が必要。ネットワーク切断等で送信結果が不明な場合は再送しない。自動配信はまだOFF。水曜に全体収集した場合、木曜は `python -m src.weekly refresh --personal-pilot` で配信候補の公式ページだけを再確認する（AI費用ゼロ・変更または未確認の候補は保留）。その後 validate と明示送信を行う。木曜の自動配信はまだOFF。

## 変更点
- 固定一覧のETag/Last-Modified/本文+リンクハッシュと、変更・新規のみのAI構造化を維持。
- 固定巡回を異なるホスト間のみ最大6並列。同一ホストは従来のrobotsと待機時間を維持。
- 豊中市の年間予定表（2ページ）から年度・開催日・曜日・会場・対象・受付開始/終了を分離して取得。実際の公式ページを調査し、12月21日開始の3候補を発見。今回のコードは公開HTML相当の模擬表で試験。HTML構造の相違・曖昧な年や曜日・中止・不明な期間はAI候補に留める。
- 自治体・図書館の明示ラベルと万博moricaraの既知様式から、適合する個別ページはAIなしでDB化。公式URLのみから新規候補、定型に適合しない場合はAI待ち。予約状況は期日と空席を区別、終了・満員・中止を除外。
- 以前のAI確認に使った最新本文（その確認契約でのハッシュ）と今回取得した本文が一致する場合のみ、AI再確認を省略。旧版にはハッシュがないため初回は再利用できない。本文全体は新しい定型DBに保存しない。
- 動的検索の発見済みURLを保持し、一覧候補の登録・承認済み範囲の巡回・未承認サイトのレビュー待ちを維持。既存のAI候補を削除しない。無料モードでは新しい外部検索APIは実行せず、固定巡回内の新規リンクを取得する。
- `data/pilot/weekly-report.json` の official_checks（定型取得結果）、official_structure_count、unchanged_ai_verified_count、coverage、calls、pending_count、費用推計を確認。simple-report.json と simple-preview.json は新しい同一実行結果に更新される。未完了・古い結果は送信不可。
- 全情報源・全イベントの網羅や空席の保証はしない。個人用試験モード。商用向け情報源利用条件、未知サイトの承認、Mac実機での取得・LINE送信は別途実証が必要。

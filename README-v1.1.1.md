# こども週末ナビ v1.1.1 個人用統合版

既存 .env・累積DB・費用台帳を保持する上書きZIP。基本操作は README-v1.1.0.md と同じ。

```sh
cd ~/Desktop/kodomo-weekend-navi
unzip -o ~/Downloads/kodomo-weekend-navi-v1.1.1-full.zip
source .venv/bin/activate
python -m pytest -q &&
python -m ruff check . &&
python -m src.weekly run --personal-pilot &&
python -m src.weekly validate --personal-pilot
```

## 今回の実測に基づく改善
- v1.1.0 実測は固定57件中54件変更なし、AI費用推計0円、今週末2件・来週の予約開始3件・終了7件。予約機会は確保できたが、今週末のイベントと地域の網羅性は不足。
- 公式情報を調査し、万博イルミネーション・ラーメンイベントの指定日開催、EXPOCITYの当日参加券方式、池田市の複数会場巡回型イベント、高槻市親子アトリエ、豊中市の年省略形式のおりがみイベントに適合する抽出処理と公式URLの発見シードを追加。イベント内容自体はハードコードせず、毎回の公式記載から抽出。日付や年、開催条件が不明な場合は保留。
- 池田市の定期巡回一覧を有効化。新規・変更・未対応の公式詳細を優先、予約開始/締切・今週末候補の偏りを抑制。従来未対応だった公式ページを抽出規則更新時に一度再判定。定型欄確認枠を32→44に拡大し、ホスト間だけ並行化。
- 来週より後の予約開始候補の表示上限を7件に拡大。残り件数も表示。
- 月額推計残額・公式解析の結果別件数を実行報告へ追加。月上限800円を維持、無料モードでは外部動的検索API・AI構造化・AI検証の有料呼び出しなし。固定一覧からの新規リンク発見、過去の動的発見を保持。

## 検証
232テスト合格、Ruff合格。追加した6種類の公式ページ相当の模擬HTMLで抽出・重複排除・分類・無料実行を確認。実サイトの現在のHTML構造とMacでの運用・件数・LINE送信は未検証。全件網羅・空席は保証しない。

`data/pilot/weekly-report.json`, `simple-report.json`, `simple-preview.json`, `source-registry.json` を比較する。自動送信は無効のまま。明示送信・木曜の再確認手順は README-v1.1.0.md を参照。

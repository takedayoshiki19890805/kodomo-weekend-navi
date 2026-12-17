# こども週末ナビ v1.0.12 — AI構造化・DB品質優先版

## 方針
AIが原文からISO日付、時刻、予約期間の両端、対象年齢・学年、料金、根拠を構造化する。PythonはJSON Schema、原文照合、日付・曜日・期間・時刻・予約種別の整合性を検査する。矛盾を推測で修正しない。新方式で検証済みのレコードは、配信時に日付を再補正しない。予約状況は配信時点の日時から計算する。AIの自己申告だけで完全性は保証されない。

- `src/structure.py`: 抽出仕様、厳密な出力スキーマ、独立検証。
- `src/live.py`: Responses API Structured Outputs、構造化結果の検証と保存形式。
- `src/unified.py`: 旧抽出キャッシュの段階的再解析、固定ページの検証失敗時のフィードバック付き再試行（呼び出し・予算上限内）、配信除外理由。
- `src/audit_structure.py`: 保存済み報告の予約期間の無料監査。
- `src/benchmark_structure.py`: 独立したAI抽出ベンチマーク。8件の人工テキスト・過去報告の表記例を使う。実サイトの網羅率を測るものではない。

## 最初の実行（既存データを優先）
既存 `.env`、`data/pilot/crawl.sqlite3`、月額費用台帳を残す。ZIPはこれらを含まない。旧抽出結果は新方式で検証済みとみなさず、旧レコードを保持しつつ、再解析が成功したページ単位で置換する。配信候補が一時的に減る可能性がある。

```bash
cd ~/Desktop/kodomo-weekend-navi
unzip -o ~/Downloads/kodomo-weekend-navi-v1.0.12-full.zip
source .venv/bin/activate
python -m ruff check . --fix &&
python -m pytest -q &&
python -m ruff check . &&
python -m src.audit_structure data/pilot/v1-preview.json
```
上記はAPI課金なし。次に、既存キャッシュの再解析（検索なし、通常の新規巡回なし。監査ファイルがない場合は固定巡回が発生）。

```bash
python -m src.unified --personal-pilot --allow-paid --max-queries 0 --max-extractions 30 --run-limit-yen 100
open -R data/pilot/unified-report.json
```

内部推定上限100円/回、月800円を維持。実際の請求額の厳密な上限ではない。新方式のキャッシュは次回以降再利用。`quality_counts` と `delivery_exclusions`、`extraction` のエラーを確認する。旧情報を再解析してもサイトの確認日時を現在時刻に偽装しない。LINEは自動送信しない。配信候補がある場合のみ `python -m src.v1 validate` で検証する。

## 独立評価（任意）
`python -m src.benchmark_structure` は無料で評価ケース一覧を表示。実AIの抽出評価を行う場合のみ `python -m src.benchmark_structure --allow-paid --max-cases 3 --run-limit-yen 30` を実行する。月額台帳を共有し、イベントDBは更新しない。出力は `data/pilot/structure-benchmark.json`。

## 制約
- 新しい厳密JSON Schemaが実APIで受理されること、実サイトでの抽出精度は未検証。テストは模擬応答と既存報告で実施。
- 年の根拠がない、原文に矛盾がある、複雑な表・画像PDF、独立検証できない日付表記は保留。ページ単位で再解析が必要な場合がある。全イベントの抽出漏れゼロは保証しない。
- 旧CLIは互換性のため残すが、正式な試験運用は `src.unified`。旧プレビューの送信は避ける。オープンデータは別の既存CSV検証経路。
- 本改修では固定巡回先32か所、LINEの既存デザイン、費用管理を維持。公開・定期配信は実データ検証後。

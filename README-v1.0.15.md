# v1.0.15 — シンプル方式のDB蓄積と詳細ページ優先

- 既存の simple_events / simple_pages を維持する。原文引用・全項目の根拠照合は追加しない。
- 既存の audit-report.json に記録されたリンクのうち、カレンダーの催し名と一意に一致する同一ホストの承認済み詳細ページを優先する。会場名が末尾の括弧に追加される形式も対応。曖昧なリンクは採用しない。
- 配信前確認でも該当する詳細ページを取得する。詳細が不足するカレンダーだけでは予約受付中と確認しない。
- 同一詳細ページ・名称・開催期間の記録があり、時間帯が一致するかカレンダーに時間帯の記載がない場合は詳細記録を候補として優先する。元データは保持する。
- DB生成だけ: `--max-verify-calls 0`。確認だけ: `--max-extract-calls 0`。どちらも有料APIは明示許可が必要。自動LINE送信なし。
- `inventory_count` は全保存レコード数（過去・重複候補を含む）。`active_inventory_count` と `inventory_coverage` は対象地域・年齢・開催期間等で絞った候補。最終確認済み配信数とは異なる。

## DB蓄積の試験

```bash
python -m src.simple_pilot run --personal-pilot --allow-paid --fresh-extract --max-pages 20 --max-extract-calls 6 --max-verify-calls 0 --run-limit-yen 40
```

`data/pilot/simple-report.json` を確認。配信前確認を省略するため配信可能件数は0が正常。既存の月間内部予算800円を継承。推定額であり請求額の保証ではない。

## 検証範囲

158件のpytest。添付済みの旧audit-reportと今回のsimple-reportを使い、高槻カレンダー11レコードの詳細リンク候補をオフラインで照合。リンク先の最新本文、実際のAI抽出精度、Ruffは未検証。動的検索や長いPDFの改善、定期配信統合は今回の対象外。

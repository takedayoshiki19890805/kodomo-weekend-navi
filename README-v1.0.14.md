# こども週末ナビ v1.0.14 — シンプル方式の実測結果への対応

v1.0.13 の個人用試験では8ページ中4ページが解析完了、4ページが `incomplete AI response`。3件を登録し、3件を配信前確認した。今回の変更はその結果に基づく。全体統合や自動配信はまだ行わない。

- 抽出出力上限を6,000から12,000トークンへ。未完了理由・出力トークン数を記録する。原因が出力上限だったかは前回のログだけでは不明。
- カレンダーと長文ページを個別バッチ化し、毎日開催の日付列挙や冗長な備考を減らす。未完了バッチは自動再試行せず、別バッチの処理を続ける（通信/APIエラーは停止）。
- 不明な文字列をnullに正規化。当日受付と事前予約、イベント名と講師名、申込期間と空き状況を区別する指示を追加。既存の「事前予約不要」表示に当日受付を追加。
- 成功したページのハッシュは維持し、未処理ページを優先。新方式のDBは試行をまたいで蓄積し、配信は今回公式サイトで確認したイベントだけ。
- API費用は従来の内部推定予算と連動。実請求額の上限ではない。

## 前回失敗した4ページだけを再試験

```bash
python -m pytest -q &&
python -m src.simple_pilot run --personal-pilot --allow-paid --fresh-extract \
  --url 'https://www.city.toyonaka.osaka.jp/kosodate/area_parenting_supp/hoppe/hoppekouza.html' \
  --url 'https://www.senrichuou.com/event/pal-night-christmas2026/' \
  --url 'https://www.city.takatsuki.osaka.jp/calendar/' \
  --url 'https://www.city.ibaraki.osaka.jp/kikou/kodomoikusei/kosodates/eventkouza/66801.html' \
  --max-pages 4 --max-extract-calls 3 --max-verify-calls 4 --run-limit-yen 60
```

結果は `data/pilot/simple-report.json`。既存DBは削除しない。LINEへの送信は行わない。予算やページ取得状況により全件処理できない場合がある。ライブAPIの品質は未検証。Ruffは開発環境にないため未実行。

# こども週末ナビ
初期プロトタイプ。実イベントの配信はまだ行いません。

```bash
python -m pytest -q
python -m ruff check .
python -m src.navi demo
python -m src.navi collect
```
収集候補は未検証のため全件無効。規約・robots・URLを確認後に個別に有効化する。demo は架空データ。collect はページ本文の変更検知のみで、イベント抽出・登録は未実装。APIキー不要。

## v0.2 統合試作
- `python -m src.pipeline demo` : 架空イベントからLINE Flex JSONを生成（送信なし）。
- `python -m src.navi collect` : 承認済みURLのみ取得。初期状態は全件無効。
- `python -m src.pipeline extract --allow-paid --max-pages 3` : .envにOPENAI_API_KEYとOPENAI_MODELを設定した場合のみ有料抽出。変更されたページのみ対象。実API未検証。
- `python -m src.pipeline preview` : DBから配信候補JSONを生成。
- 取得許可・robots・詳細ページ構造を個別確認するまで承認しないこと。候補台帳は未検証。LINE送信、年齢別順位、異なるURL間の重複排除、定期実行は未実装。

## v0.3 LINE接続準備

`python -m src.delivery --demo` は架空イベントのJSONを生成するだけです。
LINE公式アカウントでMessaging APIを有効化し、チャネルアクセストークンと自分のユーザーIDを `.env` に設定してください。`.env` はGitに登録しないこと。
`python -m src.delivery --demo --validate` はLINE APIのメッセージ検証のみ。
`python -m src.delivery --demo --send` は自分のLINEに架空イベントを実送信します（配信枠を消費する可能性あり）。公式アカウントを友だち追加してください。
実イベントの送信は禁止中です。毎週木曜7時のGitHub ActionsはオフラインのデモJSON生成のみで、送信しません。実行時刻は遅延することがあります。
DBのクラウド永続化、詳細ページ探索、情報源80件の検証、リッチメニューとWebhook、API予算管理は未実装です。

## v0.4 デザイン実機テスト
既存の .env をそのまま使用。`python -m src.delivery --demo --validate` で形式検証し、`python -m src.delivery --demo --send` で自分宛てに架空イベントを送信する。3カテゴリは独立したカルーセル、締切間近は別カード。画像は権利確認前のため未使用。実イベント送信は引き続き無効。OpenAI実通信・情報源審査・リッチメニューは未完了。

## v0.5 コンパクトカード
microサイズ、余白縮小、日付重複削除、詳細リンクの小型化。従来のLINE検証・送信コマンドを使用。OpenAI接続テストは .env に OPENAI_API_KEY と OPENAI_MODEL を追加し `python -m src.api_check --allow-paid` を実行する（有料、架空データのみ）。実サイト収集は未承認のまま。

## 最新統合版
v1.0.11 の実行手順・変更点: [README-v1.0.11.md](README-v1.0.11.md)

最新版 v1.0.12: [AI構造化・DB品質優先版](README-v1.0.12.md)

最新版 v1.0.16: [差分巡回・動的検索から育つ固定サイト・累積DB・確認済みLINEプレビュー](README-v1.0.16.md)

最新版 v1.0.17: [実行結果に基づく確認バッチ化と待ち行列改善](README-v1.0.17.md)

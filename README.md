# こども週末ナビ
初期プロトタイプ。実イベントの配信はまだ行いません。

```bash
python -m pytest -q
python -m ruff check .
python -m src.navi demo
python -m src.navi collect
```
収集候補は未検証のため全件無効。規約・robots・URLを確認後に個別に有効化する。demo は架空データ。collect はページ本文の変更検知のみで、イベント抽出・登録は未実装。APIキー不要。

# こども週末ナビ v1.0 個人試験
既存フォルダへ上書きする差分ZIP。既存.envとDBを保持する。

```
cd ~/Desktop/kodomo-weekend-navi
unzip -o ~/Downloads/kodomo-weekend-navi-v1.0-pilot.zip
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
python -m src.v1 plan --personal-pilot
python -m src.v1 collect --personal-pilot --allow-paid
python -m src.v1 validate
```
収集結果は data/pilot/v1-preview.json。内容確認後、表示されたハッシュで `python -m src.v1 send --reviewed HASH`。空配信、期限切れ、重複送信を防止。送信失敗時は送信マーカーを確認する。個人試験フラグは公開公式候補を暫定対象にするが、規約確認済みという意味ではない。robots、低頻度、公式リンク、事実抽出を使用。禁止が判明したサイトは除外する。新規ホストは候補のみ。予算は推定予約額（検索30円、抽出10円）、実請求の上限ではない。月800円の既存台帳を共有。収集により大部分を消費する可能性あり。検索回数は --max-queries で調整。

定期運用は実機確認後、`python scripts/install_schedule.py --install`。Macの現地時刻が日本時間であることが前提。水曜18時収集、木曜7時配信。Macの起動・ログイン・通信が必要。スリープ時は遅延し得る。クラウド常時稼働ではない。送信は明示的なインストール後のみ。個人用のみ、一般公開前に規約を再確認。

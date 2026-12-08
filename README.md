# majsoul-log-collector

雀魂（Mahjong Soul）の試合ログを収集し、重複を除去して貯めるためのリポジトリ。

## 仕組み（予定パイプライン）

1. 収集: 対象プレイヤーの直近の試合ログを最大100件取得し、`inbox/` に JSON / JSONL で置く
2. 重複除去: `scripts/collect.py` が試合ID（uuid）単位で既存の `data/games.jsonl` と照合し、新規分だけを追加する
3. 保存: 結果をこのリポジトリに commit / push する

## 使い方（取り込み部分）

```bash
# 拡張機能などでエクスポートした JSON / JSONL を inbox/ に置いてから:
python3 scripts/collect.py
# -> added=N duplicates=M total=T と表示され、data/games.jsonl と data/index.json が更新される
```

## 未確定事項

- 収集方式は確定済み: Chrome 拡張は使わず、雀魂自身の Lobby API をスクリプトで直接叩く（docs/MAJSOUL_CLIENT.md）
- 実行は都度手動（ワンタイム）で行う。定期実行はしない

## 注意

- アカウントのパスワードやトークンはこのリポジトリに置かない（公開リポジトリ）
- 雀魂の利用規約と、短時間の大量アクセスを避けるレート配慮を守る

## Step 1（実装済み）: 識別子の取得と重複なし push

牌譜そのものではなく、まず「どの対局があるか」の識別子（uuid・牌譜URL・日時・モード・自分の順位/点数）を集めて `data/games.jsonl` に重複なく貯め、このリポジトリに push する段階。

```bash
python3 -m mlc.cli step1     # 一覧取得 + inbox 取り込み + 重複除去して保存
python3 -m mlc.cli status    # 現在の件数
python3 tests/test_step1.py  # 基本テスト（pytest でも可）
```

- 一覧取得は雀魂自身の Lobby API `fetchGameRecordList`（`mlc/majsoul.py`）。Yostar quick-login で実行ごとに新しいセッションを払い出してログインする（docs/MAJSOUL_CLIENT.md）。資格情報は `secrets/majsoul.json`（commit しない）。amae-koromo 経由の一覧は銀の間を対象外とするため不採用。
- inbox/ に牌譜URL一覧（.txt）や JSON/JSONL を置けば、一覧に載らない対局も同じ重複除去で取り込める。
- 実行はワンタイム/都度手動のみ。定期実行（cron 等）は設定していない。

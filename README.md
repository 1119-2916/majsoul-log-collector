# majsoul-log-collector

雀魂（Mahjong Soul）の試合ログを毎日定時に収集し、重複を除去して貯めるためのリポジトリ。

## 仕組み（予定パイプライン）

1. 収集: 対象プレイヤーの直近の試合ログを最大100件取得し、`inbox/` に JSON / JSONL で置く
2. 重複除去: `scripts/collect.py` が試合ID（uuid）単位で既存の `data/games.jsonl` と照合し、新規分だけを追加する
3. 保存: 結果をこのリポジトリに commit / push する（毎日定時に定期実行）

## 使い方（取り込み部分）

```bash
# 拡張機能などでエクスポートした JSON / JSONL を inbox/ に置いてから:
python3 scripts/collect.py
# -> added=N duplicates=M total=T と表示され、data/games.jsonl と data/index.json が更新される
```

## 未確定事項

- 対象アカウントのプレイヤーID（未提供。`config.example.json` を参照）
- 収集に使う Chrome 拡張の正確な名前 / ストアURL と、そのエクスポート形式
  - 既知の拡張（雀魂牌譜検討サポーター等）は牌譜閲覧画面で単局を変換するもので、「IDを渡して100件一括収集」とは挙動が異なるため、同定が必要
  - Chrome 拡張は利用者本人の Chrome プロファイル上でしか動かず、サーバー側の定期実行（cron）からは直接起動できない。そのため定期実行では、拡張が裏で叩いている取得元（公開API等）をスクリプトで再現する方式を第一候補とする
- 定期実行の時刻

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

- 一覧取得は amae-koromo `player_records`（要: 数値の account_id）。現在は mirror が Cap トークンを要求するため、トークンが無いと `listing.status = blocked` と正直に記録して止まる（`data/index.json` に理由が残る）。トークンは `secrets/cap_token` か環境変数 `MLC_CAP_TOKEN` に置く（commit しない）。
- inbox/ に牌譜URL一覧（.txt）や JSON/JSONL を置けば、一覧に載らない対局も同じ重複除去で取り込める。
- 毎日 06:12 JST に定期実行し、変化があれば自動で commit / push する。

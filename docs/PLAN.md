# majsoul-log-collector 実装計画

Dec 12, 2026 · @tatsuya.ikeda

本リポジトリを mono-repo として、muse（スケジューラ兼インタフェース）と Google Cloud（解析と保管の実体）に分かれた雀魂解析システムを構築する計画。前身の詳細設計書は docs/DESIGN.md、P0 確認結果は docs/P0_CHECKS.md。本書はそれらの見直しと、grilling セッションでの合意に基づく実装計画の確定版。

## 責務分担

| 側 | 役割 |
| --- | --- |
| muse | 日次スケジューラ、雀魂 API の呼び出し、GCP リソースのトリガー、phone からの SSH 操作 |
| Google Cloud | 全ての状態と解析結果の保管（GCS）、Epsilon-Prism 実行（Spot VM）、LLM Agent 実行（同 VM）、秘密情報の管理（Secret Manager） |
| Discord | 日次サマリと deep 解析結果の閲覧面。phone からもここで完結する |

muse はインタフェースと軽い入出力だけを担い、重い処理を実行し結果を保管するのは全て GCP 側にする。ローカル SQLite や BigQuery は v1 では使わず、GCS 上の per-uuid JSON と per-game JSONL だけで状態を保つ（将来 BQ への昇格は 1 回の load で済むよう、スキーマは BQ 想定で揃える）。

## アーキテクチャ

```
muse (scheduler + CLI)                     GCP
──────────────────────                     ──────────────────────────────
cron 日次
  └ mlc run-daily
    ├ fetchGameRecordList (雀魂 API)
    ├ fetchGameRecord 10分/件       ──→  gs://.../raw/{uuid}.bin
    ├ meta JSON per-uuid            ──→  gs://.../meta/{uuid}.json
    └ gcloud start VM               ──→  Spot VM（停止保持）起動
                                           ├ Epsilon-Prism: pending を全件 lite dump
                                           │   → gs://.../epsilon/{uuid}.json.gz
                                           │   → gs://.../decisions/{uuid}.jsonl (lite)
                                           ├ Discord post: 対局一覧 + lite サマリ
                                           └ self-shutdown

phone / terminal → SSH to muse
  └ mlc {status|list|view|deep|deep-opus|fetch-now}
     └ gcloud compute ssh --command=".../{action}.sh {args}"
                                           ├ VM 起動 → Agent (Sonnet) → 
                                           │   gs://.../deep/{uuid}_{step}.json
                                           ├ Discord thread: deep narrative
                                           └ self-shutdown
```

## 設計決定一覧

| 項目 | 決定 | 理由 |
| --- | --- | --- |
| fetch の実行場所 | muse | 既存の credentials / proxy 設定を活用、GCP への移植コストを避ける |
| GCP プロジェクト | 新規作成（mlc-prod-xxxx） | IAM と課金の分離、実験段階での事故範囲限定 |
| 状態ストア | GCS に per-uuid JSON / JSONL | BigQuery は集計が必要になった時点で導入、今は保留 |
| スロットリング | 10分/件 継続 | 既存 fetch_slow.py の慎重運用を踏襲、停止リスクを増やさない |
| VM ライフサイクル | スポット、停止保持、オンデマンド起動 → self-shutdown | 停止中は無課金、再起動は数十秒、永続ディスクに環境焼き込み |
| トリガー経路 | muse から gcloud compute ssh --command | Cloud Scheduler 等の別経路を増やさず muse に集約 |
| Epsilon の使途 | 数値エンジン（value function）としてのみ | reviewer UI は自然言語解説を出さないため v1 では閲覧経路から外す |
| LLM Agent モデル | OpenAI GPT-4o default、reasoning モデル（o1 系）は手動再解析（mlc deep-reasoning）| OpenAI API Compatible 形式で統一、将来別プロバイダへ乗り換え可能。自動プロンプトキャッシュ前提 |
| deep 対象 | loss_pt ≤ bad_move_pt かつ loss_pt 悪い順で最大3件/半荘 | 全判断 LLM 化はコスト破綻、価値ある判断に集中 |
| lite の中身 | Epsilon 生出力をそのまま dump（タグ・narrative なし）| 動かしてから品質向上、v1 は agent 完成を優先 |
| 知識ベース | yabejp 1 サイトを crawl → .md → summary → index、agentic 探索（kb_list_topics / kb_read）| 事前チャンク検索ではなく agent が能動的に読む構造 |
| 閲覧面 | Discord（daily lite 全対局分 + on-demand deep の thread）| phone で完結する前提 |
| muse CLI | status / list / view / deep / deep-opus / fetch-now の固定集合 | 開放的なシェルを避け canned action のみ |
| backfill | 直近 20 対局を lite のみ、残りは後日の backfill コマンドで段階的に | 一括は多すぎるため、価値検証に必要な量に絞る |
| secrets | リポジトリは public、全 secret を gitignore、各環境で user が個別配置 | muse（ファイル）/ GCP（Secret Manager）/ dev ターミナル（環境変数）|

## リポジトリ構成（追加予定）

```
majsoul-log-collector/
  mlc/                     既存。CLI と muse 側ロジック
  scripts/                 既存。fetch_slow.py 等
  deploy/
    terraform/             GCP インフラ定義（GCS / VM / SA / Secret Manager）既存
    vm/
      startup.sh           VM 起動時に走る
      analyze.py           Epsilon lite dump
      agent.py             LLM Agent（deep）
      scripts/
        deep.sh            canned action: muse から gcloud ssh で kick される
        deep-opus.sh
  kb/
    sources.yaml           crawl 対象（まずは yabejp のみ）
    crawled/               crawl 結果の .md（gitignore 判断は Phase 4 で）
    index.json             agent 向けトピック index
  docs/
    DESIGN.md              既存
    PLAN.md                本書
    MLC_USAGE.md           muse CLI の使い方（Phase 6 で追加、sec 1-2 のみ）
    P0_CHECKS.md           既存
    TOKEN.md               既存
    MAJSOUL_CLIENT.md      既存
```

## フェーズ

各フェーズは独立に動作確認できる単位で切る。Phase 0 以降は順序依存あり。

### Phase 0: GCP 基盤（1〜2日）

- 新規 GCP プロジェクトを user が作成、課金有効化
- Terraform 雛形: GCS バケット（raw / meta / epsilon / decisions / deep）、Spot VM テンプレート、サービスアカウント 2 つ（muse 用 / VM 用）、Secret Manager（openai-api-key / discord-webhook-url）
- VM ブートディスク image: Temurin JDK 21 + Epsilon-Prism v760 jar + モデル + Python 3.12 + 基本パッケージ（Google Cloud SDK、openai SDK）
- muse に SA JSON key を手動配置（gitignored path）

### Phase 1: muse → GCS data migration（1日）

- `mlc/gcs.py`: upload/download helpers
- 既存 `data/games.jsonl` を per-uuid `gs://.../meta/{uuid}.json` に展開して upload
- 既存 `data/raw/*.bin` を `gs://.../raw/{uuid}.bin` に upload
- `scripts/fetch_slow.py` に fetch 直後の GCS push を追加

### Phase 2: VM lite pipeline（2〜3日）

- `deploy/vm/analyze.py`: GCS から pending を列挙 → Epsilon で解析 → raw .json.gz と decisions/{uuid}.jsonl（lite）を GCS push → self-shutdown
- muse の `mlc run-daily` に VM start → 完了待ち → ログ回収を追加
- 直近 20 対局 backfill を一度だけ実行

### Phase 3: Discord daily post（1日）

- muse 側 `mlc report` が GCS から lite を集計して Discord webhook に post
- 投稿内容: 新規対局の一覧（uuid、時刻、モード、順位、判断総数、is_best=0 件数、loss_pt 上位3件の抜粋）と各対局への `mlc view / deep` コマンド例

### Phase 4: KB crawler（1〜2日）

- `kb/sources.yaml` に yabejp のエントリポイント
- クロールして `kb/crawled/*.md` を生成（robots.txt 遵守、低頻度アクセス）
- Sonnet で各ページの要約生成 → `kb/index.json`（topic id、タイトル、要約、パス）
- VM image に焼き込むか、GCS 経由でマウントかは実装時に選択

### Phase 5: LLM Agent（3〜5日）

- `deploy/vm/agent.py`: OpenAI GPT-4o、ツール `kb_list_topics` / `kb_read(path)` を提供。SDK は `openai`、将来別プロバイダに乗り換えるときは base_url とモデル名だけを差し替える
- 出力スキーマは以下。

```json
{
  "uuid": "...", "round": "東3-0", "step_index": 42, "junme": 8,
  "context": { "my_hand": "...", "river_summary": "...", "score": [...], "my_rank": 2, "dora": "...", ... },
  "chosen":        { "action": "打7m", "loss_pt": -82.3, "rank_in_candidates": 4 },
  "epsilon_best":  { "action": "リーチ5p", "value": 0.42 },
  "top_candidates":[ { "action": "...", "value": 0.42 }, ... 上位5件 ],
  "analysis": {
    "why_chosen_was_bad": "自然言語解説",
    "why_best_is_right":  "自然言語解説",
    "applicable_theory":  [ "リーチ判断の3要素", "終盤の押し引き" ],
    "kb_references":      [ "yabejp/tactics/riichi.md#section-3", ... ]
  },
  "agent_meta": { "model": "gpt-4o", "turns": 4, "tokens_in": 12000, "tokens_out": 1800 }
}
```

- `deploy/vm/scripts/deep.sh`: 引数 uuid、deep 実行 → GCS push → Discord thread に narrative を整形して post
- `deploy/vm/scripts/deep-reasoning.sh`: 同、ただし reasoning モデル（o1 系）で再解析

### Phase 6: muse CLI + usage doc（1〜2日）

- `mlc/cli.py` にサブコマンド追加: `status` / `list [--since D]` / `view {uuid}` / `deep {uuid}` / `deep-reasoning {uuid}` / `fetch-now` / `backfill --from D --limit N`
- 各コマンドは内部で `gcloud compute ssh --command="bash /opt/mlc/scripts/{action}.sh {args}"` を呼ぶだけ
- `docs/MLC_USAGE.md` にセクション 1（Discord の読み方）と 2（コマンド早見表）を記述。シナリオ / 拡張手順は動かしながら追記する

### Phase 7: 本番化（0.5日）

- muse の cron に `mlc run-daily` を登録
- 1 日分の smoke test
- 失敗時のロールバック手順を MLC_USAGE.md に追記

### Phase 8+: 品質向上（継続）

- lite 層にルールベースのタグと短文 narrative を追加
- KB 対象を yabejp 以外に拡大
- Agent のプロンプト / tool surface を iteration
- amae-koromo 連携（金の間到達後、`https://amae-koromo.sapk.ch/player/103101147/8` を参照先として統合）
- BigQuery への昇格判断

## コストモデル（月額、推定）

| 項目 | 月額 |
| --- | --- |
| GCS ストレージ（~1GB）| ~$0.03 |
| GCP Compute Engine spot e2-standard-2（~5 hr/日 稼働）| ~$4 |
| Persistent disk（30GB）| ~$1.3 |
| BigQuery | $0（未使用）|
| OpenAI GPT-4o API（1日 10対局 × 3 deep、自動プロンプトキャッシュ有効）| ~$70〜100 |
| Secret Manager | ~$0.1 |
| 合計 | **~$75〜105/月** |

初期 backfill（20対局 lite のみ）: ~$0.5 の one-shot。reasoning モデル手動再解析はコマンド1回あたり ~$1〜3 を上乗せ。

## User が各環境で手配するもの

| 環境 | 準備 |
| --- | --- |
| GCP | プロジェクト作成・課金有効化・Secret Manager に `openai-api-key` と `discord-webhook-url` を投入 |
| muse | GCP SA JSON key と Discord webhook URL を `secrets/`（gitignored）に手動配置 |
| このターミナル（dev）| `gcloud auth login`、必要時のみローカル環境変数で API key を保持 |

## 残リスク / 検証が必要な項目

- 1 対局の Epsilon 解析時間（既存 P0 検証では約 1 秒/対局、ただし環境依存）→ 日次バッチが想定時間内に収まるか
- yabejp の robots.txt 確認とクロール頻度
- Discord の 2000 字制限 → deep narrative が長くなるケースの thread 分割戦略
- OpenAI GPT-4o の実コスト（自動プロンプトキャッシュの効き具合、ターン数の分布）
- VM 起動時間と pending 件数のバランス（多数の pending を抱えた日に解析が間に合うか）

## 変更履歴

- 2026-12-12: 初版。grilling セッション（2026-12-12）での合意に基づく。
- 2026-12-12: LLM プロバイダを Anthropic から OpenAI に変更。Claude Code Pro プランとは別の従量課金になるため、OpenAI API Compatible 形式で統一する。デフォルトは GPT-4o、手動再解析は reasoning モデル（o1 系）。

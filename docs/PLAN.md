# majsoul-log-collector 実装計画

Dec 16, 2026 · @tatsuya.ikeda

本リポジトリを mono-repo として、muse（スケジューラ兼インタフェース）と Google Cloud（解析と保管の実体）に分かれた雀魂解析システムを構築する計画。前身の詳細設計書は docs/DESIGN.md、P0 確認結果は docs/P0_CHECKS.md。本書はそれらの見直しと、grilling セッションでの合意に基づく実装計画の確定版。

## スコープ

対象は **4 人段位戦 半荘（東南戦）のみ**。東風戦・友人戦・三人打ち・大会モードは分析スコープから外す。理由は Epsilon-Prism v760 が半荘 8 局を前提とした価値関数であり、東風戦では replay 検証が通らずモデルの評価も半荘仮定で狂うため。既存コーパス（主に銀の間 東風戦）は分析対象から外し、将来東風対応が入れば蘇らせる方針。

ランク帯は amae-koromo の enum でいう金・玉・王座（mode 9・12・16）を対象とし、ユーザーの昇格に追随する。銀以下は amae-koromo の追跡外なので自動では対象にならない。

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
    ├ amae-koromo player_records (uuid 一覧、mode フィルタ適用済み)
    ├ fetchGameRecord 10分/件       ──→  gs://.../raw/{uuid}.bin
    ├ meta JSON per-uuid            ──→  gs://.../meta/{uuid}.json
    └ gcloud start VM               ──→  Spot VM（停止保持）起動
                                           ├ Epsilon-Prism: pending を全件分析
                                           │   → gs://.../epsilon/{uuid}.json.gz  (raw)
                                           │   → gs://.../decisions/{uuid}.jsonl (lite: 乖離判断 top-N)
                                           ├ Discord post: 対局要約 + 乖離判断
                                           └ self-shutdown

phone / terminal → SSH to muse
  └ mlc {status|list|view|deep|deep-reasoning|fetch-now}
     └ gcloud compute ssh --command=".../{action}.sh {args}"
                                           ├ VM 起動 → Agent (OpenAI) → 
                                           │   gs://.../deep/{uuid}_{step}.json
                                           ├ Discord thread: deep narrative
                                           └ self-shutdown
```

## 設計決定一覧

| 項目 | 決定 | 理由 |
| --- | --- | --- |
| 分析対象 | 4 人段位戦 半荘（東南）のみ | Epsilon が半荘前提、東風は replay 検証を通らない |
| fetch の実行場所 | muse | 既存の credentials / proxy 設定を活用、GCP への移植コストを避ける |
| listing 経路 | amae-koromo player_records（mode フィルタ適用）| 雀魂 fetchGameRecordList は認証コストが高い、amae-koromo なら anonymous |
| GCP プロジェクト | 新規作成（mjsoul-auto-review）| IAM と課金の分離、実験段階での事故範囲限定 |
| 状態ストア | GCS に per-uuid JSON / JSONL | BigQuery は集計が必要になった時点で導入、今は保留 |
| スロットリング | 10分/件 継続 | 既存 fetch_slow.py の慎重運用を踏襲、停止リスクを増やさない |
| VM ライフサイクル | スポット、停止保持、オンデマンド起動 → self-shutdown | 停止中は無課金、再起動は数十秒、永続ディスクに環境焼き込み |
| トリガー経路 | muse から gcloud compute ssh --command | Cloud Scheduler 等の別経路を増やさず muse に集約 |
| Epsilon の使途 | 数値エンジン（value function）としてのみ | reviewer UI は自然言語解説を出さないため v1 では閲覧経路から外す |
| reviewer jar の入手 | KoutaChan/Epsilon のソースから `./mvnw` build | release の Windows installer は Linux DJL native を同梱しない |
| LLM Agent モデル | OpenAI GPT-4o default、reasoning モデル（o1 系）は手動再解析（mlc deep-reasoning）| OpenAI API Compatible 形式で統一、将来別プロバイダへ乗り換え可能。自動プロンプトキャッシュ前提 |
| lite の中身 | 「乖離判断」の抽出のみ（タグ・narrative なし）| 全判断ダンプは量が多すぎる、v1 は価値のある判断に絞る |
| 乖離判断の定義 | 自席の判断から loss\_pt >= 1500 pt、1 半荘につき上位 3 件 | 初期値。実データ投入後に閾値と件数を調整する |
| deep 対象 | 乖離判断のうち user が mlc deep で指定した対局のみ | 全判断 LLM 化はコスト破綻、価値ある判断に集中 |
| 知識ベース | yabejp 1 サイトを crawl → .md → summary → index、agentic 探索（kb_list_topics / kb_read）| 事前チャンク検索ではなく agent が能動的に読む構造 |
| 閲覧面 | Discord（daily lite 全対局分 + on-demand deep の thread）| phone で完結する前提 |
| muse CLI | status / list / view / deep / deep-reasoning / fetch-now の固定集合 | 開放的なシェルを避け canned action のみ |
| backfill | 初回は過去 20 対局の東南戦のみを lite 解析 | 既存コーパスは主に東風戦で対象外、新規対局が揃うのを待つ |
| secrets | リポジトリは public、全 secret を gitignore、各環境で user が個別配置 | muse（ファイル）/ GCP（Secret Manager）/ dev ターミナル（環境変数）|

## 乖離判断の仕様

Epsilon の result 文書（format 7）には各局面での判断とその評価が入っている。lite 層ではここから「自席の判断」のみを取り出し、以下の条件で絞る。

- **自席の判定**: record.names からユーザー nickname の index を取得、seat が一致する判断のみ
- **loss\_pt の計算**: `loss_pt = candidates[chosen].loss - candidates[0].loss`。chosen が best と一致すれば 0
- **閾値**: `loss_pt >= 1500`。1500 pt は半荘終了時の順位に体感で影響する最小単位のつもりで置いた初期値。実運用後に調整
- **上限**: 1 半荘につき loss\_pt の大きい順に最大 3 件まで

decisions/{uuid}.jsonl の 1 行の形（BQ 想定スキーマ）:

```json
{
  "uuid": "...", "seat": 3, "step_index": 42,
  "round": "東3-0", "honba": 0, "kyotaku": 1, "turn": 8, "remaining": 17,
  "decision_kind": "打牌",
  "chosen":  { "action_id": 42, "label": "打7m", "loss": 123.4 },
  "best":    { "action_id": 18, "label": "リーチ5p", "loss": 41.1 },
  "loss_pt": 823,
  "candidates": [
    { "action_id": 18, "label": "リーチ5p", "loss": 41.1 },
    { "action_id": 7,  "label": "打3s",     "loss": 68.9 },
    { "action_id": 42, "label": "打7m",     "loss": 123.4 }
  ]
}
```

`decision_kind` は候補の中身から推定（docs/DESIGN.md §analyze の表に従う）。action の label 整形は Epsilon の生 action id をそのまま持つのが v1 の最短路で、Markdown 化は Phase 3 の extractor 側で行う。

## Discord 通知の形

daily webhook は 1 日 1 投稿、対局ごとに短い要約と乖離判断の箇条書き。

```
📅 2026-12-16 の対局解析（PlateUp! @ 金の間 東南）

🀄 試合 1  10:23 開始  3 着  −8700
乖離判断 2 件:
- 東3-0 5巡目 打牌  チョイス 3m → 推奨 7p  loss 2800
- 南2-0 10巡目 立直  チョイス 立直 → 推奨 ダマ継続  loss 1700
深掘り: mlc deep abc123

🀄 試合 2  ...
```

深掘りは user が `mlc deep <uuid>` を叩いた時のみ起動、deep narrative は thread として返す。

## リポジトリ構成（追加予定）

```
majsoul-log-collector/
  mlc/                     既存。CLI と muse 側ロジック
  scripts/                 既存。fetch_slow.py 等
  deploy/
    terraform/             GCP インフラ定義（GCS / VM / SA / Secret Manager）既存
    vm/
      startup.sh           VM 起動時に走る
      analyze.py           Epsilon パイプライン（既存、Phase 2b で検証）
      extract.py           Epsilon result → 乖離判断 jsonl（Phase 3）
      agent.py             LLM Agent（Phase 6）
      scripts/
        deep.sh            canned action: muse から gcloud ssh で kick される
        deep-reasoning.sh
  kb/
    sources.yaml           crawl 対象（まずは yabejp のみ）
    crawled/               crawl 結果の .md
    index.json             agent 向けトピック index
  docs/
    DESIGN.md              既存
    PLAN.md                本書
    MLC_USAGE.md           muse CLI の使い方（Phase 7 で追加、sec 1-2 のみ）
    P0_CHECKS.md           既存
    TOKEN.md               既存
    MAJSOUL_CLIENT.md      既存
```

## フェーズ

各フェーズは独立に動作確認できる単位で切る。順序依存あり。

### Phase 0: GCP 基盤　✓ 完了

- GCP プロジェクト `mjsoul-auto-review` 作成、課金有効化
- Terraform: GCS バケット、Spot VM テンプレート、サービスアカウント 2 つ、Secret Manager、Cloud NAT、Cloud Router
- muse に SA JSON key を手動配置（gitignored path）

### Phase 1: muse → GCS data migration　✓ 完了

- `mlc/gcs.py`: upload/download helpers
- 既存 `data/games.jsonl` を per-uuid `gs://.../meta/{uuid}.json` に展開して upload
- 既存 `data/raw/*.bin` を `gs://.../raw/{uuid}.bin` に upload
- `scripts/fetch_slow.py` に fetch 直後の GCS push を追加

### Phase 1b: mode フィルタで東南戦のみ listing　進行中

- `mlc/config.py` の `modes` デフォルトを `[16, 12, 9]`（王座/玉/金 東南）に変更
- `config.example.json` に方針を記述
- 既存 games.jsonl は書き換えない（過去の東風戦エントリも残す、fetch 側で差分追加のみ）

### Phase 2a: VM + Epsilon reviewer　✓ 完了

- Terraform で Spot VM 定義（`enable_vm` フラグで作成）
- `deploy/vm/startup.sh`: JDK 21 + Python venv + Epsilon artifact + owner key + systemd unit
- Epsilon reviewer は KoutaChan/Epsilon ソースから `./mvnw` build し jar を GCS に配置（`scripts/upload_epsilon_artifacts.sh` は Windows installer 由来、別途ソースビルド手順を README に）
- 動作確認: `/api/models` が epsilon-prism v760 を `available: true` で返す

### Phase 2b: analyze.py の東南戦実証

- `deploy/vm/analyze.py` はすでに実装済（GCS pending 列挙 → Epsilon API → gzip → GCS epsilon/{uuid}.json.gz）
- 東南戦の実データ 1 件を流し、強制 replay を通過することを確認
- 失敗したらログを元にパイプラインを修正

### Phase 3: 乖離判断 extractor

- `deploy/vm/extract.py`: GCS の `epsilon/{uuid}.json.gz` を読み、自席の判断から loss\_pt 上位 N 件を抽出して `decisions/{uuid}.jsonl` に書く
- 閾値 1500、件数 3 はコマンドラインフラグ化しておき、調整しやすくする
- analyze.py の末尾に組み込むか、別プロセスとして追加するかは実装時に判断

### Phase 4: Discord daily 通知

- muse 側 `mlc report` が GCS から decisions/*.jsonl を集計して Discord webhook に post
- 投稿内容: 当日新規対局の一覧 + 乖離判断の人間可読サマリ + `mlc deep {uuid}` のコマンド例
- Discord の 2000 字制限超過時は thread 分割（実装は Phase 6 で深掘り）

### Phase 5: KB crawler

- `kb/sources.yaml` に yabejp のエントリポイント
- クロールして `kb/crawled/*.md` を生成（robots.txt 遵守、低頻度アクセス）
- 各ページの要約を LLM で生成 → `kb/index.json`（topic id、タイトル、要約、パス）
- VM image に焼き込むか GCS 経由でマウントかは実装時に選択

### Phase 6: LLM Agent

- `deploy/vm/agent.py`: OpenAI GPT-4o、ツール `kb_list_topics` / `kb_read(path)` を提供
- 入力は Phase 3 の decisions/{uuid}.jsonl の 1 行 + 周辺の局面情報
- 出力スキーマは [原計画の Phase 5 で定義したもの](#phase-6-llm-agent) を踏襲:

```json
{
  "uuid": "...", "round": "東3-0", "step_index": 42, "junme": 8,
  "context": { "my_hand": "...", "river_summary": "...", "score": [...], "my_rank": 2, "dora": "...", ... },
  "chosen":        { "action": "打7m", "loss_pt": -82.3, "rank_in_candidates": 4 },
  "epsilon_best":  { "action": "リーチ5p", "value": 0.42 },
  "top_candidates":[ { "action": "...", "value": 0.42 } ],
  "analysis": {
    "why_chosen_was_bad": "自然言語解説",
    "why_best_is_right":  "自然言語解説",
    "applicable_theory":  [ "リーチ判断の3要素", "終盤の押し引き" ],
    "kb_references":      [ "yabejp/tactics/riichi.md#section-3" ]
  },
  "agent_meta": { "model": "gpt-4o", "turns": 4, "tokens_in": 12000, "tokens_out": 1800 }
}
```

- `deploy/vm/scripts/deep.sh`: 引数 uuid、deep 実行 → GCS push → Discord thread に整形して post
- `deploy/vm/scripts/deep-reasoning.sh`: 同、reasoning モデル（o1 系）で再解析

### Phase 7: muse CLI + usage doc

- `mlc/cli.py` にサブコマンド追加: `status` / `list [--since D]` / `view {uuid}` / `deep {uuid}` / `deep-reasoning {uuid}` / `fetch-now` / `backfill --from D --limit N`
- 各コマンドは内部で `gcloud compute ssh --command="bash /opt/mlc/scripts/{action}.sh {args}"` を呼ぶだけ
- `docs/MLC_USAGE.md` にセクション 1（Discord の読み方）と 2（コマンド早見表）を記述

### Phase 8: 本番化

- muse の cron に `mlc run-daily` を登録
- 1 日分の smoke test
- 失敗時のロールバック手順を MLC_USAGE.md に追記

### Phase 9+: 品質向上（継続）

- lite 層にルールベースのタグと短文 narrative を追加
- KB 対象を yabejp 以外に拡大
- Agent のプロンプト / tool surface を iteration
- amae-koromo スタッツ API をレポートに統合（当日成績 vs 玉の間平均など）
- 東風戦対応（Epsilon upstream に variant 追加が入ったら合流）
- BigQuery への昇格判断
- **週次バッチの導入**: `deploy/vm/distribution.py` を既存の 1 対局単位パイプラインとは別系で週 1 回起動し、直近 N 試合の loss 分布グラフを Discord に投稿する。現状は単体 CLI として実装済み（`--limit 10 --post`）で、組み込みは週次バッチ導入時に行う。将来的に他の集計系（局収支、放銃率などの俯瞰指標）も同じバッチに乗せる想定。

## コストモデル（月額、推定）

| 項目 | 月額 |
| --- | --- |
| GCS ストレージ（~1 GB）| ~$0.03 |
| GCP Compute Engine spot e2-standard-2（~5 hr/日 稼働）| ~$4 |
| Persistent disk（30 GB）| ~$1.3 |
| BigQuery | $0（未使用）|
| OpenAI GPT-4o API（1日 5 対局 × 乖離判断 3 件 × deep、自動プロンプトキャッシュ有効）| ~$40〜70 |
| Secret Manager | ~$0.1 |
| 合計 | **~$45〜75/月** |

日次対局数が東南戦に絞ったことで減る（半荘は東風より所要時間が長いため 1 日あたりの対局数が下がる）ため、OpenAI 分の見積もりも下がる。初期 backfill（新規東南戦 20 対局 lite のみ）: ~$0.3 の one-shot。reasoning モデル手動再解析はコマンド 1 回あたり ~$1〜3 を上乗せ。

## User が各環境で手配するもの

| 環境 | 準備 |
| --- | --- |
| GCP | プロジェクト作成・課金有効化・Secret Manager に `openai-api-key`、`discord-webhook-url`、`epsilon-reviewer-owner-key` を投入 |
| muse | GCP SA JSON key と Discord webhook URL を `secrets/`（gitignored）に手動配置 |
| このターミナル（dev）| `gcloud auth application-default login`、Maven settings.xml に GitHub PAT（Epsilon ソースビルド時のみ）|

## 残リスク / 検証が必要な項目

- 1 対局（半荘）の Epsilon 解析時間 → 東風より局数が倍なので倍を想定、日次バッチが時間内に収まるか
- yabejp の robots.txt 確認とクロール頻度
- Discord の 2000 字制限 → deep narrative が長くなるケースの thread 分割戦略
- OpenAI GPT-4o の実コスト（自動プロンプトキャッシュの効き具合、ターン数の分布）
- 1500 pt / 3 件という乖離判断の閾値と件数が多すぎないか少なすぎないか、実データで要調整
- amae-koromo listing の CAPTCHA 要求に対する muse 側の運用（key 入手 or majsoul fallback）

## 変更履歴

- 2026-12-12: 初版。grilling セッション（2026-12-12）での合意に基づく。
- 2026-12-12: LLM プロバイダを Anthropic から OpenAI に変更。
- 2026-12-16: スコープを 4 人段位戦 半荘（東南）のみに限定。既存の東風戦コーパス（主に銀の間）は分析対象から外す。Phase を再編（Phase 1b: mode フィルタを追加、Phase 2 を 2a/2b に分割、lite の中身を「乖離判断の抽出」に再定義）。乖離判断の閾値（loss\_pt >= 1500、1 半荘あたり 3 件）を初期値として明記。コスト見積もりを $75〜105/月 から $45〜75/月 に下方修正（東南戦絞り込みで日次対局数が減るため）。

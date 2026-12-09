# majsoul-log-collector 詳細設計書

Dec 8, 2026 · @tatsuya.ikeda

## 概要

本システムは、雀魂の自分の対局を毎日自動で集め、Epsilon-Prism で一手ずつ解析し、「どの種類の判断を、どの局面で誤りやすいか」を集計して日次レポートにする。実行場所は muse、起動は1日1回、費用はゼロとする。

### スコープ

| 区分 | 内容 |
| --- | --- |
| やる | 対象プレイヤーの段位戦（金の間以上、四麻）の牌譜を毎日取得する |
| やる | Epsilon AI レビュアーで、対象プレイヤーの全判断を解析する |
| やる | 判断の種類×局面ごとの損失を集計し、ラス率への影響を推定する |
| やる | 日次レポートを作り、任意で通知する |
| やる | 一覧に載らない対局を、手動で取り込めるようにする（既存の inbox/ を使う） |
| やらない | 対局中のリアルタイム支援（雀魂の規約と Epsilon 作者の利用条件に反する） |
| やらない | AIモデルの学習や調整（評価基準は天鳳十段ptのまま使う） |
| やらない | 銅・銀の間、友人戦、大会戦の自動収集（一覧を取る手段が無い） |
| やらない | 三人麻雀（Epsilon のレビュアーは雀魂の三麻を読めない） |

### 用語

| 用語 | 意味 |
| --- | --- |
| 牌譜 / uuid | 雀魂の1半荘の記録と、その識別子（game\_uuid） |
| 判断 | Epsilon の結果文書の DecisionStep。1つの席が候補から1つの手を選ぶ場面 |
| 損失（loss） | 選んだ手と最善手との価値の差。Epsilon の結果文書に入っている値 |
| 天鳳pt換算損失 | 損失×135。天鳳十段の段位ptに直した値（7章） |
| amae-koromo | 雀魂牌譜屋。段位戦の対局一覧を公開APIで返すサイト |
| レビュアー | Epsilon AI レビュアーのバックエンド（Java の HTTP サーバー） |

## 前提と制約

muse は常時稼働する Linux サーバーで、Docker と systemd が使えるものとして設計する。muse の仕様はまだ確認していないので、違っていれば 3・6・8 章を直す。

| 項目 | 前提 | 状態 |
| --- | --- | --- |
| 実行環境 | muse（常時稼働の Linux、Docker と systemd が使える） | 未確認 |
| CPU | x86\_64。aarch64 の場合は、Epsilon が使う PyTorch のネイティブライブラリが動くかを P0 で確かめる | 未確認 |
| GPU | 使わない。Prism は約194万パラメータと小さく、レビュアーの設定例も CPU 推論になっている | 設計判断 |
| ネットワーク | 外向きの HTTPS / WSS が通る（amae-koromo、雀魂のゲートウェイ、GitHub Releases） | 未確認 |
| 費用 | 有料のサービスやAPIは使わない | 要件 |
| 対象 | プレイヤー1人、四麻、段位戦の金の間以上 | 要件 |
| 件数 | 1回の実行で最大100件を取得（既存の limit\_per\_run） | 既存設定 |

外部に頼る部分には、次の制約がある。

- 雀魂の牌譜を取るAPIは非公式で、WebSocket で oauth2Login と fetchGameRecord を呼ぶ。ゲーム側の更新で動かなくなることがある。
- 対局一覧は amae-koromo の公開APIから取る。載るのは金の間・玉の間・王座の間の段位戦だけである。
- Epsilon は GPLv3 で公開されている。作者は、オンライン対局での不正や賭博に使わないよう求めている。本システムは対局後の解析だけを行う。
- Epsilon の評価基準は天鳳十段の段位pt（+90 / +45 / 0 / −135）で固定されている。雀魂の段位ptとの差は、7章のラス率の見方で補う。

## システム構成

システムは2つのプロセスでできている。1日1回起動する Python の日次パイプラインと、常駐する Epsilon AI レビュアー（Java、HTTP API）である。データは muse のローカルディスク上の SQLite とファイルに置き、外へ出るのは対局一覧と牌譜の取得、任意の通知だけにする。

&#91;embedded content: システム構成 · muse 内の4要素と外部3つ\]

太枠のパイプラインが全ての段を順に進め、レビュアーには localhost の HTTP で解析だけを頼む。点線の外へ出る通信は右の3つだけである。

| コンポーネント | 実装 | 役割 |
| --- | --- | --- |
| 日次パイプライン（mlc） | Python 3.12 | 一覧取得からレポートまでの各段を順に実行する。systemd timer で起動する |
| 一覧取得（listing） | Python、amae-koromo の公開API | 対象プレイヤーの対局一覧（uuid・席・順位）を取る |
| 牌譜取得（fetch） | Python（使うライブラリは P0 で決める） | 雀魂の WebSocket API から牌譜のバイナリを取る |
| レビュアー | Java 21、epsilon-reviewer-1.0-SNAPSHOT-all.jar serve | 牌譜を読み込んで解析し、結果文書（format 7）を返す |
| 展開（analyze） | Python | 結果文書を局面に戻し、自分の判断を1行ずつの表にする |
| ラス率推定（lastplace） | Python | 局の前後の点数から、最終順位の確率を推定する |
| レポート（report） | Python | 集計して Markdown と JSON を書き、任意で通知する |
| 保存先（store） | SQLite とファイル | 対局ごとの処理状態、解析結果、集計の元データ |

リポジトリには Epsilon のコードを含めない。レビュアーの JAR とモデルは muse 上で別にビルド・配置し、HTTP だけでつなぐ。

## コンポーネント詳細設計

各コンポーネントは games 表の status を見て、自分の担当の対局だけを処理する。入出力はすべてファイルか SQLite を通し、コンポーネント同士を直接呼ばない。

### 一覧取得（listing）

amae-koromo の公開APIから、対象プレイヤーの対局一覧を取る。ログインは要らない。

- 要求: `GET {mirror}/api/v2/pl4/player_records/{account_id}/{end_ms}/{start_ms}?limit={n}&mode=16,12,9,15,11,8&descending=true`
- mirror は `https://5-data.amae-koromo.com/` と `https://1.data.amae-koromo.com/`〜`4.data` を順に試す。タイムアウトは15秒。
- 取得範囲は、前回までに取れた最新の startTime の3日前から現在まで。重なりは uuid で除く。
- mode の番号は 16 王座南、12 玉南、9 金南、15 王座東、11 玉東、8 金東。対象は config で絞れる。
- 応答は配列で、各要素が uuid・modeId・startTime・endTime・players を持つ。players の各要素は accountId・nickname・level・score を持つ。
- players の並びを席順（起家が0）として扱い、自分の席と順位を決める。順位は score の降順で、同点は席の若い方を上にする。この並びの意味は P0 で実データと突き合わせる。
- 出力: games に status=listed で upsert する。

### 牌譜取得（fetch）

雀魂の WebSocket API で牌譜を取り、Epsilon がそのまま読める形で保存する。

1. 牌譜取得専用のサブアカウントのアクセストークン（ブラウザーで GameMgr.Inst.access\_token として見える値）で oauth2Login する。
2. fetchGameRecord に game\_uuid を渡し、ResGameRecord（head・data・data\_url）を受け取る。
3. data が空で data\_url があれば、そのURLをHTTPで取って data に入れる（古い牌譜で起きる）。
4. ResGameRecord のバイト列を lq.Wrapper（name は `.lq.ResGameRecord`）で包み、`data/raw/{uuid}.bin` に書く。Epsilon の MajSoulProto はこの形を直接読むので、天鳳形式への変換は要らない。
5. games を status=fetched にする。

- 間隔は1件ごとに3秒あけ、1回の実行で最大100件とする。
- ログインに失敗したら、この段を止めて「トークンの更新が必要」と通知する。
- 牌譜が無いと返ったら dead にする。通信エラーは次回に回す。
- ライブラリは P0 で次の2案から選ぶ。A案: Python の mahjong\_soul\_api（tensoul-py が使っている）。B案: Node の tensoul の client を子プロセスで呼ぶ。

### レビュアーとの連携（epsilon）

レビュアーは常駐させ、パイプラインは HTTP API で1件ずつ解析を頼む。

- 起動: `java -jar epsilon-reviewer-1.0-SNAPSHOT-all.jar serve --host 127.0.0.1 --port 8080 --origin http://127.0.0.1:8080 --models models.local.json --data-dir /srv/mlc/reviewer-data`
- models.local.json には Prism を1件だけ書く。variant は TENHOU\_4P、device は cpu、checkpoint は muse 上のモデルのパスとする。
- オーナー: 全ての要求に Cookie `epsilon_reviewer_owner=<43文字>` を付ける。値は32バイトの乱数を base64url（パディング無し）にしたもので、secrets に固定で置く。これで解析結果がすべて同じオーナーのものになる。

| 順 | 要求 | 応答で使う値 |
| --- | --- | --- |
| 1 | GET /api/models | モデルが使えるか（起動時の確認） |
| 2 | POST /api/records（本文は .bin のバイト列） | recordId、record.names、record.finalScores |
| 3 | POST /api/analyses {recordId, modelId, revision} | jobId |
| 4 | GET /api/jobs/{jobId} を2秒ごと | status、resultId |
| 5 | GET /api/results/{resultId}/download | 結果文書（data/results/{uuid}.json.gz に保存） |

- recordId は30分で切れるので、読み込んだらすぐ解析を始める。
- 解析は同時に1件だけ流す。1件の上限は15分とし、超えたら POST /api/jobs/{jobId}/cancel で止める。
- record.names に自分のニックネームが無ければ、席が決まらないので dead にする。

### 結果の展開（analyze）

結果文書を局面に戻し、自分の判断を1行ずつ decisions 表に入れる。

- format が 7 でなければエラーにする。
- 局ごとに start の局面から始め、各手順の delta（players の差分、Splice で表した手牌・河・副露、dora、honba、kyotaku、remaining、activeSeat）を当てて局面を進める。
- seat が自分で chosen がある判断だけを取り出す。損失は candidates\[chosen\] の値、最善手は candidates\[0\] とする。
- 手の種類は行動IDから決める。0〜73 打牌、74〜154 チー、155〜191 ポン、192〜225 大明槓、226〜259 暗槓、260〜293 加槓、294〜367 立直打牌、368 ツモ、369 ロン、370 見送り、371 九種九牌。
- 判断の種類は候補の中身で決め、次の順で最初に当たるものにする。

| 判断の種類 | 候補に含まれる手 |
| --- | --- |
| 和了 | ツモかロン（見逃しの判断も含む） |
| 立直 | 立直打牌 |
| 鳴き | チー・ポン・大明槓と見送り |
| 槓 | 暗槓か加槓 |
| 九種九牌 | 九種九牌 |
| 打牌 | 上のどれも無い |

- 判断ごとに局面の情報を付ける。場（東・南）と局、本場、親か、残りツモ数、巡目、自分の点と順位、上下との点差、他家の立直の数、自分の立直と副露の数、オーラスか。
- 局ごとに、局の前と後の点数、結果（和了・流局）、和了した席と放銃した席を rounds 表に入れる。

### ラス率推定（lastplace）

局の前と後で、自分が最終的に4着になる確率を推定する。v1 はモデルを使わない簡単な方法にする。

- 各席の最終点を、今の点を平均とする正規分布とみなす。分散は「1局あたりの点数移動の分散 × 残り局数」とする。
- 1局あたりの分散は、貯めた牌譜の局ごとの点数移動から求める。データが少ないうちは全席分を使う。
- 乱数の種を固定したモンテカルロで、順位ごとの確率を出す。同点は起家に近い席を上にする。
- 残り局数は南4局で終わる前提で数える。西入は考えない。
- v2 では Epsilon の GRP（局末の卓から最終順位の確率を出すモデル）に替えることを検討する。Java から呼ぶ部品が要るため v1 には入れない。

### レポート（report）

集計して Markdown と JSON を書き、任意で通知する。集計の中身は 7 章で決める。

- 出力: `reports/daily/YYYY-MM-DD.md`、同じ名前の `.json`、`reports/latest.md`
- 損失の大きい判断には、レビュアーの共有リンク（GET /api/results/{resultId}/share）を付ける。リンクは、レビュアーを LAN や VPN に出して --origin を設定した場合だけ外から開ける。
- 通知は Discord か Slack の Webhook に5行程度の要約を送る。URL が設定されていなければ送らない。

### 手動取り込み（import-inbox）

既存の `scripts/collect.py` の考え方（uuid で重複を除く）を引き継ぎ、一覧に載らない対局を取り込めるようにする。

- inbox/ に置いた .bin、雀魂の JSON（head と records）、mjai を受け付ける。どれもレビュアーが読める形式である。
- uuid を取り出して games に status=fetched（source=inbox）で入れ、後は同じ流れで解析する。
- 既存の `data/games.jsonl` は、初回だけ games 表へ移す。

## データ設計

処理の状態と集計の元データは SQLite の1ファイル（mlc.sqlite3）に、牌譜と結果文書はファイルに置く。データは muse の `/srv/mlc` 以下に集め、リポジトリには入れない（9章）。

### ディレクトリ構成

```text
/srv/mlc/                      muse 上のデータの置き場（config で変えられる）
  config.json                  設定（8章）
  secrets/                     権限 600
    majsoul.token              サブアカウントのアクセストークン
    reviewer_owner.key         レビュアーのオーナー Cookie の値
    webhook_url                通知先（任意）
  data/
    mlc.sqlite3                状態と集計の元データ
    raw/{uuid}.bin             牌譜（lq.Wrapper で包んだ ResGameRecord）
    results/{uuid}.json.gz     Epsilon の結果文書（format 7）
  reviewer-data/               レビュアーの保存先（--data-dir）
  models/                      Epsilon-Prism のモデル
  reports/daily/               日次レポート（.md と .json）
  logs/                        パイプラインのログ（JSON Lines）

majsoul-log-collector/         リポジトリ
  mlc/                         Python パッケージ
    cli.py config.py store.py listing.py fetch.py
    epsilon.py analyze.py lastplace.py report.py
  scripts/collect.py           既存。import-inbox に置き換える
  deploy/                      Dockerfile、compose、systemd の unit
  tests/fixtures/              一覧・牌譜・結果文書の見本
```

### テーブル

```sql
CREATE TABLE games (
  uuid          TEXT PRIMARY KEY,
  source        TEXT NOT NULL,             -- 'amae' | 'inbox'
  mode_id       INTEGER,                   -- 16 王座南、12 玉南 など
  start_time    INTEGER,                   -- UNIX 秒
  end_time      INTEGER,
  players       TEXT,                      -- JSON: 一覧の players
  my_seat       INTEGER,
  my_nickname   TEXT,
  my_rank       INTEGER,                   -- 1..4
  final_scores  TEXT,                      -- JSON: 席順の最終点
  status        TEXT NOT NULL,             -- listed|fetched|analyzed|extracted|done|dead
  attempts      INTEGER NOT NULL DEFAULT 0,
  last_error    TEXT,
  updated_at    INTEGER NOT NULL
);
CREATE INDEX games_status ON games(status);

CREATE TABLE analyses (
  uuid          TEXT PRIMARY KEY REFERENCES games(uuid),
  result_id     TEXT NOT NULL,
  model_id      TEXT NOT NULL,
  revision      TEXT NOT NULL,
  temperature   REAL,
  result_path   TEXT NOT NULL,
  created_at    INTEGER NOT NULL
);

CREATE TABLE rounds (
  uuid          TEXT NOT NULL REFERENCES games(uuid),
  round_index   INTEGER NOT NULL,          -- 場風×4 + 局−1。0 が東1局
  honba         INTEGER NOT NULL,
  dealer        INTEGER NOT NULL,
  scores_before TEXT NOT NULL,             -- JSON
  scores_after  TEXT NOT NULL,             -- JSON
  outcome       TEXT,                      -- 'hora' | 'ryukyoku'
  winner        INTEGER,
  loser         INTEGER,                   -- ツモなら winner と同じ
  p_last_before REAL,
  p_last_after  REAL,
  PRIMARY KEY (uuid, round_index, honba)
);

CREATE TABLE decisions (
  uuid          TEXT NOT NULL REFERENCES games(uuid),
  round_index   INTEGER NOT NULL,
  honba         INTEGER NOT NULL,
  step_index    INTEGER NOT NULL,          -- 局の steps の位置
  category      TEXT NOT NULL,             -- 和了|立直|鳴き|槓|九種九牌|打牌
  chosen_action INTEGER NOT NULL,
  best_action   INTEGER NOT NULL,
  n_candidates  INTEGER NOT NULL,
  loss          REAL NOT NULL,
  loss_pt       REAL NOT NULL,             -- loss × 135
  is_best       INTEGER NOT NULL,          -- chosen = 0 なら 1
  remaining     INTEGER,
  junme         INTEGER,
  my_score      INTEGER,
  my_rank       INTEGER,
  gap_up        INTEGER,                   -- 1つ上の席との点差（トップなら NULL）
  gap_down      INTEGER,                   -- 1つ下の席との点差（ラスなら NULL）
  is_dealer     INTEGER,
  is_orasu      INTEGER,
  others_riichi INTEGER,
  my_riichi     INTEGER,
  my_melds      INTEGER,
  PRIMARY KEY (uuid, round_index, honba, step_index)
);
CREATE INDEX decisions_category ON decisions(category);

CREATE TABLE runs (
  run_id        INTEGER PRIMARY KEY,
  started_at    INTEGER NOT NULL,
  finished_at   INTEGER,
  status        TEXT,                      -- ok | partial | failed
  counts        TEXT,                      -- JSON: 段ごとの件数
  error         TEXT
);
```

### ファイル形式

| ファイル | 形式 | 書く側 | 読む側 |
| --- | --- | --- | --- |
| raw/{uuid}.bin | lq.Wrapper（name=.lq.ResGameRecord、data=ResGameRecord） | fetch | レビュアー |
| results/{uuid}.json.gz | ResultDocument（format 7）の gzip | epsilon | analyze |
| reports/daily/\*.json | 集計値（7章の表と同じ項目） | report | 通知、他のツール |
| logs/\*.jsonl | 1行1イベント（時刻・段・uuid・結果・所要時間） | 全段 | 運用 |

## 日次バッチ処理フロー

毎日 06:12 JST に systemd timer が `mlc run-daily` を1回起動し、段を順に実行する。各段は games.status を見て未処理の対局だけを扱うので、途中で落ちても、もう一度走らせれば続きから進む。

&#91;embedded content: 対局の状態遷移 · 5つの状態と dead\]

通常は listed から done まで1回の実行で進む。失敗した対局は次の実行でやり直し、3回失敗すると dead になって、mlc retry で戻すまで止まる。

1. ロックを取る（`data/.lock` を flock）。取れなければ、前の実行が残っているので何もせず終わる。runs に1行作る。
2. 確認: レビュアーが GET /api/models に応えるか、設定したモデルがあるか、ディスクに 1GB 以上の空きがあるか。
3. listing: 一覧を取り、新しい対局を listed で入れる。
4. import-inbox: inbox/ にファイルがあれば fetched で入れる。
5. fetch: listed を古い順に最大 limit\_per\_run 件取り、fetched にする。
6. analyze: fetched を1件ずつレビュアーに渡し、analyzed にする。
7. extract: analyzed の結果文書を展開し、rounds と decisions に入れ、ラス率を付けて extracted にする。
8. report: 集計してレポートを書き、extracted を done にして、通知する。
9. runs を閉じ、ロックを放す。終了コードは正常 0、一部失敗 2、全体の失敗 1。

### 失敗の扱い

| 段 | 起きること | 動作 |
| --- | --- | --- |
| 確認 | レビュアーが応えない | analyze より前の段だけ実行し、通知する |
| listing | amae-koromo が全 mirror で応えない | 一覧は飛ばし、残りの段は続ける |
| fetch | ログイン失敗 | fetch を止め、「トークン更新が必要」と通知する |
| fetch | 牌譜が無い | その対局を dead にする |
| fetch / analyze | 通信エラー、タイムアウト | attempts を増やし、次回に回す |
| analyze | 解析が failed、席が決まらない | dead にする |
| extract | 結果文書が読めない（format 違いなど） | dead にし、通知する |

- attempts が3に達した対局は dead にし、レポートの「処理できなかった対局」に載せる。
- dead は `mlc retry --uuid` か `mlc retry --all-dead` で listed に戻せる。

### 冪等性

- games は uuid で upsert する。一覧を何度取っても重複しない。
- ファイルは一時ファイルに書いてから名前を変える。途中で落ちても、壊れたファイルは残らない。
- extract は、その uuid の rounds と decisions を消してから入れ直す。これを1つのトランザクションで行う。
- モデルを更新したときは `mlc reanalyze --since YYYY-MM-DD` で analyzed 以降の対局を fetched に戻し、新しい revision で解析し直す。

## 分析ロジック

弱点は「1半荘あたり何ptを失っているか」で測る。判断の種類と局面の切り口を掛け合わせたセルごとに損失を足し、大きい順に並べる。回数が多く小さな損を重ねるセルも、回数は少ないが1回の損が大きいセルも、同じ物差しで比べられる。

### 損失の定義

Epsilon の結果文書に temperature があるとき、候補の値は最善手との価値の差（損失）である。Prism の価値は順位の効用 \[2/3, 1/3, 0, −1\] で測られ、Epsilon はこれを135倍して天鳳十段の段位ptに直している。そこで本システムも同じ換算を使う。損失の単位が本当にこの効用かどうかは、P0 で実データを見て確かめる。

```latex
\mathrm{loss\_pt}(d) = 135 \times \mathrm{loss}(d)
\qquad
C_c = \frac{1}{G} \sum_{d \in c} \mathrm{loss\_pt}(d)
```

C\_c はセル c の1半荘あたりの損失、G は集計期間の半荘数である。

### 集計の切り口

| 切り口 | 区分 |
| --- | --- |
| 判断の種類 | 和了、立直、鳴き、槓、九種九牌、打牌（4章） |
| 場 | 東場、南場（オーラス以外）、オーラス |
| 立場 | 親、子 |
| その時の順位 | 1位、2位、3位、4位 |
| 巡目 | 序盤（1〜6）、中盤（7〜12）、終盤（13〜） |
| 他家の立直 | なし、あり |
| 自分の状態 | 門前、副露、立直済み |

各セルについて、回数、最善手との一致率（is\_best の割合）、平均の loss\_pt、C\_c を出す。

### 弱点の選び方

- 「判断の種類 × 切り口を1つ」のセルを C\_c の大きい順に並べ、上位5つを弱点とする。
- 回数が min\_samples（初期値30）に満たないセルは「参考」として分け、弱点には入れない。
- そのセルの代表例として、loss\_pt が大きい判断を3つリンク付きで示す。
- 悪手のしきい値（bad\_move\_pt）は config で持つ。初期値は P0 で loss\_pt の分布を見て決める。

### ラス回避の見方

Epsilon の損失は、天鳳十段の重いラス（−135）をすでに含んでいる。その上で、雀魂の段位ptで見たときにどの局が痛かったかを、次の3つで補う。

- 局ごとに ΔP = p\_last\_after − p\_last\_before を出し、ラス率を大きく上げた局を並べる。その局の自分の判断を loss\_pt の大きい順に示す。
- 南場で、自分が3位以下か、4位との差が close\_gap（初期値 8,000点）以内の判断を「ラス争い」として切り出し、それ以外と平均損失を比べる。
- 雀魂の段位ptの期待値を、順位の確率と config の順位点から求める。例えば王座の間の南★☆☆なら +135 / +65 / −5 / −225 を使う。

```latex
E[\mathrm{pt}] = \sum_{r=1}^{4} P(r)\, \mathrm{pt}_r + \frac{S - S_0}{1000}
```

S は終局時の持ち点、S\_0 は初期の持ち点である。

### 日次レポートの中身

1. 今日の対局: 対局ごとの順位、loss\_pt の合計、損失の大きい判断3つ
2. 直近100半荘の判断の種類ごとの表: 回数、一致率、平均 loss\_pt、C\_c
3. 弱点の上位5つと、それぞれの代表例
4. ラス回避: ΔP の大きい局、ラス争いとそれ以外の比較
5. 1半荘あたりの損失の週ごとの推移
6. 処理できなかった対局（dead）と理由

## 設定・運用・監視

設定は config.json に、秘密の値は secrets/ のファイルに分ける。実行は Docker Compose でまとめ、常駐のレビュアーと、systemd timer から起動するパイプラインの2サービスにする。

### 設定ファイル

既存の config.example.json を次の形に広げる。player\_id は、amae-koromo の URL に出る数字の ID（account\_id）とする。

```json
{
  "data_root": "/srv/mlc",
  "player": { "account_id": 0, "modes": [16, 12, 9, 15, 11, 8] },
  "listing": { "overlap_days": 3 },
  "fetch": {
    "limit_per_run": 100,
    "interval_sec": 3,
    "gateway": "wss://...",
    "token_file": "secrets/majsoul.token"
  },
  "reviewer": {
    "base_url": "http://127.0.0.1:8080",
    "owner_key_file": "secrets/reviewer_owner.key",
    "model_id": "epsilon-prism",
    "revision": "",
    "job_timeout_sec": 900
  },
  "analysis": {
    "window_games": 100,
    "min_samples": 30,
    "bad_move_pt": null,
    "close_gap": 8000,
    "rank_points": [135, 65, -5, -225],
    "start_score": 25000
  },
  "report": { "webhook_url_file": "secrets/webhook_url" },
  "max_attempts": 3
}
```

### コマンド

| コマンド | 動き |
| --- | --- |
| mlc run-daily | 6章の段を全て順に実行する。timer が呼ぶ |
| mlc list / fetch / analyze / extract / report | 1つの段だけ実行する |
| mlc import-inbox | inbox/ のファイルを取り込む |
| mlc retry --uuid X / --all-dead | dead を listed に戻す |
| mlc reanalyze --since YYYY-MM-DD | 指定日以降の対局を解析し直す |
| mlc status | 状態ごとの件数と、直近の runs を表示する |

全てのコマンドに `--dry-run`（外部への書き込みと通知をしない）と `--limit N` を付けられるようにする。

### 配置

- `deploy/docker-compose.yml`: reviewer（JDK 21、restart: unless-stopped、127.0.0.1:8080）と pipeline（Python 3.12、必要なときだけ run）。どちらも /srv/mlc をマウントする。
- `deploy/systemd/mlc-daily.timer` と `mlc-daily.service`: 毎日 06:12 JST に `docker compose run --rm pipeline mlc run-daily` を実行する。Persistent=true で、止まっていた日の分は起動後に取り戻す。
- レビュアーの JAR は Epsilon のリポジトリをタグで固定して `./mvnw -pl epsilon-reviewer/backend -am -DskipTests package` で作る。モデルは GitHub Releases から取り、models.local.json に sha256 を書く。

### ログと監視

- ログは `logs/pipeline-YYYY-MM-DD.jsonl` に JSON Lines で書き、30日で消す。
- 通知するのは、終了コードが 0 以外のとき、トークン更新が必要なとき、レビュアーが応えないとき、dead が増えたとき。
- 「2日続けて新しい対局が0件」も通知する。一覧の取得が静かに壊れたときに気付くためである。

### 運用の手順

- トークンの更新: ブラウザーでサブアカウントにログインし、コンソールで GameMgr.Inst.access\_token を読んで secrets/majsoul.token に書く。次の実行で fetch が再開する。
- モデルの更新: 新しいモデルを models/ に置き、models.local.json と config の revision を書き換えてレビュアーを再起動する。過去分を揃えるなら reanalyze を走らせる。
- 雀魂の更新で fetch が壊れたとき: 使っているライブラリの更新を待つか、protobuf の定義を更新する。その間も listed は貯まり続けるので、直ったら自動で追いつく。
- バックアップ: /srv/mlc/data を日次でスナップショットする。SQLite は `.backup` で写す。

## セキュリティと規約面の配慮

接続には本アカウントを使い（2026-12-09 ユーザー確定。当初想定のサブアカウント専用は採らない）、牌譜（.bin）は公開リポジトリに入れてよい（2026-12-09 ルール改定、理由は下表）。解析結果は公開リポジトリに入れない。

| 対象 | 方針 |
| --- | --- |
| 雀魂のアカウント | 本アカウントを使う（2026-12-09 ユーザー確定、P0 指示書のサブアカウント限定を上書き）。停止リスクへの備えは、取得間隔を長く取る（現在60秒）・1ログイン最大100件・規制の兆候が出たら即停止して報告する、で担保する |
| アクセストークン | secrets/ に権限 600 で置き、ログには出さない。リポジトリの .gitignore にはすでに \*.token がある |
| 牌譜（.bin） | 公開リポジトリに commit してよい（2026-12-09 改定）。当初の「入れない」は、(1) .bin が雀魂を経由せず生成できる、(2) サイズが大きい、という想定に基づいていた。実際は取得に雀魂への接続（自分の資格）が必須で、サイズも1件約50KB（gzip 約15KB）と小さいため、公開 repo に入れる。解析結果は従来どおり公開 repo に入れず、ローカル（または将来の非公開 repo）に置く |
| レビュアー | 127.0.0.1 だけで待ち受ける。LAN や VPN に出すときは --origin を設定し、オーナーの Cookie の値を秘密にする |
| アクセスの頻度 | 実行は1日1回。牌譜は3秒に1件、1回に最大100件。amae-koromo は1回の実行で数回の要求に留める |
| 使い方の範囲 | 対局が終わった牌譜の解析だけ。対局中の画面や通信には触れない |
| Epsilon | コードを本リポジトリに含めず、別プロセスとして HTTP で使う |

非公式APIを使う以上、サブアカウントが利用停止になる可能性はゼロにはできない。以前の変換サービス tensoul のサーバーは雀魂側に遮断された経緯がある。そのため、本アカウントとは切り離しておく。

## テスト計画と実装ステップ

最初に P0 で外部との接続を3つ確かめ、それから収集・解析・集計の順に作る。3つとは、サブアカウントでの牌譜取得、Epsilon が .bin を読めること、損失の単位である。どれかが通らなければ、4章の設計を直してから先へ進む。

### 実装の順番

| フェーズ | 作るもの | 完了の条件 |
| --- | --- | --- |
| P0 確認 | 使い捨ての検証スクリプト | muse から fetchGameRecord で1件取れる。その .bin をレビュアーが解析できる。1半荘の解析時間と損失の分布を記録し、取得ライブラリを決める |
| P1 収集 | store、listing、fetch、import-inbox | 対象プレイヤーの直近100件が fetched になる。再実行しても件数が増えない |
| P2 解析 | レビュアーの配置、epsilon、analyze | 100件が extracted になり、decisions に自分の判断が入る |
| P3 集計 | report、通知 | 日次レポートの1〜3と5と6が出る |
| P4 ラス率 | lastplace、レポートの4 | 局ごとの ΔP が入り、ラス回避の節が出る |
| P5 運用 | Docker Compose、systemd、監視、手順書 | timer で7日連続で動き、障害のときに通知が届く |

### テスト

| 対象 | 確かめること | 方法 |
| --- | --- | --- |
| listing | 応答から席と順位を正しく決める。同点の並べ方も含む | 保存した応答の見本での単体テスト |
| fetch | lq.Wrapper の組み立てが正しい。data\_url の場合も扱える | 組み立てた .bin をレビュアーの POST /api/records が受け付けるか |
| analyze | 行動ID 0〜371 が全て正しい種類になる | 全IDを回す単体テスト |
| analyze | delta を当てた局面が破綻しない | 局末の点数が、次の局の start の点数と一致するか |
| lastplace | 確率の計算が妥当 | 4人同点・残り0局など、答えが分かるケース。乱数の種を固定 |
| report | 集計が変わらない | 見本の decisions から作ったレポートとの差分 |
| 全体 | 途中で止めても続きから進む | `mlc run-daily --limit 2` を各段の後で止めて再実行する |

外部（amae-koromo、雀魂、レビュアー）につなぐテストは、通常のテストと分けて手動で走らせる。

## 未決事項

次の9点が決まれば P0 に入れる。上の5つは利用者が決めること、下の4つは P0 で確かめることである。

- [ ] muse の OS、CPU アーキテクチャ、Docker と systemd の有無
- [ ] 対象プレイヤーの account\_id と、主に打つ部屋・段位（rank\_points に使う）
- [ ] 牌譜取得用サブアカウントの用意と、接続するサーバー（日本か EN か）
- [ ] 解析データを git で持つか。持つなら非公開の別リポジトリにする
- [ ] レポートの受け取り方（ファイルだけ、Discord、Slack）と、共有リンクを外から開くか
- [ ] 牌譜取得のライブラリ（A案 mahjong\_soul\_api か B案 tensoul）
- [ ] amae-koromo の players の並びが席順かどうか
- [ ] 損失の単位が順位の効用かどうか（135倍の換算を使ってよいか）
- [ ] 1半荘の解析時間と、100件が一晩で終わるか

## 参考資料

- [KoutaChan/Epsilon](https://github.com/KoutaChan/Epsilon)（README、epsilon-reviewer、MajSoulProto、RankUtility を参照）
- [麻雀AI Epsilon-Prismの設計について少し解説するよ！](https://qiita.com/KoutaChan/items/859a9df2c26f3c911a45)（Qiita）
- [mjai-reviewer の雀魂向けガイド](https://github.com/Equim-chan/mjai-reviewer/blob/master/mjsoul.adoc)
- [Xerxes-2/mjai-batch-review](https://github.com/Xerxes-2/mjai-batch-review)（amae-koromo で一覧、tensoul で取得する先行例）
- [Equim-chan/tensoul](https://github.com/Equim-chan/tensoul)（oauth2Login、fetchGameRecord、data\_url の扱い）
- [tensoul-py](https://pypi.org/project/tensoul)
- [amae-koromo（雀魂牌譜屋）](https://amae-koromo.sapk.ch/)
- [Game8 雀魂 段位戦のポイント計算](https://game8.jp/jantama/631616)
- [1119-2916/majsoul-log-collector](https://github.com/1119-2916/majsoul-log-collector)（既存の入口と collect.py）

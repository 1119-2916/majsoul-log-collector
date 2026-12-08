# P0 事前確認の結果（2026-12-08、muse 実機で確認）

設計書（docs/DESIGN.md）の「未確認」前提のうち、実機で確かめられたもの。

| 項目 | 設計の前提 | 実機の結果 |
| --- | --- | --- |
| CPU | x86_64 | ✅ x86_64（4コア、RAM 8GB） |
| Python | 3.12 | ✅ Python 3.12.3 |
| systemd | 使える | △ PID 1 は systemd 255。ただしこの VM の定期実行は通常 Muse の cron で行うため、timer の代わりに cron への読み替えが必要 |
| Docker | 使える | ❌ 未インストール（docker コマンド無し）。Compose 前提は崩れる。apt はあるが導入可否は未検証 |
| Java | 21（レビュアー用） | ❌ 未インストール。導入可否は未検証 |
| ディスク | — | ⚠️ 全体 7.5GB と小さい。モデル＋牌譜＋結果文書の置き場は要見積もり |
| データの永続性 | /srv/mlc に集約 | ❌ この VM は入れ替えがあり、永続するのはホーム以下だけ。/srv は消えうるため data_root はホーム配下（例: ~/mlc-data）に変えるべき |
| ネットワーク（amae-koromo） | 公開APIをログイン無しで取得 | ❌ 下記の通りトークン必須に変わっていた |

## amae-koromo 一覧APIの実測（2026-12-08）

設計書 4章の `player_records` エンドポイントを、公開されている実在プレイヤーIDで実測:

- `5-data` / `1.data` / `4.data` の各 mirror が `[x-cap-token-required] CAPTCHA required, please contact SAPikachu to obtain a key if you are crawling the data` を返した（2.data / 3.data は空応答）。
- つまり現在の一覧APIは、クロール用途には SAPikachu 氏から発行されるキー（Cap トークン）が必須。設計書の「ログインは要らない」は正しいが、「キー無しで取れる」は現状では成り立たない。
- 対応の選択肢: (a) SAPikachu 氏にキーを申請する（API 側が案内している正規の経路）、(b) 一覧取得の代替手段を別途設計する。キーが無い間は listing 段は実装しても動かない。

## まだ確かめられていないもの

- サブアカウントのトークンでの fetchGameRecord 取得（トークン未提供のため）
- Epsilon レビュアーが .bin を読めるか、1半荘の解析時間、損失の単位（Java とモデルの配置が前提）
- amae-koromo の players の並びが席順かどうか（一覧が取れていないため）

## 追記（2026-12-08 23:16）: 対象プレイヤーは銀の間

- ユーザー本人の申告により、普段打つのは銀の間。amae-koromo が集計するのは金の間・玉の間・王座の間だけなので、**amae-koromo の一覧ルートは Cap トークンの有無にかかわらず使えない**（プレイヤーページと名前検索で未登録だったこととも一致する）。設計書スコープの「金の間以上」はユーザーの実態と合っていなかった。
- 銀の間を含む自分の対局一覧を取る手段は、雀魂自身の Lobby API `fetchGameRecordList(start, count, type)` のみ（MajsoulPaipuAnalyzer も同じAPIをクライアント経由で使っている）。これはログイン中アカウント本人の一覧を返すので、一覧取得には**本アカウントのセッション（access_token）が必要**で、サブアカウントでは代替できない（サブアカウントで引けるのは自分の対局だけ）。fetchGameRecord（uuid指定の牌譜取得）は従来どおり別アカウントからでも可能。
- よって Step 1 の取得元を amae listing から Majsoul API に切り替える。トークンは secrets/ に 600 で置き、リポジトリには入れない。

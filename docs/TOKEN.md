# ログイントークン（雀魂 WebSocket API 用）

## 現在の使用版の形式（2026-12-09 ユーザー指定）

シークレットは JSON オブジェクトとして `secrets/majsoul.json`（権限600、gitignore済み）にだけ保持する。値は表示・ログ・コミットしない。

```json
{
  "uid": "Data.UserInfo.ID の値",
  "token": "Data.UserInfo.Token の値",
  "device_id": "DeviceID の値",
  "gateway": "wss://jpgsbk.mahjongsoul.com/gateway"
}
```

雛形は `majsoul-secret.example.json`。読み込みと検証は `mlc/auth.py`（`python3 -m mlc.cli auth-check` で有無と妥当性だけ確認できる。値は出ない）。

実際のファイルには上記に加えて、取得時の Head 全体（`source_head`）とその `sign`、および署名用の `salt` も保持している。

## この資格情報の役割（2026-12-09 確定）

- ここに保存する uid / token は、ゲームへ直接ログインするためのトークン**ではない**。そのまま使うと 109 ERR_OAUTH2_EXPIRED になる（旧実装の失敗）。
- 正体は Yostar 側の交換用資格情報で、実行のたびに `POST https://jp-sdk-api.yostarplat.com/user/quick-login`（署名付き）へ投げて、新しい `Data.UserInfo.ID` / `Token` を払い出してもらう。その新トークンで WebSocket の oauth2Auth（type 21）以降を行う。詳細は docs/MAJSOUL_CLIENT.md。
- つまり保存側が長寿命で、実行ごとにセッションが更新される。再取得は不要（Yostar 側で失効した場合を除く）。保存した uid / token は quick-login の応答値で上書きしない。

## （旧方式）ブラウザセッションから access_token を取り出す方法

公式に「発行」する場所はない。自分のブラウザ版雀魂のログインセッションから取り出す。

前提: PC の Chrome でブラウザ版雀魂（https://game.mahjongsoul.com/）に、いつものアカウントでログインしておく。スマホアプリだけでは取り出せない。

## 方法1: コンソール（従来の方法、まずこれを試す）

1. ログインした状態で F12 → Console タブ
2. `GameMgr.Inst.access_token` と入力して Enter
3. 表示された文字列が access_token

注意: 2026年6月の Unity クライアント更新で `GameMgr.Inst` が公開されなくなったという報告があり（未検証）、この方法が今も使えるかは端末で試すまで分からない。エラーになったら方法2へ。

## 方法2: WebSocket の最初のメッセージから拾う

1. F12 → Network タブ → WS で絞り込み
2. ページを再読み込みし、現れた WebSocket 接続を選ぶ → Messages タブ
3. 最初の数件（oauth2Login のリクエスト）に access_token が平文で入っている
4. 日本サーバーのメール認証（oauth type 7）の場合、トークンが「長い16進数」と「小さい10進数」の2つに分かれて届くことがある。その場合は2つを `-` でつないだ文字列がトークンになる（amae-koromo-scripts の Issue #2 の手順）

## 取り扱い

- トークンはログイン資格そのもの。他人に見せない、公開リポジトリに置かない。
- muse へ渡すときはチャットに直接貼らず、安全な入力欄（Secure Vault）経由にする。
- 保存先はこのリポジトリの `secrets/majsoul.json`（権限600、gitignore済み）。
- 使えなくなったら（Yostar 側で失効したら）同じ手順で取り直す。

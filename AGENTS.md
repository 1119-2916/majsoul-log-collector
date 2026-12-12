# AGENTS.md

本リポジトリで AI エージェントが作業するときに守る方針を列挙する。コードの前提にする約束で、PR / 直 push どちらの作業にも当たる。

## クラウドリソースに public IP を付けない

GCP の Compute Engine VM、Cloud SQL、GKE ノードなど、インターネットから到達可能な public IP を**既定で付与しない**。外向き通信が必要なリソースは Cloud NAT 経由で egress する。

- Terraform では `google_compute_instance` の `network_interface` に `access_config` ブロックを**書かない**（これが public IP 付与のトリガー）。既存コードで書かれていれば削る。
- 例外が要るときは、同じ PR / commit で以下をドキュメントする:
  1. なぜ public IP が必要か（代替手段で足りない理由）
  2. ingress firewall rule のソース範囲（0.0.0.0/0 ではない特定 IP）
  3. 公開するポートとサービス名

## 変更履歴

- 2026-12-12: 初版、public IP 禁止方針を記述。

# deploy/terraform

Phase 0 の GCP 基盤を Terraform で管理する。

## 範囲

- データバケット（`gs://mjsoul-auto-review-data`、prefix で `raw/` `meta/` `epsilon/` `decisions/` `deep/` を使い分ける）
- サービスアカウント2つ（`mlc-muse@`、`mlc-vm@`）と必要な IAM バインディング
- Secret Manager の器2つ（`openai-api-key`、`discord-webhook-url`、中身は手で投入する）
- Analyzer Spot VM（`var.enable_vm = true` で作成、Phase 0 では false）

Terraform state は `gs://mjsoul-auto-review-tfstate/terraform/state` に置く（gcloud で事前作成済み）。

## 使い方

```bash
cd deploy/terraform
terraform init
terraform plan
terraform apply
```

`terraform.tfvars.example` を `terraform.tfvars` にコピーして上書きしたい値だけ変える。既定値は `variables.tf` 参照。

## Secret の投入（Terraform は中身を扱わない）

```bash
# 履歴にキーを残さない書き方。cat で待機し、キーを貼ったら Ctrl-D で確定。
cat > /tmp/okey && gcloud secrets versions add openai-api-key --data-file=/tmp/okey --project=mjsoul-auto-review && shred -u /tmp/okey
cat > /tmp/dwh  && gcloud secrets versions add discord-webhook-url --data-file=/tmp/dwh  --project=mjsoul-auto-review && shred -u /tmp/dwh
```

## muse 用 SA キーの払い出し

Terraform apply のあと、1 回だけ:

```bash
gcloud iam service-accounts keys create /tmp/mlc-muse-key.json \
  --iam-account="$(terraform output -raw muse_sa_email)" \
  --project=mjsoul-auto-review
# 払い出した JSON を muse の secrets/gcp-sa.json に権限 600 で配置、ローカルからは削除
```

## Phase 2 以降

- `var.enable_vm = true` に切り替えて VM を作成
- `compute.tf` の `metadata["startup-script"]` に Epsilon・Agent インストール手順を追加（またはイメージを事前ビルド）

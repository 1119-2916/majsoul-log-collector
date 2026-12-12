# deploy/vm

Phase 2a で分析用スポット VM を立ち上げるための雛形。`startup.sh` は VM の boot 時に GCE が走らせる。初回のみ実インストール、2 回目以降は `/opt/mlc/.markers/` のマーカーで短絡する。

## VM を立ち上げる前にユーザー側で揃えるもの

### 1. Epsilon artifact を GCS に置く

`scripts/upload_epsilon_artifacts.sh` が、GitHub の Epsilon release から Windows installer を落として reviewer jar を抽出し、model と一緒に GCS に配置する。ホスト側に `p7zip-full`、`gcloud`、`curl`、`sha256sum`、`unzip` が要る。

```bash
scripts/upload_epsilon_artifacts.sh
# 別バージョンを使うとき:
VERSION=epsilon-prism-v770 scripts/upload_epsilon_artifacts.sh
```

アップロード後の GCS レイアウト:

```
gs://mjsoul-auto-review-data/artifacts/epsilon/
  reviewer.jar
  models/
    models.json
    epsilon-prism/v760/
      policy.json
      m0/model.json
      m0/weights.bin
```

既にこの layout で揃っている（2026-12-12、v760 で検証済み）ので、更新するまで再実行は不要。

### 2. Owner cookie を Secret Manager に入れる

reviewer の `epsilon_reviewer_owner` クッキーに相当する 43 文字の base64url を 1 回だけ作る:

```bash
openssl rand -base64 32 | tr '+/' '-_' | tr -d '=' | \
  gcloud secrets versions add epsilon-reviewer-owner-key --data-file=- \
    --project=mjsoul-auto-review
```

ローテートすると過去の解析結果が UI で見えなくなるので、迂闊に差し替えない。

### 3. VM を作る

```bash
cd deploy/terraform
# terraform.tfvars で enable_vm = true に書き換え（なければ作る）
echo 'enable_vm = true' >> terraform.tfvars
terraform plan
terraform apply
```

初回 boot は 5〜10 分かかる（JDK + Python packages + Epsilon artifact ダウンロード）。`/var/log/mlc-startup.log` に進捗が出る。

### 4. 動作確認

```bash
gcloud compute ssh mlc-analyzer --project=mjsoul-auto-review \
  --zone=asia-northeast1-a --tunnel-through-iap

# VM 内で:
tail /var/log/mlc-startup.log
sudo systemctl start mlc-reviewer
sleep 15
curl -sS -b "epsilon_reviewer_owner=$(cat /opt/mlc/epsilon/owner.key)" \
  http://127.0.0.1:8080/api/models | head
# → epsilon-prism v760 が available: true で返れば OK
```

確認が終わったら VM を停止:

```bash
gcloud compute instances stop mlc-analyzer --project=mjsoul-auto-review \
  --zone=asia-northeast1-a
```

スポット停止中は課金されないので、Phase 2b の analyze.py が完成して on-demand 起動フローができるまで、停止したまま置いておく。

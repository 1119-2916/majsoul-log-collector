# deploy/vm

Phase 2a で分析用スポット VM を立ち上げるための雛形。`startup.sh` は VM の boot 時に GCE が走らせる。初回のみ実インストール、2 回目以降は `/opt/mlc/.markers/` のマーカーで短絡する。

## VM を立ち上げる前にユーザー側で揃えるもの

### 1. Epsilon artifact を GCS に置く

VM は boot 時に次のパスからダウンロードする（反射のある場所は AGENTS.md に合わせて GCS、外部からの取得は行わない）:

```
gs://mjsoul-auto-review-data/artifacts/epsilon/
  reviewer.jar
  catalog.json
  models/         (Epsilon-Prism v760 の checkpoint 一式)
```

muse 上の `~/workspace/epsilon-runtime/` にある抽出済みの jar・catalog・model から、該当ファイルを `gcloud storage cp` で載せる（具体的なパスは muse の実状況に合わせる）。例:

```bash
# muse 上で
gcloud storage cp ~/workspace/epsilon-runtime/reviewer.jar \
  gs://mjsoul-auto-review-data/artifacts/epsilon/reviewer.jar
gcloud storage cp ~/workspace/epsilon-runtime/catalog.json \
  gs://mjsoul-auto-review-data/artifacts/epsilon/catalog.json
gcloud storage cp -r ~/workspace/epsilon-runtime/models \
  gs://mjsoul-auto-review-data/artifacts/epsilon/
```

catalog.json の中で model へのパスは `/opt/mlc/epsilon/models/...` で書く（VM 上の最終配置先）。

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
# muse / このターミナルの ssh クライアントから、IAP tunnel 経由で入る
gcloud compute ssh mlc-analyzer --project=mjsoul-auto-review \
  --zone=asia-northeast1-a --tunnel-through-iap

# VM 内で:
tail /var/log/mlc-startup.log
sudo systemctl start mlc-reviewer
sleep 10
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

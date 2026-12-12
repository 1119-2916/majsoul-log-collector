import json, os
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
def load():
    cfg = {"nickname": None, "account_id": None, "limit_per_run": 100,
           "modes": [16, 12, 9, 15, 11, 8], "overlap_days": 3,
           "mirrors": ["https://5-data.amae-koromo.com", "https://1.data.amae-koromo.com",
                       "https://4.data.amae-koromo.com", "https://2.data.amae-koromo.com",
                       "https://3.data.amae-koromo.com"],
           "cap_token_file": "secrets/cap_token",
           "gcp_project": "mjsoul-auto-review",
           "gcs_bucket": "mjsoul-auto-review-data"}
    p = ROOT / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    return cfg
def cap_token(cfg):
    t = os.environ.get("MLC_CAP_TOKEN")
    if t: return t.strip()
    p = ROOT / cfg["cap_token_file"]
    if p.exists(): return p.read_text(encoding="utf-8").strip()
    return None

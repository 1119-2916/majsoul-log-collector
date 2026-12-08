import json, time, urllib.request, urllib.error
from .paipu import paipu_url
class ListingBlocked(Exception): pass
def _get(url, token):
    req = urllib.request.Request(url, headers={"User-Agent": "majsoul-log-collector/0.1"})
    if token: req.add_header("X-Cap-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        if "x-cap-token-required" in body:
            raise ListingBlocked("cap token required (HTTP 429)") from e
        raise
def fetch_player_records(cfg, token=None, now_ms=None):
    """amae-koromo player_records for cfg['account_id']. Returns normalized records.
    Raises ListingBlocked when every mirror refuses (e.g. cap token required)."""
    if not cfg.get("account_id"):
        raise ListingBlocked("account_id (numeric) is not set in config.json")
    now_ms = now_ms or int(time.time() * 1000)
    start_ms = now_ms - cfg.get("window_days", 90) * 86400 * 1000
    modes = ",".join(str(m) for m in cfg["modes"])
    errors = []
    for mirror in cfg["mirrors"]:
        url = (f"{mirror}/api/v2/pl4/player_records/{cfg['account_id']}/{now_ms}/{start_ms}"
               f"?limit={cfg['limit_per_run']}&mode={modes}&descending=true")
        try:
            body = _get(url, token)
        except Exception as e:
            errors.append(f"{mirror}: {e}"); continue
        if "x-cap-token-required" in body:
            errors.append(f"{mirror}: cap token required"); continue
        try:
            raw = json.loads(body)
        except Exception:
            errors.append(f"{mirror}: non-JSON response"); continue
        return [normalize(r, cfg) for r in raw]
    raise ListingBlocked("all mirrors failed: " + " | ".join(errors))
def normalize(r, cfg):
    players = r.get("players") or []
    mine = next((p for p in players if str(p.get("accountId")) == str(cfg["account_id"])), None)
    scores = [p.get("score") for p in players]
    rank = None
    if mine is not None and all(s is not None for s in scores):
        order = sorted(range(len(players)), key=lambda i: (-scores[i], i))
        rank = order.index(players.index(mine)) + 1
    return {"uuid": r["uuid"], "source": "amae",
            "paipu_url": paipu_url(r["uuid"], cfg["account_id"]),
            "mode_id": r.get("modeId"), "start_time": (r.get("startTime") or 0) // 1000 or None,
            "end_time": (r.get("endTime") or 0) // 1000 or None,
            "my_nickname": (mine or {}).get("nickname"), "my_score": (mine or {}).get("score"),
            "my_rank": rank, "players": [{"account_id": p.get("accountId"), "nickname": p.get("nickname"),
                                           "score": p.get("score")} for p in players]}

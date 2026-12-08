import argparse, json, sys, time
from pathlib import Path
from . import config as config_mod, store
from .listing import fetch_player_records, ListingBlocked
from .paipu import parse_paipu, paipu_url, extract_uuids
ROOT = Path(__file__).resolve().parent.parent
def _inbox_records(cfg):
    recs = []
    for p in sorted((ROOT / "inbox").glob("*")):
        if p.suffix not in (".json", ".jsonl", ".txt", ".md", "") or p.name.startswith(".") or p.name == "README.md": continue
        text = p.read_text(encoding="utf-8")
        if p.suffix in (".txt", ".md", ""):
            for u in extract_uuids(text):
                recs.append({"uuid": u, "source": "inbox", "paipu_url": paipu_url(u, cfg.get("account_id"))})
            continue
        objs = []
        if p.suffix == ".jsonl":
            objs = [json.loads(l) for l in text.splitlines() if l.strip()]
        else:
            o = json.loads(text); objs = o if isinstance(o, list) else [o]
        for o in objs:
            u = o.get("uuid") or o.get("id") or (parse_paipu(o["paipu_url"]) if o.get("paipu_url") else None)
            if u: recs.append({**o, "uuid": u, "source": o.get("source", "inbox"),
                               "paipu_url": o.get("paipu_url") or paipu_url(u, cfg.get("account_id"))})
    return recs
def step1(dry_run=False, fetch_uuid=None):
    cfg = config_mod.load()
    games = store.load()
    result = {"ran_at": int(time.time()), "listing": None, "inbox": None, "total": len(games)}
    source = cfg.get("listing_source", "amae")
    if source == "majsoul":
      try:
        from .majsoul import fetch_game_records, MajsoulError
        from . import auth as auth_mod
        info = {}
        try:
            recs = fetch_game_records(cfg, p0_uuid=fetch_uuid, info_out=info)
        except (auth_mod.SecretMissing, auth_mod.SecretInvalid) as e:
            raise MajsoulError(str(e))
        a, d = store.merge(games, recs[: cfg["limit_per_run"]])
        result["listing"] = {"status": "ok", "fetched": len(recs), "added": a, "duplicates": d}
        if info:
            result["run"] = {k: info[k] for k in
                             ("client_version_string", "route_id", "account_id")
                             if k in info}
        if "p0_fetch" in info:
            result["p0_fetch"] = info["p0_fetch"]
      except Exception as e:
        from .majsoul import MajsoulError as _ME
        if isinstance(e, _ME):
            result["listing"] = {"status": "blocked", "reason": str(e)}
        else:
            raise
    elif source != "amae":
        result["listing"] = {"status": "not_applicable",
            "reason": f"unknown listing_source: {source}"}
    if result["listing"] is None:
      try:
        recs = fetch_player_records(cfg, token=config_mod.cap_token(cfg))
        a, d = store.merge(games, recs[: cfg["limit_per_run"]])
        result["listing"] = {"status": "ok", "fetched": len(recs), "added": a, "duplicates": d}
      except ListingBlocked as e:
        result["listing"] = {"status": "blocked", "reason": str(e)}
    recs = _inbox_records(cfg)
    a, d = store.merge(games, recs)
    result["inbox"] = {"found": len(recs), "added": a, "duplicates": d}
    result["total"] = len(games)
    if not dry_run:
        store.save(games)
        (ROOT / "data" / "index.json").write_text(json.dumps(
            {"total": len(games), "last_run": result}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["listing"]["status"] == "ok" else 2
def main():
    ap = argparse.ArgumentParser(prog="mlc")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("step1"); s.add_argument("--dry-run", action="store_true")
    s.add_argument("--fetch-uuid", default=None,
                   help="also fetch this game's raw record (P0 step 3) in the same login session")
    sub.add_parser("status")
    sub.add_parser("auth-check")
    args = ap.parse_args()
    if args.cmd == "auth-check":
        from .auth import secret_status
        st = secret_status()
        if not st["present"]: print("auth: not set (secrets/majsoul.json missing)")
        elif not st["valid"]: print(f"auth: present but invalid ({st.get('reason')})")
        else: print("auth: set and valid (values not shown)")
        return 0
    if args.cmd == "step1": return step1(dry_run=args.dry_run, fetch_uuid=args.fetch_uuid)
    if args.cmd == "status":
        games = store.load(); print(f"total={len(games)}"); return 0
if __name__ == "__main__":
    sys.exit(main())

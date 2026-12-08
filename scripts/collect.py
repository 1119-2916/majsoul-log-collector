#!/usr/bin/env python3
"""Import Mahjong Soul game logs, deduplicate by game uuid, and store them.

Input: one or more JSON / JSONL files in inbox/ (e.g. an export produced by a
browser extension). Each record must carry a unique game id under one of:
uuid, id, game_uuid, paipu. Records without an id are skipped and reported.

Output: data/games.jsonl (one JSON object per line, sorted by id),
        data/index.json (count + last updated, for quick inspection).
Existing ids in data/games.jsonl are never duplicated or overwritten.
"""
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INBOX = ROOT / "inbox"
DATA = ROOT / "data" / "games.jsonl"
INDEX = ROOT / "data" / "index.json"
ID_KEYS = ("uuid", "id", "game_uuid", "paipu")

def game_id(rec):
    for k in ID_KEYS:
        v = rec.get(k)
        if v:
            return str(v)
    return None

def load_existing():
    out = {}
    if DATA.exists():
        for line in DATA.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                gid = game_id(rec)
                if gid:
                    out[gid] = rec
    return out

def iter_inbox():
    for p in sorted(INBOX.glob("*")):
        if p.suffix not in (".json", ".jsonl") or p.name.startswith("."):
            continue
        text = p.read_text(encoding="utf-8")
        if p.suffix == ".jsonl":
            for line in text.splitlines():
                if line.strip():
                    yield json.loads(line)
        else:
            obj = json.loads(text)
            if isinstance(obj, list):
                yield from obj
            elif isinstance(obj, dict):
                # common wrappers: {"games": [...]} / {"records": [...]}
                for key in ("games", "records", "data"):
                    if isinstance(obj.get(key), list):
                        yield from obj[key]
                        break
                else:
                    yield obj

def main(limit=100):
    existing = load_existing()
    added, skipped_no_id, dup = 0, 0, 0
    for rec in iter_inbox():
        gid = game_id(rec)
        if not gid:
            skipped_no_id += 1
            continue
        if gid in existing:
            dup += 1
            continue
        existing[gid] = rec
        added += 1
        if added >= limit:
            break
    DATA.parent.mkdir(parents=True, exist_ok=True)
    with DATA.open("w", encoding="utf-8") as f:
        for gid in sorted(existing):
            f.write(json.dumps(existing[gid], ensure_ascii=False) + "\n")
    INDEX.write_text(json.dumps({"total": len(existing), "added_this_run": added,
                                 "duplicates_skipped": dup, "skipped_no_id": skipped_no_id},
                                ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"added={added} duplicates={dup} skipped_no_id={skipped_no_id} total={len(existing)}")
    return 0

if __name__ == "__main__":
    sys.exit(main())

import json
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "games.jsonl"
def load():
    out = {}
    if DATA.exists():
        for line in DATA.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line); out[r["uuid"]] = r
    return out
def save(games):
    DATA.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for uuid in sorted(games, key=lambda u: (games[u].get("start_time") or 0, u)):
            f.write(json.dumps(games[uuid], ensure_ascii=False, sort_keys=True) + "\n")
    tmp.replace(DATA)
def merge(games, records):
    """records: iterable of dicts each with 'uuid'. Returns (added, dup)."""
    added = dup = 0
    for r in records:
        if r["uuid"] in games: dup += 1
        else: games[r["uuid"]] = r; added += 1
    return added, dup

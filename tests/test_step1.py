import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mlc.listing import normalize
from mlc.paipu import paipu_url, parse_paipu
from mlc import store
FIX = json.loads((Path(__file__).parent / "fixtures" / "player_records.json").read_text())
def test_normalize_rank_and_url():
    cfg = {"account_id": 12345678}
    r = normalize(FIX[0], cfg)
    assert r["uuid"] == "fixture-uuid-0001"
    assert r["my_rank"] == 2 and r["my_score"] == 26000
    assert r["paipu_url"] == "https://game.mahjongsoul.com/?paipu=fixture-uuid-0001_a12345678"
    assert r["start_time"] == 1765000000
def test_parse_paipu():
    assert parse_paipu("https://game.mahjongsoul.com/?paipu=abc-123_a999") == "abc-123"
    assert parse_paipu("abc-123") == "abc-123"
def test_merge_dedup(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path / "games.jsonl")
    games = {}
    a, d = store.merge(games, [{"uuid": "u1"}, {"uuid": "u2"}, {"uuid": "u1"}])
    assert (a, d) == (2, 1)
    store.save(games)
    again = store.load()
    a, d = store.merge(again, [{"uuid": "u1"}, {"uuid": "u3"}])
    assert (a, d) == (1, 1) and len(again) == 3
if __name__ == "__main__":
    test_normalize_rank_and_url(); test_parse_paipu(); print("basic tests ok (merge test needs pytest)")

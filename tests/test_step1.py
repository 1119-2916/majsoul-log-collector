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

def test_extract_uuids_from_paste():
    from mlc.paipu import extract_uuids
    text = ("x https://game.mahjongsoul.com/?paipu=251208-aaaaaaaa-1111-2222-3333-444444444444_a82342223 y\n"
            "dup https://game.mahjongsoul.com/?paipu=251208-aaaaaaaa-1111-2222-3333-444444444444_a1\n"
            "bare 251207-cccccccc-1111-2222-3333-444444444444 end")
    assert extract_uuids(text) == ["251208-aaaaaaaa-1111-2222-3333-444444444444",
                                   "251207-cccccccc-1111-2222-3333-444444444444"]

def test_majsoul_normalize():
    from mlc.majsoul import normalize as ms_normalize
    fix = json.loads((Path(__file__).parent / "fixtures" / "majsoul_record.json").read_text())
    r = ms_normalize(fix, {"account_id": 12345678})
    assert r["uuid"] == "fixture-uuid-1001"
    assert r["source"] == "majsoul"
    assert r["mode_id"] == 4
    assert r["start_time"] == 1765000000 and r["end_time"] == 1765001800
    assert r["my_nickname"] == "fixture-me"
    assert r["my_score"] == 25000 and r["my_rank"] == 2
    assert r["paipu_url"] == "https://game.mahjongsoul.com/?paipu=fixture-uuid-1001_a12345678"
    assert [p["score"] for p in r["players"]] == [25000, 35000, 15000, 25000]

def test_yostar_sign_construction():
    import hashlib, json as _json
    from mlc.majsoul import _yostar_sign
    head = {"Region": "JP", "PID": "JP-MJ", "Channel": "web",
            "Platform": "pc", "Version": "0.0.0", "Lang": "ja",
            "DeviceID": "dummy-device", "UID": "123", "Token": "dummy",
            "Time": 1700000000}
    salt = "dummy-salt-for-test"
    expected = hashlib.md5(
        (_json.dumps(head, separators=(",", ":"), ensure_ascii=False)
         + "{}" + salt).encode()).hexdigest().upper()
    got = _yostar_sign(head, "{}", salt)
    assert got == expected and len(got) == 32
    # key order is significant: a reordered head must sign differently
    reordered = dict(reversed(list(head.items())))
    assert _yostar_sign(reordered, "{}", salt) != got

#!/usr/bin/env python3
"""Phase-2 driver: run every fetched .bin through the Epsilon
reviewer and save result documents to data/results/{uuid}.json.gz
(local only, gitignored — results contain other players' data).

Reviewer flow per record (docs/DESIGN.md): POST /api/records ->
check record.names -> POST /api/analyses -> poll GET /api/jobs/{id}
every 2 s -> GET /api/results/{id}/download. One analysis at a
time; per-job cap 15 min (then POST /api/jobs/{id}/cancel). A record
whose names do not include the account's own nickname is marked
"dead" (the seat cannot be determined) and skipped.

Resumable via data/review_progress.json: uuids already "reviewed"
or "dead" are skipped. The reviewer runs on 127.0.0.1:8080 and does
not survive VM replacement; if it stops answering, it is relaunched
once per run via ~/workspace/epsilon-runtime/run-reviewer.sh.

Measurement gate: once the first 3 reviews have durations recorded,
if their average exceeds --gate-avg-sec (default 180) the run stops
with exit code 4, unless progress["gate_override"] is true (set it
after the user decides to proceed anyway).

Usage: python3 scripts/review_all.py [--max N] [--gate-avg-sec S]
Exit codes: 0 = all done / nothing to do, 2 = reviewer unavailable,
3 = stopped early (reviewer died), 4 = measurement gate stop.
"""
import argparse
import gzip
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://127.0.0.1:8080"
PROGRESS = ROOT / "data" / "review_progress.json"
MY_NICKNAME = "PlateUp!"
JOB_CAP_SEC = 900
SUCCESS_STATES = {"succeeded", "success", "completed", "complete",
                  "done", "finished", "ok"}
FAILURE_STATES = {"failed", "error", "cancelled", "canceled"}

_KEY = None


def owner_key():
    global _KEY
    if _KEY is None:
        _KEY = (ROOT / "secrets" / "reviewer_owner.key").read_text(
            encoding="utf-8").strip()
    return _KEY


def http(method, path, data=None, headers=None, timeout=30):
    h = {"Cookie": f"epsilon_reviewer_owner={owner_key()}"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=data, headers=h,
                                 method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def reviewer_model():
    """Return the epsilon-prism entry from GET /api/models if the
    reviewer is up and the model is available, else None."""
    try:
        status, body = http("GET", "/api/models", timeout=10)
        if status != 200:
            return None
        for m in json.loads(body).get("models") or []:
            if m.get("modelId") == "epsilon-prism" and m.get("available"):
                return m
    except Exception:
        return None
    return None


def relaunch_reviewer():
    runtime = Path.home() / "workspace" / "epsilon-runtime"
    log_path = runtime / "logs" / "reviewer-relaunch.log"
    with open(log_path, "ab") as lf:
        subprocess.Popen(["/bin/bash", str(runtime / "run-reviewer.sh")],
                         stdout=lf, stderr=lf, start_new_session=True)
    for _ in range(30):
        time.sleep(2)
        m = reviewer_model()
        if m:
            return m
    return None


def load_progress():
    if PROGRESS.exists():
        return json.loads(PROGRESS.read_text(encoding="utf-8"))
    return {"uuids": {}}


def save_progress(p):
    tmp = PROGRESS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(p, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, PROGRESS)


def review_one(uuid, model):
    """Returns (status, seconds, reason): status "reviewed" or
    "dead". Raises RuntimeError on reviewer/API failure."""
    t0 = time.time()
    bin_bytes = (ROOT / "data" / "raw" / f"{uuid}.bin").read_bytes()
    status, body = http("POST", "/api/records", data=bin_bytes,
                        headers={"Content-Type":
                                 "application/octet-stream"},
                        timeout=120)
    if status != 200:
        raise RuntimeError(f"POST /api/records -> HTTP {status}")
    resp = json.loads(body)
    record = resp.get("record") or {}
    record_id = (resp.get("recordId") or record.get("recordId")
                 or record.get("id") or resp.get("id"))
    names = record.get("names") or []
    if MY_NICKNAME not in names:
        return "dead", time.time() - t0, (
            "own nickname not in record.names "
            f"({len(names)} names)")
    if not record_id:
        raise RuntimeError("no recordId in /api/records response "
                           f"(keys: {sorted(resp.keys())})")
    payload = json.dumps({"recordId": record_id,
                          "modelId": model["modelId"],
                          "revision": model["revision"]}).encode()
    status, body = http("POST", "/api/analyses", data=payload,
                        headers={"Content-Type": "application/json"},
                        timeout=60)
    if status not in (200, 201, 202):
        raise RuntimeError(f"POST /api/analyses -> HTTP {status}")
    aresp = json.loads(body)
    job_id = aresp.get("jobId") or aresp.get("id")
    if not job_id:
        raise RuntimeError("no jobId in /api/analyses response "
                           f"(keys: {sorted(aresp.keys())})")
    deadline = t0 + JOB_CAP_SEC
    seen_states = set()
    result_id = None
    while True:
        if time.time() > deadline:
            try:
                http("POST", f"/api/jobs/{job_id}/cancel", data=b"",
                     timeout=15)
            except Exception:
                pass
            raise RuntimeError("job exceeded 15 min cap; cancelled")
        time.sleep(2)
        status, body = http("GET", f"/api/jobs/{job_id}", timeout=30)
        if status != 200:
            raise RuntimeError(f"GET /api/jobs -> HTTP {status}")
        job = json.loads(body)
        if isinstance(job.get("job"), dict):
            job = job["job"]
        st = str(job.get("status") or "").lower()
        if st and st not in seen_states:
            seen_states.add(st)
            print(f"  job status: {st}", flush=True)
        result_id = job.get("resultId") or result_id
        if st in FAILURE_STATES:
            detail = job.get("error") or job.get("message") or ""
            raise RuntimeError(f"job {st}: {detail}")
        if result_id and (st in SUCCESS_STATES or not st):
            break
    status, body = http("GET", f"/api/results/{result_id}/download",
                        timeout=120)
    if status != 200:
        raise RuntimeError(f"GET result download -> HTTP {status}")
    out_dir = ROOT / "data" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{uuid}.json.gz"
    data = body if body[:2] == b"\x1f\x8b" else gzip.compress(body)
    tmp = out.with_suffix(".gz.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, out)
    return "reviewed", time.time() - t0, None


def first_durations(progress, n=3):
    ds = []
    for line in (ROOT / "data" / "games.jsonl").read_text(
            encoding="utf-8").splitlines():
        if not line.strip():
            continue
        u = json.loads(line)["uuid"]
        e = progress["uuids"].get(u) or {}
        if e.get("review_status") == "reviewed" and \
                e.get("review_seconds") is not None:
            ds.append(e["review_seconds"])
            if len(ds) == n:
                break
    return ds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=None,
                    help="cap reviews in this invocation")
    ap.add_argument("--gate-avg-sec", type=float, default=180.0)
    args = ap.parse_args()

    model = reviewer_model()
    if model is None:
        print("reviewer not answering; relaunching once", flush=True)
        model = relaunch_reviewer()
    if model is None:
        print("ABORT: reviewer unavailable", flush=True)
        return 2
    print(f"model: {model['modelId']} {model['revision']}", flush=True)

    progress = load_progress()
    uuids = []
    for line in (ROOT / "data" / "games.jsonl").read_text(
            encoding="utf-8").splitlines():
        if line.strip():
            uuids.append(json.loads(line)["uuid"])
    todo = []
    for u in uuids:
        e = progress["uuids"].get(u) or {}
        if e.get("review_status") in ("reviewed", "dead"):
            continue
        if not (ROOT / "data" / "raw" / f"{u}.bin").exists():
            continue
        if (ROOT / "data" / "results" / f"{u}.json.gz").exists():
            e["review_status"] = "reviewed"
            progress["uuids"][u] = e
            continue
        todo.append(u)
    save_progress(progress)
    if args.max is not None:
        todo = todo[: args.max]
    print(f"to review this run: {len(todo)}", flush=True)

    relaunched = False
    done_this_run = 0
    for u in todo:
        try:
            status, seconds, reason = review_one(u, model)
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            # Reviewer may have died (VM replacement). Relaunch once.
            if not relaunched:
                relaunched = True
                print(f"{u}: reviewer unreachable "
                      f"({type(e).__name__}); relaunching", flush=True)
                model = relaunch_reviewer()
                if model is None:
                    print("ABORT: relaunch failed", flush=True)
                    return 3
                try:
                    status, seconds, reason = review_one(u, model)
                except Exception as e2:
                    ent = progress["uuids"].setdefault(u, {})
                    ent.update({"review_status": "failed",
                                "review_at": int(time.time()),
                                "review_reason": f"{type(e2).__name__}: "
                                                 f"{e2}"})
                    save_progress(progress)
                    print(f"{u}: failed after relaunch: {e2}",
                          flush=True)
                    continue
            else:
                ent = progress["uuids"].setdefault(u, {})
                ent.update({"review_status": "failed",
                            "review_at": int(time.time()),
                            "review_reason": f"{type(e).__name__}: {e}"})
                save_progress(progress)
                print(f"{u}: failed: {e}", flush=True)
                continue
        except Exception as e:
            ent = progress["uuids"].setdefault(u, {})
            ent.update({"review_status": "failed",
                        "review_at": int(time.time()),
                        "review_reason": f"{type(e).__name__}: {e}"})
            save_progress(progress)
            print(f"{u}: failed: {e}", flush=True)
            continue
        ent = progress["uuids"].setdefault(u, {})
        ent.update({"review_status": status,
                    "review_seconds": round(seconds, 1),
                    "review_at": int(time.time())})
        if reason:
            ent["review_reason"] = reason
        save_progress(progress)
        done_this_run += 1
        print(f"{u}: {status} in {seconds:.1f}s"
              + (f" [{reason}]" if reason else ""), flush=True)
        # Measurement gate: after the first 3 recorded durations.
        ds = first_durations(progress)
        if len(ds) == 3 and not progress.get("gate_passed") \
                and not progress.get("gate_override"):
            avg = sum(ds) / len(ds)
            progress["gate_first3_seconds"] = ds
            progress["gate_avg_seconds"] = round(avg, 1)
            save_progress(progress)
            if avg > args.gate_avg_sec:
                print(f"GATE STOP: first-3 avg {avg:.1f}s > "
                      f"{args.gate_avg_sec:.0f}s; durations={ds}",
                      flush=True)
                return 4
            progress["gate_passed"] = True
            save_progress(progress)
            print(f"gate passed: first-3 avg {avg:.1f}s", flush=True)
    reviewed = sum(1 for u in uuids
                   if (progress["uuids"].get(u) or {}).get(
                       "review_status") == "reviewed")
    print(f"reviewed total: {reviewed}/{len(uuids)} "
          f"(this run: {done_this_run})", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

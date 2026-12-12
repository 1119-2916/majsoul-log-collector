#!/usr/bin/env python3
"""Slow raw-.bin fetch daemon: ONE record every 10 minutes.

User decision 2026-12-09 15:36 JST: fetch the remaining records as
gently as possible — a single fetchGameRecord every 600 s — to keep
any DoS / abuse judgement by the game server as unlikely as possible.
196 records at this pace take ~33 hours, across as many sessions as
needed.

Behaviour:
- Missing uuids are taken in data/games.jsonl order (a uuid is
  missing while data/raw/<uuid>.bin does not exist).
- Per session: one login (mlc.majsoul._open_session). The first
  record is fetched immediately, then one every INTERVAL_SEC, with
  Lobby.heatbeat keepalives in between. At most MAX_PER_SESSION
  fetches per login (P0 rule); the next session starts after a
  normal INTERVAL_SEC wait.
- A transport drop mid-session just ends the session; after an
  INTERVAL_SEC wait a fresh session resumes the remainder.
- RESTRICTION SIGNALS stop the daemon for good (no restart, no
  re-login): HTTP 429 / throttling wording, server error 151 after
  a successful login, auth rejection, >=3 consecutive fetchGameRecord
  errors, connection refusals, or a login failure at session start.
  EXCEPTION: a failure in the pre-login discovery phase (static
  files only, no login attempted — e.g. IncompleteRead from this
  VM's proxy) is a transport break, not a login failure: the daemon
  waits one INTERVAL_SEC and retries the session, and only stops
  after MAX_DISCOVERY_TRANSPORT_FAILURES such failures in a row.
  A stop writes data/fetch_stop.json {at, signal, detail,
  fetched_total} and exits; the watchdog cron reports it.
- Progress lives in data/review_progress.json (gitignored). New
  .bin files are committed + pushed (data/raw/ only) after every
  COMMIT_EVERY new records and once more on exit.
- Pid file: data/fetch_slow.pid. Log: stdout (the launcher appends
  it to logs/fetch_slow.log).

Exit codes: 0 = complete / clean shutdown, 3 = restriction stop
(or a stop marker already existed), 4 = another instance running.
"""
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mlc import config as config_mod  # noqa: E402
from mlc.majsoul import MajsoulError, _open_session, fetch_one_record  # noqa: E402

# GCS push is best-effort: a missing module or missing creds must not
# stop the fetch. The .bin is already safe on disk when we try the push.
try:
    from mlc import gcs as gcs_mod  # noqa: E402
    _GCS_AVAILABLE = True
except Exception as _gcs_import_err:
    gcs_mod = None
    _GCS_AVAILABLE = False

INTERVAL_SEC = 600          # user decision 2026-12-09: 1 fetch / 10 min
HEARTBEAT_EVERY_SEC = 45
MAX_PER_SESSION = 100       # P0 rule: at most 100 fetches per login
COMMIT_EVERY = 10
MAX_CONSECUTIVE_ERRORS = 3  # restriction-signal threshold
MAX_DISCOVERY_TRANSPORT_FAILURES = 3  # pre-login discovery breaks
# in a row before giving up (2026-12-09: the same IncompleteRead
# killed the daemon twice — 06:01 and 17:21 JST — without any login
# being attempted, so a single one must not stop the run)

PROGRESS = ROOT / "data" / "review_progress.json"
STOP_FILE = ROOT / "data" / "fetch_stop.json"
USER_STOP_FILE = ROOT / "data" / "fetch_user_stop"
PID_FILE = ROOT / "data" / "fetch_slow.pid"
RAW_DIR = ROOT / "data" / "raw"
GIT_ID = ["-c", "user.name=1119-2916",
          "-c", "user.email=1119-2916@users.noreply.github.com"]

_shutdown = False


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _on_signal(signum, frame):
    global _shutdown
    _shutdown = True
    log(f"signal {signum}: shutting down after the current step")


signal.signal(signal.SIGTERM, _on_signal)
signal.signal(signal.SIGINT, _on_signal)


# ------------------------------------------------------------- progress
def load_progress():
    if PROGRESS.exists():
        return json.loads(PROGRESS.read_text(encoding="utf-8"))
    return {"uuids": {}}


def save_progress(p):
    tmp = PROGRESS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(p, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, PROGRESS)


def all_uuids():
    out = []
    for line in (ROOT / "data" / "games.jsonl").read_text(
            encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line)["uuid"])
    return out


def missing_uuids(skip=()):
    skip = set(skip)
    return [u for u in all_uuids()
            if u not in skip and not (RAW_DIR / f"{u}.bin").exists()]


def bins_on_disk():
    return sum(1 for u in all_uuids() if (RAW_DIR / f"{u}.bin").exists())


# ------------------------------------------------------------- git
def commit_push(total):
    """Commit + push whatever is new under data/raw/. Best effort:
    a git failure is logged and retried at the next commit point."""
    try:
        subprocess.run(["git", "-C", str(ROOT), "add", "data/raw/"],
                       check=True, capture_output=True, text=True)
        staged = subprocess.run(
            ["git", "-C", str(ROOT), "diff", "--cached", "--quiet"])
        if staged.returncode == 0:
            return
        subprocess.run(["git", "-C", str(ROOT), *GIT_ID, "commit", "-q",
                        "-m", f"Slow fetch (1/10min): {total} records "
                              f"on disk"],
                       check=True, capture_output=True, text=True)
        r = subprocess.run(["git", "-C", str(ROOT), "push", "-q",
                            "origin", "main"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            log(f"git push failed (will retry): {r.stderr.strip()[:200]}")
        else:
            log(f"committed + pushed data/raw/ at {total} records")
    except Exception as e:
        log(f"git commit failed (will retry): {type(e).__name__}: {e}")


# ------------------------------------------------------------- signals
_RESTRICTION_PATTERNS = [
    r"429", r"code 151\b", r"restrict", r"abuse", r"throttl",
    r"rate limit", r"too many requests", r"forbidden", r"banned",
    r"refused", r"制限", r"利用停止", r"アカウント停止",
]


def is_restriction(text):
    t = (text or "").lower()
    return any(re.search(p, t) for p in _RESTRICTION_PATTERNS)


def is_discovery_transport(text):
    """True when a session-start failure happened in the pre-login
    discovery phase (static files: version.json / liqi.json / ...),
    before any login attempt reached the server. Such a failure is a
    transport break (this VM's proxy drops these reads), not an
    account/server signal: it carries no 429 / 151 / auth content,
    so it must not be treated as a login failure. The daemon retries
    the session after the normal wait and only stops after
    MAX_DISCOVERY_TRANSPORT_FAILURES such failures in a row."""
    t = text or ""
    return ("discovery fetch failed" in t) and not is_restriction(t)


def write_stop(signal_name, detail):
    payload = {"at": int(time.time()), "signal": signal_name,
               "detail": str(detail)[:500],
               "fetched_total": bins_on_disk()}
    tmp = STOP_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, STOP_FILE)
    log(f"RESTRICTION STOP [{signal_name}]: {detail}")


# ------------------------------------------------------------- waiting
def sleep_chunked(seconds):
    """Plain sleep in small chunks; returns False on shutdown."""
    end = time.time() + seconds
    while not _shutdown:
        left = end - time.time()
        if left <= 0:
            return True
        time.sleep(min(5, left))
    return False


def wait_with_heartbeat(conn, seconds, hb_counter):
    """Wait `seconds` keeping the session alive with Lobby.heatbeat
    every ~HEARTBEAT_EVERY_SEC. Returns True if the connection is
    still usable, False if it dropped (or on shutdown)."""
    end = time.time() + seconds
    next_hb = time.time() + HEARTBEAT_EVERY_SEC
    while not _shutdown:
        now = time.time()
        if now >= end:
            return True
        if now >= next_hb:
            hb_counter[0] += 1
            try:
                conn.call("Lobby.heatbeat",
                          {"no_operation_counter": hb_counter[0]})
            except MajsoulError as e:
                if "transport error" in str(e):
                    log(f"heartbeat lost the connection: {e}")
                    return False
                # any other heartbeat complaint is best-effort noise
            except Exception as e:
                log(f"heartbeat failed ({type(e).__name__}): {e}")
                return False
            next_hb = now + HEARTBEAT_EVERY_SEC
        time.sleep(min(5, max(0.0, end - now)))
    return False


# ------------------------------------------------------------- main
def main():
    if USER_STOP_FILE.exists():
        log("data/fetch_user_stop exists — user-ordered stop, "
            "not starting")
        return 0
    if STOP_FILE.exists():
        log("data/fetch_stop.json already exists — refusing to "
            "start (a previous run stopped on a restriction signal)")
        return 3
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text().strip())
            os.kill(pid, 0)
            log(f"another fetch_slow instance is running (pid {pid})")
            return 4
        except (ValueError, ProcessLookupError, PermissionError):
            pass  # stale pid file — take over
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    cfg = config_mod.load()
    progress = load_progress()
    progress["fetch_interval_sec"] = INTERVAL_SEC
    save_progress(progress)
    failed_this_run = set()
    discovery_failures = 0
    uncommitted = 0
    try:
        while not _shutdown:
            todo = missing_uuids(skip=failed_this_run)
            if not todo:
                progress["fetch_slow"] = {
                    "completed_at": int(time.time()),
                    "note": f"all {len(all_uuids())} .bin fetched "
                            f"(slow daemon, 1 per {INTERVAL_SEC}s)"}
                save_progress(progress)
                log(f"complete: {bins_on_disk()}/{len(all_uuids())} "
                    f".bin on disk")
                return 0
            # ---- one session: a single login
            try:
                conn, cvs, account_id = _open_session(cfg)
            except Exception as e:
                if is_discovery_transport(str(e)):
                    # Pre-login transport break: no login was
                    # attempted, so no account risk. Wait one
                    # interval and retry; stop only if it keeps
                    # failing (proxy down for real).
                    discovery_failures += 1
                    if discovery_failures >= \
                            MAX_DISCOVERY_TRANSPORT_FAILURES:
                        write_stop(
                            "discovery_transport_repeated",
                            f"{discovery_failures} consecutive "
                            f"pre-login discovery failures; last: {e}")
                        return 3
                    log(f"discovery transport failure "
                        f"#{discovery_failures} (pre-login, no login "
                        f"attempted); retrying after {INTERVAL_SEC}s")
                    if not sleep_chunked(INTERVAL_SEC):
                        break
                    continue
                # A real login failure at session start is treated
                # as a restriction signal: stop, never loop logins.
                write_stop("login_failure", f"{type(e).__name__}: {e}")
                return 3
            discovery_failures = 0
            log(f"session open (account {account_id}); "
                f"{len(todo)} records missing")
            hb_counter = [0]
            session_dead = False
            session_errors = 0
            try:
                for n in range(min(MAX_PER_SESSION, len(todo))):
                    if _shutdown:
                        break
                    u = todo[n]
                    if n > 0:
                        alive = wait_with_heartbeat(
                            conn, INTERVAL_SEC, hb_counter)
                        if _shutdown:
                            break
                        if not alive:
                            log("session dropped during the wait; "
                                "ending the session")
                            session_dead = True
                            break
                    try:
                        path, size = fetch_one_record(conn, u, cvs)
                    except MajsoulError as e:
                        reason = str(e)
                        if is_restriction(reason):
                            write_stop("fetch_restriction", reason)
                            return 3
                        if "transport error" in reason:
                            log(f"{u}: connection dropped ({reason}); "
                                f"ending the session")
                            session_dead = True
                            break
                        failed_this_run.add(u)
                        e_rec = progress["uuids"].setdefault(u, {})
                        e_rec["fetch_status"] = "failed"
                        e_rec["fetch_at"] = int(time.time())
                        e_rec["fetch_reason"] = reason
                        save_progress(progress)
                        log(f"{u}: FAILED [{reason}]")
                        session_errors += 1
                        if session_errors >= MAX_CONSECUTIVE_ERRORS:
                            write_stop(
                                "consecutive_fetch_errors",
                                f"{session_errors} consecutive "
                                f"fetchGameRecord errors; last: {reason}")
                            return 3
                        continue
                    session_errors = 0
                    e_rec = progress["uuids"].setdefault(u, {})
                    e_rec["fetch_status"] = "ok"
                    e_rec["fetch_at"] = int(time.time())
                    e_rec["fetch_bytes"] = size
                    e_rec.pop("fetch_reason", None)
                    # Best-effort push to GCS. On failure, record the
                    # reason in progress and let migrate_to_gcs.py sweep
                    # the leftover next time.
                    if _GCS_AVAILABLE:
                        try:
                            gcs_mod.upload_raw_file(
                                u, RAW_DIR / f"{u}.bin")
                            e_rec["gcs_status"] = "ok"
                            e_rec["gcs_at"] = int(time.time())
                            e_rec.pop("gcs_reason", None)
                        except Exception as gcs_e:
                            e_rec["gcs_status"] = "failed"
                            e_rec["gcs_reason"] = (
                                f"{type(gcs_e).__name__}: {gcs_e}")[:300]
                            log(f"{u}: GCS push failed "
                                f"({type(gcs_e).__name__}): {gcs_e}")
                    save_progress(progress)
                    uncommitted += 1
                    total = bins_on_disk()
                    log(f"{u}: ok ({size}B) — {total}/"
                        f"{len(all_uuids())} on disk")
                    if uncommitted >= COMMIT_EVERY:
                        commit_push(total)
                        uncommitted = 0
            finally:
                conn.close()
            if _shutdown:
                break
            if missing_uuids(skip=failed_this_run):
                log(f"session closed "
                    f"({'dropped' if session_dead else '100-fetch cap'}"
                    f"); next session in {INTERVAL_SEC}s")
                if not sleep_chunked(INTERVAL_SEC):
                    break
        return 0
    finally:
        if uncommitted:
            commit_push(bins_on_disk())
        try:
            PID_FILE.unlink()
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    sys.exit(main())

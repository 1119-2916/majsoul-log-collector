# Majsoul listing client — implementation & live verification (2026-12-09)

Step 1's listing source `majsoul` is implemented in `mlc/majsoul.py` and
wired into `mlc/cli.py`. `data/index.json` records the honest live
status of the last run. Scope is a one-time / on-demand run
(`python3 -m mlc.cli step1`); no scheduled/recurring collection is set
up or planned.

## Implementation

- Deps live in the repo-local `.venv` (gitignored): `protobuf` +
  `websocket-client`. `mlc/majsoul.py` falls back to the `.venv`
  site-packages, so a plain system `python3 -m mlc.cli step1` works.
- No generated protobuf code is vendored: the client builds minimal
  dynamic descriptors in code for the messages it uses, with field
  numbers taken from the server's own current `liqi.json`. Before
  every login it re-checks those numbers against the freshly fetched
  live `liqi.json` (`_check_liqi`) and refuses to run on drift. One
  exception: `ReqRequestConnection.platform` (string, id 6) is sent by
  the live client but absent from the shipped `liqi.json`; it is
  hardcoded and exempt from the drift check (without it the gateway
  does not register the connection and every Lobby call fails with
  error 151).
- This VM's egress goes through an HTTP CONNECT proxy (`*_proxy` env);
  HTTP and WebSocket connects pass those options through. Values are
  never logged.
- Credentials are loaded only via `mlc.auth.load_login_secret()`
  (see docs/TOKEN.md). No secret value is printed, logged, or
  committed — including the fresh quick-login token, which exists only
  in memory for the duration of a run.

## Login flow (as implemented, verified live)

0. Discovery — everything derived live, nothing hardcoded:
   - `version.json` → manifest `version` + `code`;
     `index.html` → Unity `productVersion`;
     `{code dir}/config.json` → gateway HTTP URLs + `yostar_sdk_4_pid`;
     `resversion{version}.json` → `res/proto/liqi.json` prefix → the
     server's `liqi.json` (drift check above).
   - RPC resource version: taken from `cfg["resource_version"]` if
     set, else MajsoulData's maintained snapshot, else the built-in
     default `0.16.213`. (Three distinct version values exist —
     manifest, product/package, RPC resource — and confusing them, or
     using a wrong oauth type, surfaces as lobby error 151.)
1. Yostar quick-login (HTTP): `POST
   https://jp-sdk-api.yostarplat.com/user/quick-login`, body `{}`,
   `Authorization` header = compact JSON `{"Head": …, "Sign": …}`.
   Head key order is significant: Region, PID, Channel, Platform,
   Version, Lang, DeviceID, UID, Token, Time. Sign = uppercase MD5 of
   `JSON(Head) + JSON(body) + salt`. The salt is a constant shipped in
   the official Yostar SDK (reproduced in the open-source Soulless
   client); it is not hardcoded in this repo — it is read from
   `secrets/majsoul.json` (field `salt`) and the client fails cleanly
   if absent. The construction was verified offline against the
   captured Head/Sign pair in the secret file before any live call
   (exact match).
   The response returns a FRESH `Data.UserInfo.ID` / `Token` on every
   run. The stored uid/token are exchange credentials only — the
   stored token used directly as a game access token is rejected
   (109 ERR_OAUTH2_EXPIRED, the previous implementation's failure) —
   and they are never overwritten with the response values.
2. Gateway selection: `GET {gateway}/api/clientgate/routes
   ?platform=Web&version=…&lang=jp&randv=…` → `data.routes[]`
   `{id, domain}`; connect `wss://{domain}/gateway` (Origin
   `https://game.mahjongsoul.com`, no compression). Routes are tried
   in server order, one login pass each, no retry loop.
3. Route handshake: `Route.requestConnection {type:1, route_id,
   timestamp, platform:"Web"}`, `Route.heartbeat {delay:0,
   no_operation_counter:0, platform:11, network_quality:0}`, then
   `Lobby.heatbeat`. Without registration the lobby answers auth
   calls with error 151.
4. `Lobby.oauth2Auth {type:21, code: fresh Token, uid: fresh ID,
   client_version_string}` → `access_token`;
   `Lobby.oauth2Check {type:21, access_token}` → `has_account`
   (false = wrong-server account; the client stops);
   `Lobby.oauth2Login {type:21, access_token, device, random_key,
   client_version {package: productVersion, resource:
   "<resource>.W"}, client_version_string:
   "WebGL_2022-<resource>", currency_platforms: [1,3,5,9,12],
   tag: "jp"}`. Per-request timeout 15s; one login per run.
5. `Lobby.loginBeat` / `Lobby.loginSuccess` (best effort), then
   `Lobby.fetchGameRecordList {type: 2 (RANK)}` paginated by 30 up to
   the configured limit (100). Records are normalized to the same
   shape as the amae source (uuid, paipu URL, times, mode, own
   nickname/score/rank, players) and merged by uuid into
   `data/games.jsonl`.

## Live verification (2026-12-09)

- Sign gate: recomputed Sign from the stored `source_head` + `salt`
  reproduced the stored `sign` exactly (offline, before live calls).
- Quick-login: HTTP 200, fresh ID/Token issued; the fresh ID matched
  the stored Yostar UID.
- Full run: `python3 -m mlc.cli step1` → listing `ok`, fetched 100,
  added 100, duplicates 0, total 100, ~19s end to end. One earlier
  attempt had failed at the quick-login HTTP call with a transient
  timeout; the retry succeeded in under a second.
- Identity note: the account these credentials log into is game
  account_id **103101147**, nickname **PlateUp!** — it is a player in
  all 100 collected records, and own rank/score were computed for it
  in every record. This differs from the `account_id`/`nickname`
  previously recorded in the local config (82342223 /
  user35400222664, from the initial setup); the local (gitignored)
  `config.json` and the `paipu_url` suffixes in `data/games.jsonl`
  were corrected to the verified login identity. Record dates span
  2026-11-22 .. 2026-12-07; modes seen: 2, 5, 6, 17.
- Because quick-login mints a fresh session token on every run from
  the stored Yostar credentials, the stored credentials are the
  long-lived part: re-running step1 later needs no re-capture.

## P0 step 3 — raw record fetch (2026-12-09)

`python3 -m mlc.cli step1 --fetch-uuid <uuid>` additionally calls
`Lobby.fetchGameRecord {game_uuid, client_version_string}` in the
same login session and saves the record for later analysis:
`data/raw/<uuid>.bin` holds `Wrapper{name: ".lq.ResGameRecord",
data: <encoded ResGameRecord>}` (if `data` is empty and `data_url`
is present, the payload is downloaded into `data` first; response
frames on the wire leave the Wrapper name empty, so the wrapper is
always re-encoded with the name set). Since the 2026-12-09 rule
revision (see DESIGN.md), `data/raw/` is committed to this repo:
a .bin can only be obtained by connecting to Majsoul with the
account's own credentials, and the files are small (~50 KB each,
~15 KB gzipped). Analysis results stay local.

Verified live for uuid `261208-526a9e7e-…`: saved 49,225 bytes
(48,778 bytes of record data, delivered inline, no `data_url`);
decoded head matches the requested uuid. The same run's listing
reported fetched 100 / added 0 / duplicates 100 (dedup against the
earlier collection), route `jp-1`, client_version_string
`WebGL_2022-0.16.299`, ~18s total. The Epsilon reviewer check
(P0 step 4) followed in a later run — see the next section.

## Slow fetch daemon — 1 record per 10 minutes (2026-12-09)

After the batch runs, the user chose the gentlest possible pace for
the remaining records: `scripts/fetch_slow.py` is a standalone
daemon (no agent per fetch) that takes ONE `fetchGameRecord` every
600 s, keeping the session alive with `Lobby.heatbeat` every ~45 s.
At most 100 fetches per login (P0 rule); the next session starts
after a normal 600 s wait, so the remaining 196 records take ~33 h.
New `.bin` files are committed + pushed (data/raw/ only) after
every 10 records. A transport drop just ends the session and the
daemon resumes after the wait; a restriction signal (429 /
throttling, error 151 after login, auth rejection, ≥3 consecutive
fetch errors, connection refusals, or a login failure at session
start) writes `data/fetch_stop.json` and stops the daemon for
good. An hourly goal-owned watchdog cron restarts the daemon if
the VM was replaced, and reports a stop marker or completion
(198/198) to the user.

### 2026-12-09 17:21 JST stop — pre-login discovery break, not regulation

The daemon stopped twice on the same failure: `MajsoulError:
discovery fetch failed (IncompleteRead)` while fetching the static
discovery files (version.json / liqi.json), before any login — first
in the 06:01 batch run, then in the watchdog's 17:21 restart. No
429 / 151 / auth rejection occurred in either case, and a manual
single fetch minutes after the first failure succeeded in ~10 s,
so both were transient drops by this VM's egress proxy, not server
regulation. The daemon nevertheless treated any session-start
failure as a restriction stop, and the watchdog had already removed
itself, so nothing was left running. Fix (uncommitted in the
working tree, 2026-12-09 evening): `mlc/majsoul.py::_get_json`
retries transient transport errors (IncompleteRead etc.) up to 3
attempts with 10 s / 20 s backoff, and `scripts/fetch_slow.py`
treats a pre-login discovery-transport failure as "no login was
attempted" — it waits one interval and retries the session, stopping
only after 3 such failures in a row (`discovery_transport_repeated`).
Real login failures (auth rejection, 151, 429) still stop at once.
Resume requires deleting `data/fetch_stop.json`, restarting the
daemon, and re-creating the hourly watchdog cron.

### 2026-12-10 — curl fallback for truncated discovery reads

The urllib retries were not enough: the egress proxy truncated the
~12.6 MB `resversion{version}.json` with IncompleteRead on 9
consecutive tries (and `liqi.json`, ~287 KB, once), while curl
fetched both files completely in seconds (resversion: full
12,688,057 bytes in ~4.5 s). `_get_json` now falls back to curl
(`curl -s --fail --max-time 120`, same proxy env) for the same URL
once the urllib retry loop is exhausted on a transient error; if
curl also fails, the original `MajsoulError` is raised unchanged.
Verified live 2026-12-10: `_discover()` succeeded twice in a row
(pre-login only).

Verified that the reviewer reads the saved `.bin`. **P0 criterion
met** (details below).

### Why the reviewer is the official release jar, not a source build

- Reference source: `KoutaChan/Epsilon` cloned at commit
  `107d297de7495ccc34b1bea1c05ca1691a89c0bc` (kept outside this repo
  under `~/workspace/epsilon-runtime/`).
- This VM's egress proxy stalls Java TLS (ClientHello sent, no
  ServerHello) while curl works fine, so Maven dependencies were
  pre-seeded with curl into `~/.m2/repository` and the build was run
  offline (~170 artifacts over ~91 loop iterations; local repo
  ~18 MB). Plugin and dependency resolution completed this way.
- The source build then hit a hard blocker: Epsilon compiles against
  the author's DJL fork (`ai.djl` / `ai.djl.pytorch`
  `0.40.7-rocm-SNAPSHOT`), published only to GitHub Packages.
  GitHub Packages requires a token with `read:packages` scope; the
  token available in this environment does not have it (HTTP 401).
  Substituting upstream DJL releases (0.41.0 / 0.40.0) does not
  work: the fork adds engine APIs (`PtEvent`, `PtStream`,
  `PtMemoryStats`, …) that `epsilon-agent` uses and upstream does
  not have, so compilation fails.
- Route taken: the official Epsilon release `epsilon-prism-v760`
  ships `Epsilon-AI-Reviewer-Setup-win-x64.exe`, whose SHA256 was
  verified against the release's `SHA256SUMS.txt`. The installer
  bundles the shaded reviewer jar (`Main-Class:
  com.epsilon.reviewer.Main`, fork DJL included); that jar was
  extracted and is what runs here, on Temurin JDK 21.0.13.1+2
  (tarball on the persistent volume — the apt-installed JDK was
  wiped by an environment restart). The installer's Windows
  natives are not used; record loading does not need them.

### Run setup

- Catalog: the release jar rejects the newer source format
  (`defaultModels` unknown field), so the release's own bundled
  catalog format is used (`defaultModel`, per-model `sha256`).
  Model: `epsilon-prism`, revision `v760`, device cpu. The
  checkpoint is byte-identical (weights/model hashes) to the
  separately downloaded `epsilon-prism-v760` model whose SHA256 was
  verified in the earlier run.
- This release's CLI takes the options directly (no `serve`
  subcommand — that syntax belongs to the newer source):
  `java -jar epsilon-reviewer.jar --host 127.0.0.1 --port 8080
  --origin http://127.0.0.1:8080 --models <catalog> --data-dir
  <dir>`, started in the background with nohup. The owner key is in
  `secrets/reviewer_owner.key` (mode 600, gitignored) and is sent
  as the `epsilon_reviewer_owner` cookie; its value is never logged
  or committed.

### Results

- `GET /api/models` → 200: `epsilon-prism` v760 listed with
  `"available": true`.
- `POST /api/records` with the saved
  `data/raw/261208-526a9e7e-….bin` (49,225 bytes) → **HTTP 200 in
  ~1 s**; response `record.source` = **`majsoul`**,
  `record.names` = **4 names**, and the account's own nickname
  (PlateUp!) is among them. Criterion from the P0 doc §4 is met;
  with this, all P0 items are verified.
- Disk: the runtime tree (`~/workspace/epsilon-runtime`, incl. JDK,
  installer, extracted app, Maven cache) is ~1.6 GB on the home
  volume (150 GB, ~5% used); the root overlay (7.5 GB) is at ~3%.
- Persistence: the reviewer process runs under nohup on this VM
  only. It does **not** survive VM replacement and must be
  relaunched (a `run-reviewer.sh` sits in the runtime dir). All
  reviewer artifacts live outside this repo; nothing from
  `secrets/` or the runtime tree is committed (`data/raw/` is
  committed per the 2026-12-09 rule revision).

## Slow-fetch daemon deaths and the systemd fix (2026-12-11)

The 1-per-10-min daemon (`scripts/fetch_slow.py`) kept dying, holding
the pace to ~1 fetch/hour under the hourly watchdog. Log analysis
(`logs/fetch_slow.log`, UTC timestamps) showed two distinct killers:

- **Cron-session teardown.** Daemons started by the hourly watchdog
  cron with plain `nohup ... &` received SIGTERM 8-109 s after start
  (right as the cron worker finished), fetching exactly 1 record.
  `setsid` escaped the process-group SIGTERM but cron-started
  daemons still died silently within ~10 min.
- **VM replacement.** Chat-started daemons lived 10-60 min, fetching
  at pace, then died silently (no signal line). The VM is replaced
  frequently (boot time was 12 min before this investigation); the
  home directory persists, processes and `/etc` do not.

Fix: run the daemon as a **systemd system service**
(`scripts/majsoul-fetch-slow.service`, installed to
`/etc/systemd/system/`). Verified: systemd restarts the process
after SIGKILL (`Restart=on-failure`), while
`RestartPreventExitStatus=3 4` keeps it from restarting after a
restriction stop (exit 3) or duplicate-instance refusal (exit 4);
graceful stops exit 0. The daemon also refuses to start when
`data/fetch_user_stop` exists (user-ordered stop marker).

Two environment traps found while doing this:

- Services do not inherit the agent shell's proxy environment.
  Without `EnvironmentFile=/etc/environment` (egress proxy + CA
  bundle), discovery TLS fails under systemd.
- `_resource_version()` silently fell back to the stale hardcoded
  `0.16.213` when the MajsoulData snapshot fetch failed transiently,
  and the lobby rejected the login with error 151
  (ERR_CLIENT_VERSION) — indistinguishable from a restriction stop.
  It now caches the last good version in
  `data/.resource_version_cache` and prefers the cache over the
  hardcoded fallback. With the correct `0.16.299`, login succeeded
  immediately after the 151.

The watchdog cron (30 min interval) now only covers VM replacement:
it reinstalls the unit from `scripts/` and starts the service,
unless `data/fetch_user_stop` exists.

# Majsoul listing client — implementation & live verification (2026-12-09)

Step 1's listing source `majsoul` is implemented in `mlc/majsoul.py` and
wired into `mlc/cli.py` (the old `not_applicable` branch is gone).
`data/index.json` records the honest live status of the last run.

## Implementation

- Deps live in the repo-local `.venv` (gitignored): `protobuf` +
  `websocket-client`. `mlc/majsoul.py` falls back to the `.venv`
  site-packages, so the daily cron's system `python3 -m mlc.cli step1`
  works unchanged.
- No generated protobuf code is vendored: the client builds minimal
  dynamic descriptors in code for the ~26 messages it uses, with field
  numbers taken from the server's own current `liqi.json`. Before every
  login it re-checks those numbers against the freshly fetched live
  `liqi.json` (`_check_liqi`) and refuses to run on drift.
- This VM's egress goes through an HTTP CONNECT proxy (`*_proxy` env);
  the WebSocket connect passes those proxy options through. Values are
  never logged.
- Credentials are loaded only via `mlc.auth.load_login_secret()`
  (see docs/TOKEN.md). No secret value is printed, logged, or committed.

## Login flow (as implemented)

1. Discovery: `version.json` → `resversion*.json` → `config.json`
   (player gateways) + the server's `liqi.json` for the drift check.
   The legacy manifest version is used ONLY for endpoint discovery.
2. Versions (three distinct ones — confusing them causes error 151):
   - RPC resource version: fetched from MajsoulData's maintained
     WebGL version JSON (observed `0.16.299` on 2026-12-09; pinned
     fallback constant in code), sent as
     `client_version_string = "WebGL_2022-<resource>"` and as
     `client_version.resource`.
   - Unity product version: read from the official game page's
     `productVersion` (observed `4.0.18`), sent as `client_version.package`.
3. Route handshake on the gateway from the secret:
   `Route.requestConnection{type:1, route_id, timestamp (s), platform:"Web"}`
   then `Route.heartbeat{platform:11}` (best effort) and
   `Lobby.heatbeat`. The route_id is resolved from the gateway's own
   `api/clientgate/routes` (jpgsbk ⇒ `jp-2`).
   - **`platform` (field 6, string) is not in the shipped liqi.json** but
     the live client sends it; without it the gateway does not register
     the connection and every Lobby call is answered as if from an
     outdated client (login → 151). Evidence: auto-naga's client, which
     patches this field into its descriptor, plus the live runs below.
   - `ResRequestConnection.result` was `1` in every observed run,
     including the run where registration demonstrably took effect;
     its semantics are undocumented and working clients ignore it, so
     it is recorded in failure reasons but does not abort login.
4. Yostar auth, variants tried once each on the one connection:
   a) `oauth2Auth{type:22, code:<token>, uid}` → `oauth2Check` →
      `oauth2Login` (the current flow per mahjong-bot);
   b) `oauth2Check{type:22, access_token:<token>}` → `oauth2Login`
      (direct access-token path);
   c) same as (a) with legacy type 7.
   `oauth2Login` carries the WebGL device payload, `tag:"jp"`,
   `gen_access_token:false`. Then `loginBeat` + `loginSuccess`
   (best effort).
5. Listing: `Lobby.fetchGameRecordList{type:2 (RANK)}`, paginated by
   30 up to `limit_per_run` (100). Records are normalized to the same
   shape as the amae source (uuid, paipu URL with account_id,
   start/end time, mode_id, own nickname/score/rank, players) and
   merged into `data/games.jsonl` by the existing store.

## Live verification (2026-12-09, 6 connections total, no retries)

- Attempts with a stale version string and no route registration:
  every auth call → **151** (the generic "outdated client" answer).
- After the version fixes, `requestConnection` was isolated as the
  failing step (nonzero `result`, auth still 151).
- Final run, with the `platform` field added: the 151 wall is gone.
  The server reached the credential stage and answered precisely:
  - `oauth2Auth` (type 22 and type 7) → **110 ERR_OAUTH2_FAILED**
  - `oauth2Check` (type 22, stored token as access token) →
    **109 ERR_OAUTH2_EXPIRED**
- Conclusion: the client implementation is correct up to credential
  validity; **the stored token is expired**. It was captured at
  2026-12-09 00:48 JST and already expired when tested under an hour
  later — these tokens appear to be short-lived and/or bound to the
  capturing client session. Listing therefore stays `blocked` in
  `data/index.json` with the exact server errors recorded.

## To unblock

Capture a **fresh** login token while logged in to the web client and
replace `secrets/majsoul.json` (same procedure as docs/TOKEN.md),
then run `python3 -m mlc.cli step1` promptly — ideally within the
same client session. No code change is needed. The daily cron will
pick the source up automatically; expect it to report `blocked`
(109/110) again whenever the stored token has aged out, which is the
honest status until a longer-lived login route exists.

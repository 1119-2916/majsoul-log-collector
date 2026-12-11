"""Majsoul (雀魂) Lobby API client — Step 1 listing source.

Talks the liqi protocol (protobuf `Wrapper` frames over WebSocket) directly
to the JP gateway, logs in with the Yostar credentials from
secrets/majsoul.json (via mlc.auth), and lists the account's own ranked
game records via Lobby.fetchGameRecordList. Records are normalized to the
same shape as mlc.listing.normalize (the amae-koromo source).

Login flow (working flow, verified live 2026-12-09; the Yostar SDK
signing construction follows the public Soulless reimplementation):
  1. Discovery (all values derived live, nothing hardcoded):
     version.json -> version + code; index.html -> productVersion;
     {code}/config.json -> gateway hosts + Yostar PID;
     resversion{version}.json -> liqi.json prefix
  2. GET liqi.json -> verify the Lobby methods and field numbers used
     here (fail loudly on protocol drift instead of sending garbage)
  3. Yostar quick-login (HTTP): POST jp-sdk-api.yostarplat.com
     /user/quick-login with a signed Authorization header built from the
     stored Yostar uid/token/device_id. The stored token is NOT a game
     access token (using it as one yields 109 ERR_OAUTH2_EXPIRED); the
     quick-login exchange returns a FRESH UserInfo ID + Token per run,
     so the stored Yostar credentials are the long-lived part.
  4. Gateway selection: GET {gateway}/api/clientgate/routes -> pick a
     wss://{domain}/gateway endpoint from the returned list
  5. WSS connect (Origin https://game.mahjongsoul.com), Route handshake:
     Route.requestConnection + Route.heartbeat, then Lobby.heatbeat
     (without the route handshake the lobby answers auth calls with
     error 151 — mahjong-bot PROTOCOL.md, 2026)
  6. oauth2Auth{type 21, code: fresh Token, uid: fresh ID} ->
     access_token; oauth2Check{type 21} -> oauth2Login{type 21}
  7. Lobby.loginBeat + Lobby.loginSuccess
  8. fetchGameRecordList{start, count, type=2 (RANK)} paginated

Secret values are never printed or logged. Only statuses/counts leave here.
"""
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid as uuidlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://game.mahjongsoul.com/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36")
# RPC resource/code version of the Unity WebGL client (NOT the legacy
# manifest version from version.json — confusing the two makes the lobby
# reject every auth call with error 151). Maintained snapshot:
RESOURCE_VERSION_URL = ("https://raw.githubusercontent.com/4n3u/MajsoulData/"
                        "main/data/client/docs_version/version.json")
FALLBACK_RESOURCE_VERSION = "0.16.213"  # default; cfg["resource_version"] overrides
OAUTH_YOSTAR_QUICK = 21  # oauth type for a Yostar quick-login session
QUICK_LOGIN_URL = "https://jp-sdk-api.yostarplat.com/user/quick-login"
FALLBACK_SDK_VERSION = "4.16.2"  # Yostar SDK version (Soulless snapshot)
# Yostar SDK request signing: Sign = uppercase MD5(JSON(Head) +
# JSON(body) + salt), compact JSON, Head key order Region, PID,
# Channel, Platform, Version, Lang, DeviceID, UID, Token, Time. The
# salt is a constant shipped in the official SDK (reproduced in the
# open-source Soulless client, lib/soulless/auth/yostar.ex) but is NOT
# hardcoded here: it is read from secrets/majsoul.json ("salt" field)
# via mlc.auth, and the client fails cleanly if it is absent. The
# construction was verified locally against a captured Head/Sign pair
# before any live use (see docs/MAJSOUL_CLIENT.md).
RECORD_TYPE_RANK = 2  # MajsoulPaipuAnalyzer TYPES: 0 ALL, 1 FRIEND, 2 RANK, 4 MATCH, 100 COLLECT
PAGE_SIZE = 30
RPC_TIMEOUT = 15


class MajsoulError(Exception):
    """Non-secret failure description safe to store in data/index.json."""


# ---------------------------------------------------------------- deps
def _load_deps():
    """Import protobuf + websocket-client, falling back to the repo .venv."""
    try:
        import google.protobuf  # noqa: F401
        import websocket  # noqa: F401
        return
    except ImportError:
        pass
    for sp in sorted((ROOT / ".venv" / "lib").glob("python*/site-packages")):
        sys.path.insert(0, str(sp))
    try:
        import google.protobuf  # noqa: F401
        import websocket  # noqa: F401
    except ImportError as e:
        raise MajsoulError(
            "majsoul client dependencies missing (protobuf/websocket-client); "
            "create .venv and install them") from e


# ------------------------------------------------------- proto (minimal)
# Field numbers verified against the live liqi.json on 2026-12-09 and
# re-checked at runtime by _check_liqi() before any login attempt.
_MESSAGES = {
    # name: {field: (number, type, label, type_name)}
    "Wrapper": {"name": (1, "string", None, None), "data": (2, "bytes", None, None)},
    "Error": {"code": (1, "uint32", None, None), "message": (6, "string", None, None)},
    "ReqHeatBeat": {"no_operation_counter": (1, "uint32", None, None)},
    "ResCommon": {"error": (1, "message", None, "Error")},
    "ReqOauth2Auth": {"type": (1, "uint32", None, None), "code": (2, "string", None, None),
                      "uid": (3, "string", None, None),
                      "client_version_string": (4, "string", None, None)},
    "ResOauth2Auth": {"error": (1, "message", None, "Error"),
                      "access_token": (2, "string", None, None)},
    "ReqOauth2Check": {"type": (1, "uint32", None, None),
                       "access_token": (2, "string", None, None)},
    "ResOauth2Check": {"error": (1, "message", None, "Error"),
                       "has_account": (2, "bool", None, None)},
    "ClientDeviceInfo": {
        "platform": (1, "string", None, None), "hardware": (2, "string", None, None),
        "os": (3, "string", None, None), "os_version": (4, "string", None, None),
        "is_browser": (5, "bool", None, None), "software": (6, "string", None, None),
        "sale_platform": (7, "string", None, None),
        "hardware_vendor": (8, "string", None, None),
        "model_number": (9, "string", None, None),
        "screen_width": (10, "uint32", None, None),
        "screen_height": (11, "uint32", None, None),
        "user_agent": (12, "string", None, None),
        "screen_type": (13, "uint32", None, None)},
    "ClientVersionInfo": {"resource": (1, "string", None, None),
                          "package": (2, "string", None, None)},
    "ReqOauth2Login": {
        "type": (1, "uint32", None, None), "access_token": (2, "string", None, None),
        "reconnect": (3, "bool", None, None),
        "device": (4, "message", None, "ClientDeviceInfo"),
        "random_key": (5, "string", None, None),
        "client_version": (6, "message", None, "ClientVersionInfo"),
        "gen_access_token": (7, "bool", None, None),
        "currency_platforms": (8, "uint32", "repeated", None),
        "version": (9, "uint32", None, None),
        "client_version_string": (10, "string", None, None),
        "tag": (11, "string", None, None)},
    "ResLogin": {"error": (1, "message", None, "Error"),
                 "account_id": (2, "uint32", None, None),
                 "access_token": (6, "string", None, None)},
    "ReqGameRecordList": {"start": (1, "uint32", None, None),
                          "count": (2, "uint32", None, None),
                          "type": (3, "uint32", None, None)},
    "ReqGameRecord": {"game_uuid": (1, "string", None, None),
                      "client_version_string": (2, "string", None, None)},
    "ResGameRecord": {"error": (1, "message", None, "Error"),
                      "head": (3, "message", None, "RecordGame"),
                      "data": (4, "bytes", None, None),
                      "data_url": (5, "string", None, None)},
    "ReqRequestConnection": {"type": (2, "uint32", None, None),
                             "route_id": (3, "string", None, None),
                             "timestamp": (4, "uint64", None, None),
                             # NOT in the shipped liqi.json, but the live
                             # client sends it and the gateway refuses to
                             # register the connection without it
                             # (result=1, then every Lobby call -> 151).
                             # Field id/type per auto-naga's client patch.
                             "platform": (6, "string", None, None)},
    "ResRequestConnection": {"error": (1, "message", None, "Error"),
                             "timestamp": (2, "uint64", None, None),
                             "result": (3, "uint32", None, None)},
    "ReqHeartbeat": {"delay": (1, "uint32", None, None),
                     "no_operation_counter": (2, "uint32", None, None),
                     "platform": (3, "uint32", None, None),
                     "network_quality": (4, "uint32", None, None)},
    "ResHeartbeat": {"error": (1, "message", None, "Error")},
    "ReqLoginBeat": {"contract": (1, "string", None, None)},
    "ReqCommon": {},
    "ResGameRecordList": {"error": (1, "message", None, "Error"),
                          "total_count": (2, "uint32", None, None),
                          "record_list": (3, "message", "repeated", "RecordGame")},
    "RecordGame": {"uuid": (1, "string", None, None),
                   "start_time": (2, "uint32", None, None),
                   "end_time": (3, "uint32", None, None),
                   "config": (5, "message", None, "GameConfig"),
                   "accounts": (11, "message", "repeated", "RecordGame.AccountInfo"),
                   "result": (12, "message", None, "GameEndResult")},
    "RecordGame.AccountInfo": {"account_id": (1, "uint32", None, None),
                               "seat": (2, "uint32", None, None),
                               "nickname": (3, "string", None, None)},
    "GameConfig": {"category": (1, "uint32", None, None),
                   "meta": (3, "message", None, "GameMetaData")},
    "GameMetaData": {"room_id": (1, "uint32", None, None),
                     "mode_id": (2, "uint32", None, None),
                     "contest_uid": (3, "uint32", None, None)},
    "GameEndResult": {"players": (1, "message", "repeated", "GameEndResult.PlayerItem")},
    "GameEndResult.PlayerItem": {"seat": (1, "uint32", None, None),
                                 "total_point": (2, "int32", None, None),
                                 "part_point_1": (3, "int32", None, None),
                                 "part_point_2": (4, "int32", None, None),
                                 "grading_score": (5, "int32", None, None)},
}
_METHODS = {  # "Service.method" -> (request type, response type)
    "Route.requestConnection": ("ReqRequestConnection", "ResRequestConnection"),
    "Route.heartbeat": ("ReqHeartbeat", "ResHeartbeat"),
    "Lobby.heatbeat": ("ReqHeatBeat", "ResCommon"),
    "Lobby.oauth2Auth": ("ReqOauth2Auth", "ResOauth2Auth"),
    "Lobby.oauth2Check": ("ReqOauth2Check", "ResOauth2Check"),
    "Lobby.oauth2Login": ("ReqOauth2Login", "ResLogin"),
    "Lobby.loginBeat": ("ReqLoginBeat", "ResCommon"),
    "Lobby.loginSuccess": ("ReqCommon", "ResCommon"),
    "Lobby.fetchGameRecordList": ("ReqGameRecordList", "ResGameRecordList"),
    "Lobby.fetchGameRecord": ("ReqGameRecord", "ResGameRecord"),
}
_TYPE_ENUM = {"string": 9, "bytes": 12, "uint32": 13, "uint64": 4,
              "int32": 5, "bool": 8}


def _build_classes():
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
    fdp = descriptor_pb2.FileDescriptorProto()
    fdp.name = "mlc_liqi_min.proto"
    fdp.package = "lq"
    fdp.syntax = "proto3"
    by_parent = {}
    for full_name, fields in _MESSAGES.items():
        by_parent.setdefault(full_name, fields)
    # top-level messages; nested ones are attached to their parent below
    nested_of = {}
    for full_name in _MESSAGES:
        if "." in full_name:
            parent, child = full_name.rsplit(".", 1)
            nested_of.setdefault(parent, []).append((child, full_name))

    def fill(msg_proto, fields):
        for fname, (num, ftype, label, type_name) in fields.items():
            f = msg_proto.field.add()
            f.name = fname
            f.number = num
            f.label = 3 if label == "repeated" else 1  # LABEL_REPEATED / LABEL_OPTIONAL
            if ftype == "message":
                f.type = 11  # TYPE_MESSAGE
                f.type_name = ".lq." + type_name
            else:
                f.type = _TYPE_ENUM[ftype]
        return msg_proto

    def add_message(parent_proto_list, full_name):
        fields = by_parent[full_name]
        mp = parent_proto_list.add()
        mp.name = full_name.rsplit(".", 1)[-1]
        fill(mp, fields)
        for child, child_full in nested_of.get(full_name, []):
            add_message(mp.nested_type, child_full)
        return mp

    for full_name in _MESSAGES:
        if "." not in full_name:
            add_message(fdp.message_type, full_name)
    pool = descriptor_pool.DescriptorPool()
    pool.Add(fdp)
    classes = {}
    for full_name in _MESSAGES:
        desc = pool.FindMessageTypeByName("lq." + full_name)
        try:
            classes[full_name] = message_factory.GetMessageClass(desc)
        except AttributeError:  # older protobuf
            classes[full_name] = message_factory.MessageFactory(pool).GetPrototype(desc)
    return classes


_CLASSES = None


def _classes():
    global _CLASSES
    if _CLASSES is None:
        _CLASSES = _build_classes()
    return _CLASSES


# ------------------------------------------------------------- discovery
# Transport-level failures while fetching the static discovery files
# (version.json / liqi.json / config.json / routes). These happen
# BEFORE any login, so they carry no account risk — but this VM's
# egress proxy drops such reads (IncompleteRead, twice on
# 2026-12-09: 06:01 and 17:21 JST). Retry them briefly instead of
# failing the whole run on one dropped read; a bad payload (JSON
# decode / missing key) is not transient and still fails at once.
_TRANSIENT_DISCOVERY_ERRORS = (
    http.client.HTTPException,  # IncompleteRead, RemoteDisconnected, ...
    urllib.error.URLError,
    TimeoutError,
    ConnectionError,
    OSError,
)
_DISCOVERY_ATTEMPTS = 3
_DISCOVERY_BACKOFF_SEC = (10, 20)


def _get_json_via_curl(url):
    """Fetch `url` with curl (same proxy env) and parse the JSON body.

    Fallback for when the urllib retry loop is exhausted: this VM's
    egress proxy truncates large urllib reads — on 2026-12-10 the
    ~12.6 MB resversion manifest failed with IncompleteRead on 9
    consecutive urllib tries (and liqi.json truncated once), while
    curl fetched both files completely in seconds. Raises
    MajsoulError on any curl/parse failure."""
    try:
        proc = subprocess.run(
            ["curl", "-s", "--fail", "--max-time", "120",
             "-A", UA, url],
            capture_output=True, timeout=130)
    except Exception as e:
        raise MajsoulError(
            f"curl discovery fetch failed ({type(e).__name__})") from e
    if proc.returncode != 0:
        raise MajsoulError(
            f"curl discovery fetch failed (exit {proc.returncode})")
    try:
        return json.loads(proc.stdout.decode("utf-8"))
    except Exception as e:
        raise MajsoulError(
            f"curl discovery fetch failed ({type(e).__name__})") from e


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    last = None
    for attempt in range(_DISCOVERY_ATTEMPTS):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode("utf-8"))
        except _TRANSIENT_DISCOVERY_ERRORS as e:
            last = e
            if attempt + 1 < _DISCOVERY_ATTEMPTS:
                time.sleep(_DISCOVERY_BACKOFF_SEC[attempt])
                continue
            # urllib retries exhausted on a transient error: fall back
            # to curl for the same URL (see _get_json_via_curl). If
            # curl also fails, surface the original urllib failure.
            try:
                return _get_json_via_curl(url)
            except MajsoulError:
                raise MajsoulError(
                    f"discovery fetch failed ({type(e).__name__})") from e
        except Exception as e:
            raise MajsoulError(
                f"discovery fetch failed ({type(e).__name__})") from e
    raise MajsoulError(
        f"discovery fetch failed ({type(last).__name__})") from last


def _discover():
    """Return (liqi_json dict, legacy manifest version, config dict).

    The manifest version is used ONLY for endpoint discovery
    (resversion/config/routes), never as an RPC version."""
    ver = _get_json(BASE + "version.json")
    version = ver["version"]
    res = _get_json(f"{BASE}resversion{version}.json")
    prefix = res["res"]["res/proto/liqi.json"]["prefix"]
    liqi = _get_json(f"{BASE}{prefix}/res/proto/liqi.json")
    code_dir = (ver.get("code") or "").split("/")[0]
    config = _get_json(f"{BASE}{code_dir}/config.json") if code_dir else {}
    return liqi, version, config


def _randv():
    """clientgate cache-buster, mirroring the web client's
    Date.now() + floor(random * Date.now()) construction."""
    import random
    now_ms = int(time.time() * 1000)
    return str(now_ms + int(random.random() * now_ms))


def _discover_routes(config, version):
    """Return [(route_id, wss_url), ...] from the clientgate routes list
    of the first reachable gateway in config.json (ordered as the
    server orders them). Raises MajsoulError if no gateway answers."""
    gateways = []
    for ip in config.get("ip") or []:
        for gw in ip.get("gateways") or []:
            if gw.get("url"):
                gateways.append(gw["url"])
    errors = []
    for gw in gateways:
        try:
            data = _get_json(
                f"{gw}/api/clientgate/routes?platform=Web"
                f"&version={version}&lang=jp&randv={_randv()}")
        except MajsoulError as e:
            errors.append(str(e))
            continue
        routes = (data.get("data") or {}).get("routes") or []
        out = []
        for r in sorted(routes, key=lambda r: r.get("order", 0)):
            if r.get("ssl") and r.get("domain") and r.get("id"):
                host = r["domain"].split(":")[0]
                out.append((r["id"], f"wss://{host}/gateway"))
        if out:
            return out
        errors.append("routes list empty")
    raise MajsoulError("clientgate routes discovery failed: "
                       + "; ".join(errors))


# --------------------------------------------------------- quick-login
def _yostar_sign(head, body_str, salt):
    """Yostar SDK Authorization Sign for a Head dict + raw body string.
    Key order of `head` is significant: Region, PID, Channel, Platform,
    Version, Lang, DeviceID, UID, Token, Time (insertion order)."""
    head_str = json.dumps(head, separators=(",", ":"), ensure_ascii=False)
    return hashlib.md5(
        (head_str + body_str + salt).encode("utf-8")).hexdigest().upper()


def _quick_login(secret, pid, sdk_version):
    """Exchange the stored Yostar credentials for a fresh session via
    /user/quick-login. Returns (user_id str, fresh token). The fresh
    values are secrets too: never logged, only passed to oauth2Auth.
    The stored uid/token are NOT overwritten with the response."""
    salt = secret.get("salt")
    if not salt:
        raise MajsoulError(
            "sign salt not set in secrets/majsoul.json (\"salt\" field)")
    stored_head = secret.get("source_head") or {}
    head = {
        "Region": stored_head.get("Region", "JP"),
        "PID": pid or stored_head.get("PID", "JP-MJ"),
        "Channel": stored_head.get("Channel", "web"),
        "Platform": stored_head.get("Platform", "pc"),
        "Version": sdk_version,
        "Lang": stored_head.get("Lang", "ja"),
        "DeviceID": secret["device_id"],
        "UID": str(secret["uid"]),
        "Token": secret["token"],
        "Time": int(time.time()),
    }
    body_str = "{}"
    auth = json.dumps(
        {"Head": head, "Sign": _yostar_sign(head, body_str, salt)},
        separators=(",", ":"), ensure_ascii=False)
    req = urllib.request.Request(
        QUICK_LOGIN_URL, data=body_str.encode("utf-8"), method="POST",
        headers={"User-Agent": UA, "Content-Type": "application/json",
                 "Authorization": auth})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        raise MajsoulError(
            f"quick-login request failed ({type(e).__name__})") from e
    if resp.get("Code") != 200:
        raise MajsoulError(
            f"quick-login rejected: Code={resp.get('Code')} "
            f"Msg={resp.get('Msg')!r}")
    info = (resp.get("Data") or {}).get("UserInfo") or {}
    if info.get("ID") is None or not info.get("Token"):
        raise MajsoulError("quick-login response missing UserInfo ID/Token")
    return str(info["ID"]), info["Token"]


_RESOURCE_VERSION_CACHE = (Path(__file__).resolve().parent.parent
                           / "data" / ".resource_version_cache")


def _resource_version():
    """Current client resource version for client_version_string.

    A transient failure fetching the snapshot must NOT silently fall
    back to the stale FALLBACK_RESOURCE_VERSION: the lobby rejects a
    stale version at oauth2Auth with error 151, which looks like a
    restriction stop (observed 2026-12-11). Cache the last good
    value on disk and prefer it over the hardcoded fallback."""
    try:
        data = _get_json(RESOURCE_VERSION_URL)
        v = data.get("version")
        if isinstance(v, str) and v:
            try:
                _RESOURCE_VERSION_CACHE.write_text(v, encoding="utf-8")
            except OSError:
                pass
            return v
    except Exception:
        pass
    try:
        cached = _RESOURCE_VERSION_CACHE.read_text(
            encoding="utf-8").strip()
        if cached:
            return cached
    except OSError:
        pass
    return FALLBACK_RESOURCE_VERSION


def _product_version():
    """Unity productVersion from the official game page (source of truth)."""
    try:
        req = urllib.request.Request(BASE, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            html = r.read().decode("utf-8", "replace")
        m = re.search(r'productVersion:\s*"([^"]+)"', html)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None


# Fields the live client sends that the shipped liqi.json does not declare
# (see ReqRequestConnection.platform). Exempt from the drift check below.
_UNDOCUMENTED_FIELDS = {("ReqRequestConnection", "platform")}


def _check_liqi(liqi):
    """Verify live liqi.json still matches the field numbers used here."""
    try:
        lq = liqi["nested"]["lq"]["nested"]
    except Exception as e:
        raise MajsoulError("liqi.json has unexpected shape") from e
    for key, (req, res) in _METHODS.items():
        svc, m = key.split(".", 1)
        got = (lq.get(svc) or {}).get("methods", {}).get(m)
        if not got or got.get("requestType") != req or got.get("responseType") != res:
            raise MajsoulError(f"liqi protocol drift: {key} signature changed")
    for full_name, fields in _MESSAGES.items():
        node = lq
        parts = full_name.split(".")
        for p in parts[:-1]:
            node = node[p]["nested"]
        t = node.get(parts[-1])
        if t is None:
            raise MajsoulError(f"liqi protocol drift: type {full_name} missing")
        live = t.get("fields", {})
        for fname, (num, *_rest) in fields.items():
            if (full_name, fname) in _UNDOCUMENTED_FIELDS:
                continue  # sent by the live client, absent from liqi.json
            if live.get(fname, {}).get("id") != num:
                raise MajsoulError(
                    f"liqi protocol drift: {full_name}.{fname} id changed")


# ------------------------------------------------------------- connection
def _proxy_opts():
    """websocket-client proxy options from the standard *_proxy env vars
    (this VM's egress goes through an HTTP CONNECT proxy). Values are
    passed through to the library only, never logged."""
    raw = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
           or os.environ.get("all_proxy") or os.environ.get("ALL_PROXY"))
    if not raw:
        return {}
    u = urllib.parse.urlparse(raw)
    if not u.hostname:
        return {}
    opts = {"http_proxy_host": u.hostname,
            "http_proxy_port": u.port or 3128, "proxy_type": "http"}
    if u.username:
        opts["http_proxy_auth"] = (urllib.parse.unquote(u.username),
                                   urllib.parse.unquote(u.password or ""))
    return opts


class _Conn:
    def __init__(self, url):
        import websocket
        self._classes = _classes()
        self._index = 0
        self._inflight = {}
        try:
            self._ws = websocket.create_connection(
                url, header={"User-Agent": UA}, timeout=RPC_TIMEOUT,
                origin="https://game.mahjongsoul.com",
                **_proxy_opts())
        except Exception as e:
            raise MajsoulError(
                f"gateway connect failed ({type(e).__name__})") from e

    def close(self):
        try:
            self._ws.close()
        except Exception:
            pass

    def call(self, method, fields):
        req_name, res_name = _METHODS[method]
        cls = self._classes
        req = cls[req_name]()
        for k, v in fields.items():
            _set_field(req, k, v, cls)
        wrapper = cls["Wrapper"]()
        wrapper.name = ".lq." + method
        wrapper.data = req.SerializeToString()
        self._index += 1
        idx = self._index
        self._inflight[idx] = res_name
        frame = bytes([2, idx & 0xFF, (idx >> 8) & 0xFF]) + wrapper.SerializeToString()
        try:
            self._ws.send_binary(frame)
            while True:
                data = self._ws.recv()
                if isinstance(data, str):
                    data = data.encode()
                resp = self._decode(data)
                if resp is not None:
                    return resp
        except MajsoulError:
            raise
        except Exception as e:
            raise MajsoulError(
                f"{method}: transport error ({type(e).__name__})") from e

    def _decode(self, data):
        cls = self._classes
        if not data:
            return None
        mtype = data[0]
        if mtype == 1:  # server notification: no request index
            return None
        if mtype != 3 or len(data) < 3:
            return None
        idx = data[1] | (data[2] << 8)
        res_name = self._inflight.pop(idx, None)
        if res_name is None:
            return None
        wrapper = cls["Wrapper"]()
        wrapper.ParseFromString(data[3:])
        resp = cls[res_name]()
        resp.ParseFromString(wrapper.data)
        return resp


def _set_field(msg, name, value, cls):
    cur = getattr(msg, name)
    field = msg.DESCRIPTOR.fields_by_name[name]
    if field.is_repeated:
        cur.extend(value)
    elif field.type == 11:  # message
        full = field.message_type.full_name  # e.g. lq.ClientDeviceInfo
        sub = cls[full[len("lq."):]]()
        for k, v in value.items():
            _set_field(sub, k, v, cls)
        cur.CopyFrom(sub)
    else:
        setattr(msg, name, value)


def _err(resp, step):
    e = getattr(resp, "error", None)
    if e is not None and getattr(e, "code", 0):
        msg = getattr(e, "message", "") or ""
        raise MajsoulError(f"{step}: server error code {e.code}" +
                           (f" ({msg})" if msg else ""))


def _msg_to_dict(msg):
    out = {}
    for f in msg.DESCRIPTOR.fields:
        v = getattr(msg, f.name)
        if f.is_repeated:
            out[f.name] = [_msg_to_dict(x) if f.type == 11 else x for x in v]
        elif f.type == 11:
            out[f.name] = _msg_to_dict(v) if v.ByteSize() or _has_any(v) else {}
        else:
            out[f.name] = v
    return out


def _has_any(msg):
    return any(getattr(msg, f.name) for f in msg.DESCRIPTOR.fields)


# ----------------------------------------------------------------- login
_DEVICE = {
    "platform": "pc", "hardware": "pc", "os": "linux",
    "os_version": "linux", "is_browser": True, "software": "Chrome",
    "sale_platform": "web", "screen_width": 1920, "screen_height": 1080,
    "user_agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"),
    "screen_type": 2,
}


def _oauth2_login(conn, oauth_type, token_value, cvs, client_version):
    resp = conn.call("Lobby.oauth2Check",
                     {"type": oauth_type, "access_token": token_value})
    _err(resp, "oauth2Check")
    if not resp.has_account:
        raise MajsoulError("oauth2Check: has_account is false")
    resp = conn.call("Lobby.oauth2Login", {
        "type": oauth_type, "access_token": token_value, "reconnect": False,
        "device": _DEVICE, "random_key": str(uuidlib.uuid4()),
        "client_version": client_version, "gen_access_token": False,
        "currency_platforms": [1, 3, 5, 9, 12], "version": 0,
        "client_version_string": cvs, "tag": "jp"})
    _err(resp, "oauth2Login")
    if not resp.account_id:
        raise MajsoulError("oauth2Login: no account_id in response")
    return resp.account_id


def _login(conn, route_id, fresh_uid, fresh_token, cvs, client_version):
    """Return the logged-in account_id on an open connection.

    Route handshake first — without it the lobby answers auth calls
    with error 151 (mahjong-bot PROTOCOL.md, 2026) — then the Yostar
    quick-login session flow (oauth type 21): oauth2Auth with the FRESH
    ID/Token from /user/quick-login -> oauth2Check -> oauth2Login."""
    resp = conn.call("Route.requestConnection", {
        "type": 1, "route_id": route_id,
        "timestamp": int(time.time()), "platform": "Web"})
    _err(resp, "Route.requestConnection")
    # result semantics are undocumented (auto-naga's working client checks
    # only error.code), so a nonzero result does not abort the login.
    try:
        conn.call("Route.heartbeat", {
            "delay": 0, "no_operation_counter": 0, "platform": 11,
            "network_quality": 0})
    except MajsoulError:
        pass  # best effort only
    conn.call("Lobby.heatbeat", {"no_operation_counter": 0})
    r = conn.call("Lobby.oauth2Auth", {
        "type": OAUTH_YOSTAR_QUICK, "code": fresh_token,
        "uid": fresh_uid, "client_version_string": cvs})
    _err(r, "oauth2Auth")
    if not r.access_token:
        raise MajsoulError("oauth2Auth: empty access_token in response")
    account_id = _oauth2_login(conn, OAUTH_YOSTAR_QUICK, r.access_token,
                               cvs, client_version)
    for m, fields in (("Lobby.loginBeat", {"contract": uuidlib.uuid4().hex}),
                      ("Lobby.loginSuccess", {})):
        try:
            conn.call(m, fields)
        except MajsoulError:
            pass  # post-login notifications are best effort
    return account_id


# -------------------------------------------------------------- normalize
def normalize(record, cfg, my_account_id=None):
    """record: dict shaped like lq.RecordGame (snake_case, defaults present).
    Returns the same shape as mlc.listing.normalize."""
    from .paipu import paipu_url
    account_id = my_account_id or cfg.get("account_id")
    accounts = record.get("accounts") or []
    by_seat = {}
    result = record.get("result") or {}
    for p in result.get("players") or []:
        by_seat[p.get("seat")] = p
    players = []
    for a in accounts:
        rp = by_seat.get(a.get("seat")) or {}
        score = rp.get("total_point")
        if score is None:
            score = rp.get("part_point_1")
        players.append({"account_id": a.get("account_id"),
                        "nickname": a.get("nickname"), "score": score})
    mine = next((p for p in players
                 if str(p["account_id"]) == str(account_id)), None)
    rank = None
    if mine is not None and all(p["score"] is not None for p in players):
        order = sorted(range(len(players)),
                       key=lambda i: (-players[i]["score"], i))
        rank = order.index(players.index(mine)) + 1
    meta = (record.get("config") or {}).get("meta") or {}
    return {"uuid": record["uuid"], "source": "majsoul",
            "paipu_url": paipu_url(record["uuid"], cfg.get("account_id")),
            "mode_id": meta.get("mode_id") or None,
            "start_time": record.get("start_time") or None,
            "end_time": record.get("end_time") or None,
            "my_nickname": (mine or {}).get("nickname"),
            "my_score": (mine or {}).get("score"),
            "my_rank": rank, "players": players}


# ------------------------------------------------------------------ fetch
def fetch_one_record(conn, game_uuid, cvs):
    """P0 step 3: fetch one full game record on an already logged-in
    connection and save it under data/raw/<uuid>.bin as
    Wrapper{".lq.ResGameRecord", data} protobuf bytes (if the payload
    arrives via data_url it is downloaded into `data` first).
    Returns (relative_path, byte_size). Raw records contain other
    players' data: data/raw/ is gitignored and never committed."""
    resp = conn.call("Lobby.fetchGameRecord",
                     {"game_uuid": game_uuid, "client_version_string": cvs})
    _err(resp, "fetchGameRecord")
    if not resp.data and resp.data_url:
        req = urllib.request.Request(resp.data_url,
                                     headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                payload = r.read()
        except Exception as e:
            raise MajsoulError(
                f"fetchGameRecord: data_url download failed "
                f"({type(e).__name__})") from e
        if not payload:
            raise MajsoulError("fetchGameRecord: data_url returned empty")
        resp.data = payload
    if not resp.data:
        raise MajsoulError("fetchGameRecord: empty data in response")
    # Save in the P0 format: a Wrapper explicitly named
    # ".lq.ResGameRecord" (response frames on the wire leave the
    # Wrapper name empty, so always re-encode rather than copying the
    # raw frame bytes).
    cls = _classes()
    wrapper = cls["Wrapper"]()
    wrapper.name = ".lq.ResGameRecord"
    wrapper.data = resp.SerializeToString()
    raw = wrapper.SerializeToString()
    out_dir = ROOT / "data" / "raw"
    out_dir.mkdir(parents=True, exist_ok=True)
    final = out_dir / f"{game_uuid}.bin"
    tmp = out_dir / f"{game_uuid}.bin.tmp"
    tmp.write_bytes(raw)
    os.replace(tmp, final)
    return f"data/raw/{game_uuid}.bin", len(raw)


# Interval between fetchGameRecord calls in one run. Originally 3 s
# (P0 doc); the user raised it to 60 s on 2026-12-09 — be gentle with
# the game server. At 60 s a full 100-fetch run takes ~100 minutes.
FETCH_INTERVAL_SEC = 60


def fetch_raw_batch(cfg, uuids, on_result=None, info_out=None,
                    delay=FETCH_INTERVAL_SEC):
    """One login session; fetch raw records for `uuids` in order
    (P0 doc rules: at most 100 fetches per run, `delay` seconds
    between fetches, no re-login if the connection drops — the run
    aborts and the caller resumes the remainder in a fresh run).
    Uuids whose .bin already exists are reported as "skipped" and do
    not count against the 100. Per-uuid outcomes go to on_result (and
    the returned list) as {"uuid", "status", "bytes", "reason"} with
    status "ok" / "skipped" / "failed". Login failure raises
    MajsoulError / auth errors before any fetch happens."""
    results = []

    def emit(r):
        results.append(r)
        if on_result is not None:
            on_result(r)

    todo = []
    for u in uuids:
        if (ROOT / "data" / "raw" / f"{u}.bin").exists():
            emit({"uuid": u, "status": "skipped", "bytes": None,
                  "reason": None})
        else:
            todo.append(u)
    if not todo:
        return results
    if len(todo) > 100:
        raise MajsoulError(
            "fetch_raw_batch: more than 100 fetches in one run")
    conn, cvs, account_id = _open_session(cfg, info_out)
    consecutive_failures = 0
    try:
        for i, u in enumerate(todo):
            if i:
                time.sleep(delay)
            try:
                path, size = fetch_one_record(conn, u, cvs)
                emit({"uuid": u, "status": "ok", "bytes": size,
                      "reason": None})
                consecutive_failures = 0
            except MajsoulError as e:
                emit({"uuid": u, "status": "failed", "bytes": None,
                      "reason": str(e)})
                consecutive_failures += 1
                if "transport error" in str(e) or consecutive_failures >= 5:
                    raise MajsoulError(
                        f"fetch run aborted at {u}: {e}") from e
    finally:
        conn.close()
    return results


def _open_session(cfg, info_out=None):
    """Discovery + quick-login + gateway login. Returns
    (conn, client_version_string, account_id) with the connection
    open; the caller must close it. Raises MajsoulError /
    auth.SecretMissing / auth.SecretInvalid with non-secret reasons."""
    from . import auth
    _load_deps()
    secret = auth.load_login_secret()
    liqi, version, config = _discover()
    _check_liqi(liqi)
    # cfg["resource_version"] wins; otherwise the MajsoulData snapshot;
    # otherwise FALLBACK_RESOURCE_VERSION. A stale resource version (or
    # a wrong oauth type) surfaces as lobby error 151 at login.
    resource = cfg.get("resource_version") or _resource_version()
    cvs = f"WebGL_2022-{resource}"
    product = _product_version()
    client_version = {"resource": resource + ".W"}
    if product:
        client_version["package"] = product
    stored_head = secret.get("source_head") or {}
    sdk_version = stored_head.get("Version") or FALLBACK_SDK_VERSION
    pid = config.get("yostar_sdk_4_pid") or stored_head.get("PID")
    fresh_uid, fresh_token = _quick_login(secret, pid, sdk_version)
    try:
        endpoints = _discover_routes(config, version)
    except MajsoulError:
        endpoints = []
    if not endpoints:
        # Fallback: the gateway recorded with the secret; resolve its
        # route id from that host's own routes list.
        gw = secret.get("gateway") or auth.DEFAULT_GATEWAY
        host = urllib.parse.urlparse(gw).hostname or ""
        route_id = None
        try:
            data = _get_json(
                f"https://{host}/api/clientgate/routes?platform=Web"
                f"&version={version}&lang=jp&randv={_randv()}")
            for r in (data.get("data") or {}).get("routes") or []:
                if (r.get("domain") or "").split(":")[0] == host:
                    route_id = r.get("id")
                    break
        except MajsoulError:
            pass
        if not route_id:
            raise MajsoulError("no gateway endpoint could be resolved")
        endpoints = [(route_id, gw)]
    limit = cfg.get("limit_per_run", 100)
    conn = None
    account_id = None
    used_route = None
    errors = []
    for route_id, ws_url in endpoints[:2]:
        candidate = None
        try:
            candidate = _Conn(ws_url)
            account_id = _login(candidate, route_id, fresh_uid,
                                fresh_token, cvs, client_version)
            conn = candidate
            used_route = route_id
            break
        except MajsoulError as e:
            errors.append(f"{route_id}: {e}")
            if candidate is not None:
                candidate.close()
    if conn is None:
        raise MajsoulError("majsoul login failed: " + " | ".join(errors))
    if info_out is not None:
        info_out.update({"client_version_string": cvs,
                         "route_id": used_route,
                         "account_id": account_id})
    return conn, cvs, account_id


def fetch_game_records(cfg, p0_uuid=None, info_out=None):
    """Log in and return up to cfg['limit_per_run'] normalized records
    (newest first). Raises MajsoulError / auth.SecretMissing /
    auth.SecretInvalid with non-secret reasons."""
    conn, cvs, account_id = _open_session(cfg, info_out)
    limit = cfg.get("limit_per_run", 100)
    try:
        records = []
        start = 0
        while len(records) < limit:
            count = min(PAGE_SIZE, limit - len(records))
            resp = conn.call("Lobby.fetchGameRecordList",
                             {"start": start, "count": count,
                              "type": RECORD_TYPE_RANK})
            _err(resp, "fetchGameRecordList")
            page = [_msg_to_dict(r) for r in resp.record_list]
            if not page:
                break
            records.extend(page)
            start += len(page)
            if resp.total_count and start >= resp.total_count:
                break
        normalized = [normalize(r, cfg, my_account_id=account_id)
                      for r in records]
        if p0_uuid:
            # Same login session: P0 step 3 raw fetch for one uuid.
            path, size = fetch_one_record(conn, p0_uuid, cvs)
            if info_out is not None:
                info_out["p0_fetch"] = {"uuid": p0_uuid, "path": path,
                                        "bytes": size}
        return normalized
    finally:
        conn.close()

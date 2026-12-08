"""Majsoul (雀魂) Lobby API client — Step 1 listing source.

Talks the liqi protocol (protobuf `Wrapper` frames over WebSocket) directly
to the JP gateway, logs in with the Yostar credentials from
secrets/majsoul.json (via mlc.auth), and lists the account's own ranked
game records via Lobby.fetchGameRecordList. Records are normalized to the
same shape as mlc.listing.normalize (the amae-koromo source).

Login flow (checked against live server config + liqi.json on 2026-12-09,
and against amae-koromo-scripts / Soulless / InjusticeJudge):
  1. GET game.mahjongsoul.com/version.json + resversion -> liqi.json prefix
  2. GET liqi.json -> verify the Lobby methods and field numbers used here
     (fail loudly on protocol drift instead of sending garbage)
  3. WSS connect to the gateway from the secret
  4. Route handshake: Route.requestConnection + Route.heartbeat, then
     Lobby.heatbeat (without the route handshake the lobby answers auth
     calls with error 151 — mahjong-bot PROTOCOL.md, 2026)
  5. Yostar login (oauth type 22): oauth2Auth -> oauth2Check ->
     oauth2Login; variants: stored token used directly at oauth2Check,
     and the classic type 7 oauth2Auth flow
  6. Lobby.loginBeat + Lobby.loginSuccess
  7. fetchGameRecordList{start, count, type=2 (RANK)} paginated

Secret values are never printed or logged. Only statuses/counts leave here.
"""
import json
import os
import re
import sys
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
FALLBACK_RESOURCE_VERSION = "0.16.299"  # read from MajsoulData on 2026-12-09
OAUTH_YOSTAR_SESSION = 22
OAUTH_YOSTAR = 7
RECORD_TYPE_RANK = 2  # MajsoulPaipuAnalyzer TYPES: 0 ALL, 1 FRIEND, 2 RANK, 4 MATCH, 100 COLLECT
PAGE_SIZE = 30
RPC_TIMEOUT = 20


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
def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        raise MajsoulError(f"discovery fetch failed ({type(e).__name__})") from e


def _discover():
    """Return (liqi_json dict, legacy manifest version).

    The manifest version is used ONLY for endpoint discovery
    (resversion/config/routes), never as an RPC version."""
    ver = _get_json(BASE + "version.json")
    version = ver["version"]
    res = _get_json(f"{BASE}resversion{version}.json")
    prefix = res["res"]["res/proto/liqi.json"]["prefix"]
    liqi = _get_json(f"{BASE}{prefix}/res/proto/liqi.json")
    return liqi, version


def _resource_version():
    try:
        data = _get_json(RESOURCE_VERSION_URL)
        v = data.get("version")
        if isinstance(v, str) and v:
            return v
    except Exception:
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
    "platform": "pc", "hardware": "pc", "os": "windows", "os_version": "win11",
    "is_browser": True, "software": "Chrome", "sale_platform": "web",
    "screen_width": 1920, "screen_height": 1080, "user_agent": UA,
    "screen_type": 1,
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
        "currency_platforms": [1, 4, 5, 9, 12], "version": 0,
        "client_version_string": cvs, "tag": "jp"})
    _err(resp, "oauth2Login")
    if not resp.account_id:
        raise MajsoulError("oauth2Login: no account_id in response")
    return resp.account_id


def _route_id(gateway_url, version):
    """Resolve the Route id for the gateway host via clientgate/routes."""
    host = urllib.parse.urlparse(gateway_url).hostname or ""
    try:
        data = _get_json(
            f"https://{host}/api/clientgate/routes?platform=Web&version={version}")
        for r in (data.get("data") or {}).get("routes") or []:
            if (r.get("domain") or "").split(":")[0] == host and r.get("ssl"):
                return r["id"]
    except MajsoulError:
        pass
    return host.split(".")[0]


def _login(conn, secret, cvs, client_version, version):
    """Return the logged-in account_id.

    Current-client sequence (mahjong-bot PROTOCOL.md, 2026): Route
    handshake first — without it the lobby answers auth calls with
    error 151 — then the Yostar flow. Variants tried once each, in
    order, on this single connection; every failure is recorded.
      a) oauth2Auth{type 22} -> oauth2Check -> oauth2Login (type 22)
      b) oauth2Check -> oauth2Login with the stored token directly (22)
      c) oauth2Auth{type 7} -> oauth2Check -> oauth2Login (type 7)
    """
    import time as _time
    gateway = secret.get("gateway") or ""
    resp = conn.call("Route.requestConnection", {
        "type": 1, "route_id": _route_id(gateway, version),
        "timestamp": int(_time.time()), "platform": "Web"})
    _err(resp, "Route.requestConnection")
    # result semantics are undocumented (auto-naga's working client checks
    # only error.code), so a nonzero result is recorded and surfaced with
    # any later auth failure instead of aborting the login outright.
    route_note = f"requestConnection result={resp.result}" if resp.result else ""
    try:
        conn.call("Route.heartbeat", {"platform": 11})
    except MajsoulError:
        pass  # best effort only
    conn.call("Lobby.heatbeat", {"no_operation_counter": 0})

    def attempt(label, oauth_type, use_auth, token_value):
        if use_auth:
            r = conn.call("Lobby.oauth2Auth", {
                "type": oauth_type, "code": token_value,
                "uid": str(secret["uid"]), "client_version_string": cvs})
            _err(r, f"oauth2Auth[{label}]")
            if not r.access_token:
                raise MajsoulError(
                    f"oauth2Auth[{label}]: empty access_token in response")
            token_value = r.access_token
        return _oauth2_login(conn, oauth_type, token_value, cvs,
                             client_version)

    errors = []
    for label, otype, use_auth in (("22/auth", OAUTH_YOSTAR_SESSION, True),
                                   ("22/direct", OAUTH_YOSTAR_SESSION, False),
                                   ("7/auth", OAUTH_YOSTAR, True)):
        try:
            account_id = attempt(label, otype, use_auth, secret["token"])
        except MajsoulError as e:
            errors.append(f"{label}: {e}")
            continue
        for m, fields in (("Lobby.loginBeat",
                           {"contract": uuidlib.uuid4().hex}),
                          ("Lobby.loginSuccess", {})):
            try:
                conn.call(m, fields)
            except MajsoulError:
                pass  # post-login notifications are best effort
        return account_id
    raise MajsoulError("majsoul login failed: "
                       + ("; ".join(filter(None, [route_note])) + ": " if route_note else "")
                       + " | ".join(errors))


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
def fetch_game_records(cfg):
    """Log in and return up to cfg['limit_per_run'] normalized records
    (newest first). Raises MajsoulError / auth.SecretMissing /
    auth.SecretInvalid with non-secret reasons."""
    from . import auth
    _load_deps()
    secret = auth.load_login_secret()
    liqi, version = _discover()
    _check_liqi(liqi)
    resource = _resource_version()
    cvs = f"WebGL_2022-{resource}"
    client_version = {"resource": resource}
    product = _product_version() or (secret.get("source_head") or {}).get("Version")
    if product:
        client_version["package"] = product
    limit = cfg.get("limit_per_run", 100)
    conn = _Conn(secret.get("gateway") or auth.DEFAULT_GATEWAY)
    try:
        account_id = _login(conn, secret, cvs, client_version, version)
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
        return [normalize(r, cfg, my_account_id=account_id) for r in records]
    finally:
        conn.close()

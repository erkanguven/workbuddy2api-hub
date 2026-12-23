# -*- coding: utf-8 -*-
"""Embedded URnetwork proxy controller, API client, and fail-closed local bridge.

Provides a self-contained URnetwork integration for WorkBuddy2API-Hub using only
the Python standard library (3.9+ compatible):
  - Direct control-plane client for https://api.bringyour.com (never routed
    through HTTP_PROXY / HTTPS_PROXY environment variables).
  - Embedded local HTTP/CONNECT proxy bridge on 127.0.0.1 that tunnels over
    URnetwork's SNI-authenticated HTTPS (or HTTP) hosted proxy in fail-closed
    mode when enabled, and cuts stale tunnels immediately on mode/exit switches.
  - Managed WorkBuddy proxy slot (`slot-urnetwork`) synchronization so ONLY
    accounts explicitly bound to this slot route through URnetwork.
  - Free-plan aware client caching and orphan cleanup on HTTP 402 client limits.
  - IPPure residential purity screening (`clean-rotate`), exit IP checking
    (IPPure -> ipinfo.io -> Cloudflare trace), and 2-strike Auto-Heal patrol.
"""

import datetime
import http.client
import json
import os
import socket
import ssl
import threading
import time
import urllib.parse

import wb_settings

DEFAULT_API_BASE = "https://api.bringyour.com"
DEFAULT_API_TIMEOUT = 20.0
DEFAULT_BRIDGE_PORT = 17989
LOCATIONS_CACHE_S = 300.0
BALANCE_CACHE_S = 120.0
AUTO_HEAL_INTERVAL_S = 300.0
AUTO_HEAL_STRIKE_WAIT_S = 6.0
MAX_RECENT_LOCATIONS = 4
MAX_FAVORITE_LOCATIONS = 12
CLIENT_DESCRIPTION = "wb-urnetwork-proxy"
MANAGED_SLOT_ID = "slot-urnetwork"
MANAGED_SLOT_DEFAULT_NAME = "URnetwork Proxy"
FREE_CREATE_WINDOW_S = 65.0
FREE_CREATE_SOFT_LIMIT = 4

BEST_AVAILABLE_LOCATION = {
    "key": "best_available",
    "kind": "best_available",
    "id": "",
    "name": "Best Available",
    "countryCode": "",
    "type": "auto",
    "providerCount": 0,
}


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _today_key():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def sanitize_location(loc):
    if not isinstance(loc, dict):
        return dict(BEST_AVAILABLE_LOCATION)
    key = str(loc.get("key") or "best_available").strip()
    if not key or key == "best_available":
        return dict(BEST_AVAILABLE_LOCATION)
    try:
        provider_count = int(loc.get("providerCount") or 0)
    except (TypeError, ValueError):
        provider_count = 0
    return {
        "key": key,
        "kind": str(loc.get("kind") or "location"),
        "id": str(loc.get("id") or ""),
        "name": str(loc.get("name") or key),
        "countryCode": str(loc.get("countryCode") or "").upper(),
        "type": str(loc.get("type") or "location"),
        "providerCount": provider_count,
    }


def push_recent_location(items, loc, max_items=MAX_RECENT_LOCATIONS):
    clean = sanitize_location(loc)
    prev = [sanitize_location(x) for x in items if isinstance(x, dict)] if isinstance(items, list) else []
    if clean["key"] == "best_available":
        return prev[:max_items]
    out = [clean] + [x for x in prev if x["key"] != clean["key"]]
    return out[:max_items]


def toggle_favorite_location(items, loc, max_items=MAX_FAVORITE_LOCATIONS):
    clean = sanitize_location(loc)
    prev = [sanitize_location(x) for x in items if isinstance(x, dict)] if isinstance(items, list) else []
    if clean["key"] == "best_available":
        return prev[:max_items]
    if any(x["key"] == clean["key"] for x in prev):
        return [x for x in prev if x["key"] != clean["key"]]
    return (prev + [clean])[:max_items]


def same_location(a, b):
    ka = (a or {}).get("key") or "best_available"
    kb = (b or {}).get("key") or "best_available"
    return ka == kb


def is_client_expired(client, skew_s=120.0):
    if not isinstance(client, dict) or not client.get("host") or not client.get("port"):
        return True
    exp_raw = client.get("expirationTime")
    if not exp_raw:
        return False
    try:
        text = str(exp_raw).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        exp_ts = dt.timestamp()
    except Exception:
        return False
    return time.time() + skew_s >= exp_ts


# ---------------------------------------------------------------------------
# Direct URnetwork Control-Plane API (bypasses all HTTP_PROXY env vars)
# ---------------------------------------------------------------------------

class URnetworkAPIError(RuntimeError):
    def __init__(self, message, status=0, client_limit=False, rate_limit=False):
        super().__init__(message)
        self.status = status
        self.client_limit = bool(client_limit)
        self.rate_limit = bool(rate_limit)


def _api_base(override=None):
    if override:
        return str(override).strip()
    return (os.environ.get("WB_URNETWORK_API_BASE") or DEFAULT_API_BASE).strip()


def api_request(path, method="GET", token=None, body=None, api_base=None, timeout=DEFAULT_API_TIMEOUT):
    base = _api_base(api_base)
    full = urllib.parse.urljoin(base.rstrip("/") + "/", path.lstrip("/"))
    parts = urllib.parse.urlsplit(full)
    is_https = parts.scheme.lower() == "https"
    host = parts.hostname or ""
    port = parts.port or (443 if is_https else 80)
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query

    payload = None
    headers = {
        "Accept": "application/json",
        "User-Agent": "wb-urnetwork-proxy/0.2.0",
        "Connection": "close",
    }
    if token:
        headers["Authorization"] = "Bearer " + str(token)
    if body is not None:
        payload = json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(payload))

    conn = None
    try:
        if is_https:
            ctx = ssl.create_default_context()
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.request(method, target, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raw = raw[:4 * 1024 * 1024]
        text = raw.decode("utf-8", "replace")
        try:
            data = json.loads(text) if text else {}
        except Exception:
            data = {"raw": text}
        return resp.status, data
    except socket.timeout as exc:
        raise URnetworkAPIError("URnetwork API timeout after %ss" % int(timeout)) from exc
    except OSError as exc:
        raise URnetworkAPIError("URnetwork API network error: %s" % exc) from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def extract_error_message(data, fallback="URnetwork API error"):
    if not isinstance(data, dict):
        return fallback
    err = data.get("error")
    if isinstance(err, str) and err.strip():
        return err.strip()
    if isinstance(err, dict):
        msg = err.get("message")
        if isinstance(msg, str) and msg.strip():
            return msg.strip()
    msg = data.get("message")
    if isinstance(msg, str) and msg.strip():
        return msg.strip()
    return fallback


def login_with_auth_code(auth_code, api_base=None, timeout=DEFAULT_API_TIMEOUT):
    code = str(auth_code or "").strip()
    if not code:
        raise URnetworkAPIError("Auth code is required")
    status, data = api_request(
        "/auth/code-login",
        method="POST",
        body={"auth_code": code},
        api_base=api_base,
        timeout=timeout,
    )
    if status < 200 or status >= 300 or not isinstance(data, dict) or not data.get("by_jwt"):
        raise URnetworkAPIError(
            extract_error_message(data, "Auth code login failed (HTTP %s)" % status),
            status=status,
        )
    return {
        "jwt": str(data["by_jwt"]),
        "networkName": str(data.get("network_name") or ""),
    }


def try_create_api_key(jwt, api_base=None, timeout=DEFAULT_API_TIMEOUT):
    try:
        status, data = api_request(
            "/account/api-key",
            method="POST",
            token=jwt,
            body={"name": CLIENT_DESCRIPTION},
            api_base=api_base,
            timeout=timeout,
        )
        if 200 <= status < 300 and isinstance(data, dict):
            key = data.get("api_key") or data.get("key") or data.get("token")
            if isinstance(key, str) and key.strip():
                return key.strip()
    except Exception:
        pass
    return None


def normalize_locations(raw):
    items = []
    seen = set()

    def add_item(item):
        key = item.get("key")
        if not key or key in seen:
            return
        seen.add(key)
        items.append(item)

    if isinstance(raw, dict):
        for g in raw.get("groups") or []:
            if not isinstance(g, dict) or not g.get("location_group_id") or not g.get("name"):
                continue
            try:
                pcount = int(g.get("provider_count") or 0)
            except (TypeError, ValueError):
                pcount = 0
            add_item({
                "key": "group:%s" % g["location_group_id"],
                "kind": "group",
                "id": str(g["location_group_id"]),
                "name": str(g["name"]),
                "countryCode": "",
                "type": "group",
                "providerCount": pcount,
                "promoted": bool(g.get("promoted")),
            })
        for loc in raw.get("locations") or []:
            if not isinstance(loc, dict) or not loc.get("location_id") or not loc.get("name"):
                continue
            loc_type = str(loc.get("location_type") or "location").lower()
            cc = str(loc.get("country_code") or "").upper()
            try:
                pcount = int(loc.get("provider_count") or 0)
            except (TypeError, ValueError):
                pcount = 0
            add_item({
                "key": "location:%s" % loc["location_id"],
                "kind": "location",
                "id": str(loc["location_id"]),
                "name": str(loc["name"]),
                "countryCode": cc,
                "type": loc_type,
                "providerCount": pcount,
                "promoted": False,
            })

    def _rank(x):
        if x["type"] == "country":
            return 0
        if x["type"] == "group":
            return 1
        return 2

    items.sort(key=lambda x: (_rank(x), -x["providerCount"], x["name"].lower()))
    return items


def fetch_provider_locations(token, api_base=None, timeout=DEFAULT_API_TIMEOUT):
    status, data = api_request(
        "/network/provider-locations",
        method="GET",
        token=token,
        api_base=api_base,
        timeout=timeout,
    )
    if status < 200 or status >= 300:
        raise URnetworkAPIError(
            extract_error_message(data, "Failed to fetch locations (HTTP %s)" % status),
            status=status,
        )
    return normalize_locations(data)


def build_location_config(location):
    if not isinstance(location, dict) or location.get("kind") == "best_available":
        return {
            "connect_location_id": {"best_available": True},
            "stable": True,
            "strong_privacy": True,
        }
    if location.get("kind") == "group" and location.get("id"):
        return {
            "connect_location_id": {"location_group_id": str(location["id"])},
            "stable": True,
            "strong_privacy": True,
        }
    if location.get("kind") == "location" and location.get("id"):
        return {
            "connect_location_id": {"location_id": str(location["id"])},
            "stable": True,
            "strong_privacy": True,
        }
    return {
        "connect_location_id": {"best_available": True},
        "stable": True,
        "strong_privacy": True,
    }


def provision_hosted_proxy(token, location, api_base=None, timeout=DEFAULT_API_TIMEOUT):
    status, data = api_request(
        "/network/auth-client",
        method="POST",
        token=token,
        body={
            "description": CLIENT_DESCRIPTION,
            "device_spec": "linux",
            "proxy_config": {
                "lock_caller_ip": False,
                "lock_ip_list": [],
                "enable_socks": False,
                "enable_http": True,
                "http_require_auth": False,
                "https_require_auth": False,
                "enable_wg": False,
                "initial_device_state": {
                    "location": build_location_config(location),
                },
            },
        },
        api_base=api_base,
        timeout=timeout,
    )
    api_err = data.get("error") if isinstance(data, dict) else None
    err_msg = extract_error_message(data, "")
    err_low = err_msg.lower()
    rate_limit = (
        "a minute" in err_low
        or "per minute" in err_low
        or "new proxies" in err_low
        or "rate limit" in err_low
        or "try again in" in err_low
    )
    client_limit = (not rate_limit) and (
        status == 402
        or (isinstance(api_err, dict) and bool(api_err.get("client_limit_exceeded") or api_err.get("upgrade_required")))
        or ("client_limit" in err_low or "client limit" in err_low or "active proxy" in err_low
            or "upgrade_required" in err_low or "upgrade required" in err_low)
    )
    if status < 200 or status >= 300 or api_err:
        raise URnetworkAPIError(
            extract_error_message(data, "Failed to provision proxy (HTTP %s)" % status),
            status=status,
            client_limit=client_limit,
            rate_limit=rate_limit,
        )
    pr = data.get("proxy_config_result") if isinstance(data, dict) else None
    if not isinstance(pr, dict):
        raise URnetworkAPIError("URnetwork returned an incomplete proxy configuration", status=status)

    https_url = str(pr.get("https_proxy_url") or "").strip()
    if pr.get("proxy_host") and pr.get("https_proxy_port") and pr.get("auth_token"):
        scheme = "https"
        host = "%s.%s" % (pr["auth_token"], pr["proxy_host"])
        port = int(pr["https_proxy_port"])
        proxy_host = str(pr["proxy_host"])
    elif https_url.lower().startswith("https://"):
        parsed_u = urllib.parse.urlsplit(https_url)
        scheme = "https"
        host = str(parsed_u.hostname or "")
        port = int(parsed_u.port or 443)
        proxy_host = str(pr.get("proxy_host") or host)
    elif pr.get("proxy_host") and pr.get("http_proxy_port"):
        scheme = "http"
        host = str(pr["proxy_host"])
        port = int(pr["http_proxy_port"])
        proxy_host = str(pr["proxy_host"])
    else:
        raise URnetworkAPIError("URnetwork returned an incomplete proxy configuration", status=status)

    if not host or not port:
        raise URnetworkAPIError("URnetwork returned an incomplete proxy configuration", status=status)

    return {
        "clientId": str(data.get("client_id") or pr.get("instance_id") or ""),
        "scheme": scheme,
        "host": host,
        "port": port,
        "proxyHost": proxy_host,
        "expirationTime": pr.get("expiration_time") or None,
        "keepaliveSeconds": int(pr.get("keepalive_seconds") or 0),
    }


def remove_hosted_client(token, client_id, api_base=None, timeout=DEFAULT_API_TIMEOUT):
    if not token or not client_id:
        return False
    try:
        status, _ = api_request(
            "/network/remove-client",
            method="POST",
            token=token,
            body={"client_id": str(client_id)},
            api_base=api_base,
            timeout=timeout,
        )
        return 200 <= status < 300
    except Exception:
        return False


def list_active_proxies(token, api_base=None, timeout=DEFAULT_API_TIMEOUT):
    if not token:
        return []
    try:
        status, data = api_request(
            "/network/proxies",
            method="GET",
            token=token,
            api_base=api_base,
            timeout=timeout,
        )
        if status < 200 or status >= 300 or not isinstance(data, dict):
            return []
        clients = data.get("clients")
        if not isinstance(clients, list):
            clients = data.get("proxy_clients")
        if not isinstance(clients, list):
            clients = data.get("proxies")
        if not isinstance(clients, list):
            return []
        out = []
        for c in clients:
            if not isinstance(c, dict):
                continue
            inner = c.get("proxy_client") if isinstance(c.get("proxy_client"), dict) else c
            cid = str(inner.get("client_id") or c.get("client_id") or "").strip()
            if cid:
                out.append({
                    "clientId": cid,
                    "description": str(inner.get("description") or c.get("description") or ""),
                })
        return out
    except Exception:
        return []


def fetch_subscription_balance(token, api_base=None, timeout=DEFAULT_API_TIMEOUT):
    if not token:
        return None
    try:
        status, data = api_request(
            "/subscription/balance",
            method="GET",
            token=token,
            api_base=api_base,
            timeout=timeout,
        )
        if status < 200 or status >= 300 or not isinstance(data, dict):
            return None
        raw_bytes = data.get("balance_byte_count")
        if raw_bytes is None:
            return None
        balance_bytes = int(raw_bytes)
        balances = data.get("active_transfer_balances")
        sub = data.get("current_subscription")
        pro = (
            (isinstance(balances, list) and any(isinstance(b, dict) and b.get("pro") is True for b in balances))
            or (isinstance(sub, dict) and str(sub.get("plan") or "").lower() == "supporter")
        )
        return {"balanceBytes": balance_bytes, "pro": bool(pro)}
    except Exception:
        return None


# ---------------------------------------------------------------------------
# IP Reputation, Purity Classification & Probing Through Bridge
# ---------------------------------------------------------------------------

def parse_ipinfo_json(body):
    try:
        parsed = json.loads(body)
    except Exception:
        return None
    if not isinstance(parsed, dict) or not parsed.get("ip"):
        return None
    return {
        "ip": str(parsed["ip"]),
        "city": str(parsed.get("city") or ""),
        "region": str(parsed.get("region") or ""),
        "countryCode": str(parsed.get("country") or "").upper(),
        "country": "",
        "org": str(parsed.get("org") or ""),
        "source": "ipinfo.io",
    }


def parse_cloudflare_trace(body):
    kv = {}
    for line in str(body or "").splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            kv[k.strip()] = v.strip()
    if not kv.get("ip"):
        return None
    loc = kv.get("loc", "")
    cc = loc.upper() if loc and loc != "XX" else ""
    return {
        "ip": kv["ip"],
        "city": "",
        "region": "",
        "countryCode": cc,
        "country": "",
        "org": "",
        "source": "cloudflare",
    }


def parse_ippure_json(body):
    try:
        data = json.loads(body)
    except Exception:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("ip"), str) or not data["ip"]:
        return None
    raw_score = data.get("fraudScore")
    if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
        fraud_score = max(0, min(100, int(round(raw_score))))
    else:
        fraud_score = None
    is_res = data.get("isResidential") if isinstance(data.get("isResidential"), bool) else None
    is_bc = data.get("isBroadcast") if isinstance(data.get("isBroadcast"), bool) else None
    asn_part = ("AS%s" % data["asn"]) if data.get("asn") else ""
    org_part = str(data.get("asOrganization") or "").strip()
    org = " ".join(p for p in (asn_part, org_part) if p)
    cc = str(data.get("countryCode") or "").upper()
    return {
        "ip": data["ip"],
        "countryCode": cc,
        "country": str(data.get("country") or cc),
        "city": str(data.get("city") or ""),
        "region": str(data.get("region") or ""),
        "org": org,
        "asn": asn_part,
        "fraudScore": fraud_score,
        "isResidential": is_res,
        "isBroadcast": is_bc,
        "source": "ippure",
    }


def classify_ip_purity(info=None):
    info = info if isinstance(info, dict) else {}
    raw_score = info.get("fraudScore")
    if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
        score = max(0, min(100, int(round(raw_score))))
    else:
        score = None
    residential = info.get("isResidential") if isinstance(info.get("isResidential"), bool) else None
    datacenter = (residential is False) or (info.get("hosting") is True) or (info.get("proxy") is True)
    if datacenter:
        return {"tier": "risky", "label": "Datacenter", "residential": False, "datacenter": True, "score": score}
    if score is None:
        return {"tier": "unknown", "label": "Unknown", "residential": residential, "datacenter": False, "score": None}
    if score <= 10:
        return {"tier": "pristine", "label": "Pristine", "residential": residential is not False, "datacenter": False, "score": score}
    if score <= 20:
        return {"tier": "clean", "label": "Clean", "residential": residential is not False, "datacenter": False, "score": score}
    if score <= 35:
        return {"tier": "usable", "label": "Usable", "residential": residential is not False, "datacenter": False, "score": score}
    return {"tier": "risky", "label": "Risky", "residential": residential, "datacenter": False, "score": score}


def meets_purity_gate(info, max_score=20, require_residential=True):
    limit = max(0, min(100, int(max_score))) if isinstance(max_score, (int, float)) else 20
    purity = (info or {}).get("purity") or classify_ip_purity(info)
    if purity.get("datacenter"):
        return False
    if require_residential and purity.get("residential") is not True:
        return False
    if purity.get("score") is None:
        return False
    return purity["score"] <= limit


def _read_http_head(sock, max_bytes=65536):
    buf = bytearray()
    while True:
        idx = buf.find(b"\r\n\r\n")
        if idx != -1:
            return bytes(buf[:idx]), bytes(buf[idx + 4:])
        if len(buf) > max_bytes:
            raise OSError("HTTP header too large")
        chunk = sock.recv(4096)
        if not chunk:
            raise OSError("Unexpected EOF while reading HTTP header")
        buf.extend(chunk)


def _decode_chunked(raw):
    out = bytearray()
    pos = 0
    length = len(raw)
    while pos < length:
        eol = raw.find(b"\r\n", pos)
        if eol == -1:
            break
        size_hex = raw[pos:eol].split(b";", 1)[0].strip()
        if not size_hex:
            break
        try:
            chunk_size = int(size_hex, 16)
        except ValueError:
            break
        pos = eol + 2
        if chunk_size == 0:
            break
        out.extend(raw[pos:pos + chunk_size])
        pos += chunk_size + 2
    return bytes(out)


def https_get_via_bridge(bridge_url, host, path, port=443, accept="*/*", timeout=10.0):
    raw_sock = None
    tls_sock = None
    try:
        if bridge_url:
            parts = urllib.parse.urlsplit(bridge_url)
            b_host = parts.hostname or "127.0.0.1"
            b_port = parts.port or 80
            raw_sock = socket.create_connection((b_host, b_port), timeout=timeout)
            raw_sock.settimeout(timeout)
            connect_req = ("CONNECT %s:%d HTTP/1.1\r\nHost: %s:%d\r\n\r\n" % (host, port, host, port)).encode("ascii")
            raw_sock.sendall(connect_req)
            head_bytes, leftover = _read_http_head(raw_sock, max_bytes=8192)
            first_line = head_bytes.decode("latin1").split("\r\n", 1)[0]
            pieces = first_line.split()
            code = int(pieces[1]) if len(pieces) >= 2 and pieces[1].isdigit() else 0
            if code != 200:
                raise RuntimeError("Proxy bridge returned HTTP %s (fail-closed or upstream unavailable)" % (code or "error"))
            if leftover:
                # Unexpected early bytes before TLS; cannot happen on valid CONNECT
                pass
        else:
            raw_sock = socket.create_connection((host, port), timeout=timeout)
            raw_sock.settimeout(timeout)

        ctx = ssl.create_default_context()
        tls_sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        tls_sock.settimeout(timeout)
        req_lines = "\r\n".join([
            "GET %s HTTP/1.1" % path,
            "Host: %s" % host,
            "Accept: %s" % accept,
            "User-Agent: wb-urnetwork-proxy/0.2.0",
            "Connection: close",
            "",
            "",
        ]).encode("ascii")
        tls_sock.sendall(req_lines)

        chunks = []
        total = 0
        while total < 1024 * 1024:
            data = tls_sock.recv(16384)
            if not data:
                break
            chunks.append(data)
            total += len(data)
        raw = b"".join(chunks)
        sep = raw.find(b"\r\n\r\n")
        if sep == -1:
            raise RuntimeError("Malformed HTTP response from %s" % host)
        head = raw[:sep].decode("latin1")
        body_bytes = raw[sep + 4:]
        first = head.split("\r\n", 1)[0]
        pieces = first.split()
        status_code = int(pieces[1]) if len(pieces) >= 2 and pieces[1].isdigit() else 0
        if status_code < 200 or status_code >= 300:
            raise RuntimeError("%s returned HTTP %s" % (host, status_code))
        if "transfer-encoding: chunked" in head.lower():
            body_bytes = _decode_chunked(body_bytes)
        return body_bytes.decode("utf-8", "replace").strip()
    finally:
        for s in (tls_sock, raw_sock):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass


def probe_exit_ip_via_bridge(bridge_url, timeout=12.0):
    started = time.monotonic()
    try:
        body = https_get_via_bridge(bridge_url, "ipinfo.io", "/json", accept="application/json", timeout=timeout)
        info = parse_ipinfo_json(body)
        if info:
            info["latencyMs"] = int((time.monotonic() - started) * 1000)
            return info
    except Exception as exc:
        if "Proxy bridge returned HTTP 502" in str(exc):
            raise

    cf_started = time.monotonic()
    trace = https_get_via_bridge(bridge_url, "www.cloudflare.com", "/cdn-cgi/trace", accept="text/plain", timeout=timeout)
    cf_info = parse_cloudflare_trace(trace)
    if not cf_info:
        raise RuntimeError("Could not determine exit IP from ipinfo.io or Cloudflare trace")
    cf_info["latencyMs"] = int((time.monotonic() - cf_started) * 1000)
    return cf_info


def probe_exit_reputation_via_bridge(bridge_url, timeout=12.0):
    started = time.monotonic()
    try:
        body = https_get_via_bridge(bridge_url, "my.ippure.com", "/v1/info", accept="application/json", timeout=timeout)
        parsed = parse_ippure_json(body)
        if parsed:
            parsed["purity"] = classify_ip_purity(parsed)
            parsed["latencyMs"] = int((time.monotonic() - started) * 1000)
            return parsed
    except Exception as exc:
        if "Proxy bridge returned HTTP 502" in str(exc):
            raise

    basic = probe_exit_ip_via_bridge(bridge_url, timeout=timeout)
    basic["fraudScore"] = None
    basic["isResidential"] = None
    basic["purity"] = classify_ip_purity({})
    return basic


def _direct_https_get(host, path, accept="application/json", timeout=6.0):
    conn = http.client.HTTPSConnection(host, 443, timeout=timeout)
    try:
        conn.request("GET", path, headers={
            "Host": host,
            "Accept": accept,
            "User-Agent": "wb-urnetwork-proxy/0.1.0",
            "Connection": "close",
        })
        resp = conn.getresponse()
        body = resp.read(256 * 1024).decode("utf-8", "replace").strip()
        if resp.status < 200 or resp.status >= 300:
            raise RuntimeError("%s returned HTTP %s" % (host, resp.status))
        return body
    finally:
        try:
            conn.close()
        except Exception:
            pass


def probe_measurement_oracle_direct(timeout=6.0, check_egress=True):
    """Verify the measurement oracle directly (bypassing the local proxy bridge).

    Used before burning proxy-create quota when a Clean IP probe fails or returns
    an unscored fallback (`tier == 'unknown'`).
    """
    ippure_err = ""
    try:
        body = _direct_https_get("my.ippure.com", "/v1/info", accept="application/json", timeout=timeout)
        if parse_ippure_json(body):
            return {"ippureOk": True, "egressOk": True, "error": ""}
        ippure_err = "IPPure returned invalid JSON"
    except Exception as exc:
        ippure_err = str(exc)

    if not check_egress:
        return {"ippureOk": False, "egressOk": None, "error": ippure_err}

    egress_err = ""
    try:
        trace = _direct_https_get("www.cloudflare.com", "/cdn-cgi/trace", accept="text/plain", timeout=timeout)
        if parse_cloudflare_trace(trace):
            return {"ippureOk": False, "egressOk": True, "error": ippure_err}
        egress_err = "Cloudflare trace returned invalid response"
    except Exception as exc:
        egress_err = str(exc)

    combined = "; ".join(p for p in (ippure_err, egress_err) if p)
    return {"ippureOk": False, "egressOk": False, "error": combined}


# ---------------------------------------------------------------------------
# Embedded Local Fail-Closed HTTP/CONNECT Proxy Bridge
# ---------------------------------------------------------------------------

def _parse_host_port(authority, default_port):
    text = str(authority or "").strip()
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            return "", default_port
        host = text[1:end]
        rest = text[end + 1:]
        if rest.startswith(":") and rest[1:].isdigit():
            return host, int(rest[1:])
        return host, default_port
    if ":" in text:
        host, _, p = text.rpartition(":")
        if p.isdigit():
            return host, int(p)
    return text, default_port


def _safe_shutdown_close(sock):
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except Exception:
        pass
    try:
        sock.close()
    except Exception:
        pass


class URnetworkBridge:
    """Self-contained local HTTP/CONNECT proxy bridge on 127.0.0.1."""

    def __init__(self, preferred_port=None, log=None):
        self._preferred_port = preferred_port
        self._log = log or (lambda msg: None)
        self._lock = threading.Lock()
        self._server_sock = None
        self._accept_thread = None
        self._stop_event = threading.Event()
        self.port = 0
        self.url = ""

        self._enabled = False
        self._upstream = None
        self._proxied_tunnels = set()
        self._all_tunnels = set()

        self._stats_day = _today_key()
        self._bytes_down = 0
        self._bytes_up = 0
        self._today_down = 0
        self._today_up = 0
        self._active_proxied = 0
        self._active_direct = 0
        self._requests_proxied = 0
        self._requests_direct = 0
        self._errors_502 = 0
        self._connected_since = None
        self._last_error = ""

    def start(self):
        with self._lock:
            if self._server_sock is not None:
                return self.url
            self._stop_event.clear()
            env_port = (os.environ.get("WB_URNETWORK_BRIDGE_PORT") or "").strip()
            wanted = self._preferred_port
            if wanted is None:
                wanted = int(env_port) if env_port.isdigit() else DEFAULT_BRIDGE_PORT

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", int(wanted)))
            except OSError:
                sock.close()
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", 0))
            sock.listen(128)
            sock.settimeout(0.5)
            self._server_sock = sock
            self.port = sock.getsockname()[1]
            self.url = "http://127.0.0.1:%d" % self.port
            self._accept_thread = threading.Thread(
                target=self._accept_loop,
                name="wb-urnetwork-bridge",
                daemon=True,
            )
            self._accept_thread.start()
            return self.url

    def stop(self):
        self._stop_event.set()
        with self._lock:
            srv = self._server_sock
            self._server_sock = None
            tunnels = list(self._all_tunnels)
            self._all_tunnels.clear()
            self._proxied_tunnels.clear()
        _safe_shutdown_close(srv)
        for pair in tunnels:
            _safe_shutdown_close(pair[0])
            _safe_shutdown_close(pair[1])
        t = self._accept_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)

    def is_running(self):
        with self._lock:
            return self._server_sock is not None and not self._stop_event.is_set()

    def set_config(self, enabled, upstream):
        clean_up = None
        if isinstance(upstream, dict) and upstream.get("host") and upstream.get("port"):
            clean_up = {
                "scheme": str(upstream.get("scheme") or "https").lower(),
                "host": str(upstream["host"]),
                "port": int(upstream["port"]),
            }
        to_close = []
        with self._lock:
            prev_enabled = self._enabled
            prev_up = self._upstream
            changed = (bool(enabled) != prev_enabled) or (clean_up != prev_up)
            self._enabled = bool(enabled)
            self._upstream = clean_up if self._enabled else None
            if changed:
                self._last_error = ""
            if self._enabled and self._upstream:
                if changed or self._connected_since is None:
                    self._connected_since = int(time.time() * 1000)
            else:
                self._connected_since = None
            if changed:
                to_close = list(self._proxied_tunnels)
                self._proxied_tunnels.clear()
        for pair in to_close:
            _safe_shutdown_close(pair[0])
            _safe_shutdown_close(pair[1])
        return self.status()

    def reset_stats(self):
        with self._lock:
            self._stats_day = _today_key()
            self._bytes_down = 0
            self._bytes_up = 0
            self._today_down = 0
            self._today_up = 0
            self._requests_proxied = 0
            self._requests_direct = 0
            self._errors_502 = 0
            self._last_error = ""
        return self.status()

    def _rollover_day_locked(self):
        day = _today_key()
        if day != self._stats_day:
            self._stats_day = day
            self._today_down = 0
            self._today_up = 0

    def _add_traffic(self, up_bytes=0, down_bytes=0):
        if not up_bytes and not down_bytes:
            return
        with self._lock:
            self._rollover_day_locked()
            self._bytes_up += up_bytes
            self._bytes_down += down_bytes
            self._today_up += up_bytes
            self._today_down += down_bytes

    def status(self):
        with self._lock:
            self._rollover_day_locked()
            running = self._server_sock is not None and not self._stop_event.is_set()
            return {
                "available": running,
                "ok": running,
                "url": self.url if running else "",
                "enabled": self._enabled,
                "hasUpstream": bool(self._upstream),
                "lastError": self._last_error or None,
                "stats": {
                    "bytesDown": self._bytes_down,
                    "bytesUp": self._bytes_up,
                    "todayBytesDown": self._today_down,
                    "todayBytesUp": self._today_up,
                    "activeConnections": self._active_proxied + self._active_direct,
                    "activeProxied": self._active_proxied,
                    "activeDirect": self._active_direct,
                    "requestsProxied": self._requests_proxied,
                    "requestsDirect": self._requests_direct,
                    "errors502": self._errors_502,
                    "connectedSince": self._connected_since,
                },
                "error": None if running else "Embedded proxy bridge is not running",
            }

    def _accept_loop(self):
        while not self._stop_event.is_set():
            srv = self._server_sock
            if srv is None:
                break
            try:
                client_sock, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                time.sleep(0.05)
                continue
            t = threading.Thread(
                target=self._handle_client,
                args=(client_sock,),
                daemon=True,
            )
            t.start()

    def _dial_upstream(self, upstream, timeout=12.0):
        raw = socket.create_connection((upstream["host"], int(upstream["port"])), timeout=timeout)
        if upstream.get("scheme") == "https":
            ctx = ssl.create_default_context()
            try:
                tls_sock = ctx.wrap_socket(raw, server_hostname=upstream["host"])
                tls_sock.settimeout(timeout)
                return tls_sock
            except Exception:
                _safe_shutdown_close(raw)
                raise
        raw.settimeout(timeout)
        return raw

    def _send_error(self, sock, code, reason):
        body = (reason + "\n").encode("utf-8")
        resp = (
            "HTTP/1.1 %d %s\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n"
            "Content-Length: %d\r\n"
            "Connection: close\r\n\r\n" % (code, reason, len(body))
        ).encode("ascii") + body
        try:
            sock.sendall(resp)
        except Exception:
            pass

    def _relay(self, client_sock, remote_sock, proxied):
        pair = (client_sock, remote_sock)
        with self._lock:
            self._all_tunnels.add(pair)
            if proxied:
                self._proxied_tunnels.add(pair)
                self._active_proxied += 1
            else:
                self._active_direct += 1

        client_sock.settimeout(None)
        remote_sock.settimeout(None)

        def pump(src, dst, is_upload):
            try:
                while True:
                    chunk = src.recv(16384)
                    if not chunk:
                        break
                    dst.sendall(chunk)
                    if proxied:
                        if is_upload:
                            self._add_traffic(up_bytes=len(chunk))
                        else:
                            self._add_traffic(down_bytes=len(chunk))
            except Exception:
                pass
            finally:
                if not isinstance(dst, ssl.SSLSocket):
                    try:
                        dst.shutdown(socket.SHUT_WR)
                    except Exception:
                        pass

        rev = threading.Thread(target=pump, args=(remote_sock, client_sock, False), daemon=True)
        rev.start()
        try:
            pump(client_sock, remote_sock, True)
            rev.join(timeout=2.0)
        finally:
            _safe_shutdown_close(client_sock)
            _safe_shutdown_close(remote_sock)
            with self._lock:
                self._all_tunnels.discard(pair)
                if proxied:
                    self._proxied_tunnels.discard(pair)
                    self._active_proxied = max(0, self._active_proxied - 1)
                else:
                    self._active_direct = max(0, self._active_direct - 1)

    def _handle_client(self, client_sock):
        remote_sock = None
        try:
            client_sock.settimeout(25.0)
            head_bytes, leftover = _read_http_head(client_sock)
            head_text = head_bytes.decode("latin1")
            lines = head_text.split("\r\n")
            if not lines:
                self._send_error(client_sock, 400, "Bad Request")
                return
            parts = lines[0].split()
            if len(parts) < 3:
                self._send_error(client_sock, 400, "Bad Request")
                return
            method, target, version = parts[0].upper(), parts[1], parts[2]
            raw_headers = lines[1:]

            with self._lock:
                enabled = self._enabled
                upstream = dict(self._upstream) if self._upstream else None

            if method == "CONNECT":
                t_host, t_port = _parse_host_port(target, 443)
                if not t_host:
                    self._send_error(client_sock, 400, "Bad Request")
                    return
                if enabled:
                    if not upstream:
                        with self._lock:
                            self._errors_502 += 1
                            self._last_error = "URnetwork fail-closed: no active upstream client"
                        self._send_error(client_sock, 502, "Bad Gateway (URnetwork fail-closed: no upstream)")
                        return
                    try:
                        remote_sock = self._dial_upstream(upstream, timeout=10.0)
                        auth_host = ("[%s]:%d" % (t_host, t_port)) if ":" in t_host else ("%s:%d" % (t_host, t_port))
                        c_req = (
                            "CONNECT %s HTTP/1.1\r\n"
                            "Host: %s\r\n"
                            "Proxy-Connection: Keep-Alive\r\n\r\n" % (auth_host, auth_host)
                        ).encode("ascii")
                        remote_sock.sendall(c_req)
                        up_head, up_leftover = _read_http_head(remote_sock, max_bytes=16384)
                        up_first = up_head.decode("latin1").split("\r\n", 1)[0]
                        up_parts = up_first.split()
                        up_code = int(up_parts[1]) if len(up_parts) >= 2 and up_parts[1].isdigit() else 0
                        if up_code != 200:
                            raise OSError("Upstream CONNECT failed with HTTP %s (%s)" % (up_code, up_first))
                    except Exception as exc:
                        _safe_shutdown_close(remote_sock)
                        remote_sock = None
                        err_text = str(exc) or type(exc).__name__
                        with self._lock:
                            self._errors_502 += 1
                            self._last_error = err_text
                        self._log("[urnetwork-bridge] CONNECT %s:%d failed: %s" % (t_host, t_port, err_text))
                        self._send_error(client_sock, 502, "Bad Gateway (URnetwork upstream unavailable)")
                        return
                    with self._lock:
                        self._requests_proxied += 1
                        self._last_error = ""
                    client_sock.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    if leftover:
                        remote_sock.sendall(leftover)
                        self._add_traffic(up_bytes=len(leftover))
                    if up_leftover:
                        client_sock.sendall(up_leftover)
                        self._add_traffic(down_bytes=len(up_leftover))
                    self._relay(client_sock, remote_sock, proxied=True)
                    remote_sock = None
                    return
                else:
                    try:
                        remote_sock = socket.create_connection((t_host, t_port), timeout=10.0)
                    except Exception:
                        with self._lock:
                            self._errors_502 += 1
                        self._send_error(client_sock, 502, "Bad Gateway")
                        return
                    with self._lock:
                        self._requests_direct += 1
                    client_sock.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    if leftover:
                        remote_sock.sendall(leftover)
                    self._relay(client_sock, remote_sock, proxied=False)
                    remote_sock = None
                    return

            # Plain HTTP proxy request (e.g. GET http://host/path HTTP/1.1)
            filtered = []
            for hline in raw_headers:
                low = hline.lower()
                if low.startswith("proxy-connection:") or low.startswith("connection:"):
                    continue
                if not enabled and low.startswith("proxy-"):
                    continue
                filtered.append(hline)
            filtered.append("Connection: close")

            if enabled:
                if not upstream:
                    with self._lock:
                        self._errors_502 += 1
                        self._last_error = "URnetwork fail-closed: no active upstream client"
                    self._send_error(client_sock, 502, "Bad Gateway (URnetwork fail-closed: no upstream)")
                    return
                try:
                    remote_sock = self._dial_upstream(upstream, timeout=10.0)
                    out_head = ("%s %s %s\r\n%s\r\n\r\n" % (method, target, version, "\r\n".join(filtered))).encode("latin1")
                    remote_sock.sendall(out_head)
                    self._add_traffic(up_bytes=len(out_head))
                    if leftover:
                        remote_sock.sendall(leftover)
                        self._add_traffic(up_bytes=len(leftover))
                except Exception as exc:
                    _safe_shutdown_close(remote_sock)
                    remote_sock = None
                    err_text = str(exc) or type(exc).__name__
                    with self._lock:
                        self._errors_502 += 1
                        self._last_error = err_text
                    self._log("[urnetwork-bridge] HTTP %s failed: %s" % (target, err_text))
                    self._send_error(client_sock, 502, "Bad Gateway (URnetwork upstream unavailable)")
                    return
                with self._lock:
                    self._requests_proxied += 1
                    self._last_error = ""
                self._relay(client_sock, remote_sock, proxied=True)
                remote_sock = None
                return
            else:
                parsed = urllib.parse.urlsplit(target)
                t_host = parsed.hostname or ""
                t_port = parsed.port or (443 if parsed.scheme == "https" else 80)
                if not t_host:
                    self._send_error(client_sock, 400, "Bad Request")
                    return
                rel_path = parsed.path or "/"
                if parsed.query:
                    rel_path += "?" + parsed.query
                try:
                    remote_sock = socket.create_connection((t_host, t_port), timeout=15.0)
                    out_head = ("%s %s %s\r\n%s\r\n\r\n" % (method, rel_path, version, "\r\n".join(filtered))).encode("latin1")
                    remote_sock.sendall(out_head)
                    if leftover:
                        remote_sock.sendall(leftover)
                except Exception:
                    _safe_shutdown_close(remote_sock)
                    remote_sock = None
                    with self._lock:
                        self._errors_502 += 1
                    self._send_error(client_sock, 502, "Bad Gateway")
                    return
                with self._lock:
                    self._requests_direct += 1
                self._relay(client_sock, remote_sock, proxied=False)
                remote_sock = None
                return
        except Exception:
            pass
        finally:
            _safe_shutdown_close(remote_sock)
            _safe_shutdown_close(client_sock)


# ---------------------------------------------------------------------------
# Stateful URnetwork Manager + WorkBuddy Managed Slot Sync + Auto-Heal
# ---------------------------------------------------------------------------

def _write_json_atomic(path, data):
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), int(time.time() * 1000))
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def _read_json_safe(path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            parsed = json.load(fh)
        return parsed if isinstance(parsed, dict) else fallback
    except Exception:
        return fallback


class URnetworkManager:
    """Manages URnetwork auth, state, embedded bridge, slot sync, and auto-heal."""

    def __init__(self, accounts_dir, on_slot_change=None, log=None, api_base=None, bridge_port=None):
        self.accounts_dir = accounts_dir
        self._data_dir = os.path.join(accounts_dir, "urnetwork")
        self._auth_file = os.path.join(self._data_dir, "auth.json")
        self._state_file = os.path.join(self._data_dir, "state.json")
        self._on_slot_change = on_slot_change
        self._log = log or (lambda msg: None)
        self._api_base = api_base

        self._op_lock = threading.Lock()
        self._lock_active = False
        self._stop_event = threading.Event()
        self._patrol_thread = None
        self._heal_running = False

        self.bridge = URnetworkBridge(preferred_port=bridge_port, log=self._log)
        self._auth = {"token": "", "tokenType": "", "networkName": ""}
        self._state = self._default_state()
        self._locations_cache = {"fetchedAt": 0.0, "items": []}
        self._balance_cache = {"fetchedAt": 0.0, "value": None}
        self._create_timestamps = []
        self._loaded = False

    def _default_state(self):
        return {
            "enabled": False,
            "location": dict(BEST_AVAILABLE_LOCATION),
            "activeClient": None,
            "favorites": [],
            "recentLocations": [],
            "autoHeal": False,
            "autoHealMaxScore": 20,
            "lastHeal": None,
            "lastReputation": None,
            "lastCleanRun": None,
        }

    def start(self):
        """Load persisted auth/state; start bridge & patrol if configured."""
        self._load_once()
        if self._auth.get("token") or self._state.get("enabled"):
            self._ensure_bridge_started()
            self._push_state_to_bridge()
            self._sync_managed_slot()
        self._start_patrol()

    def stop(self):
        self._stop_event.set()
        self.bridge.stop()
        t = self._patrol_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)

    def is_alive(self):
        t = self._patrol_thread
        return bool(t is not None and t.is_alive())

    def join(self, timeout=None):
        t = self._patrol_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=timeout)

    def _load_once(self):
        if self._loaded:
            return
        self._loaded = True
        auth = _read_json_safe(self._auth_file, None)
        if isinstance(auth, dict) and auth.get("token"):
            self._auth = {
                "token": str(auth.get("token") or ""),
                "tokenType": str(auth.get("tokenType") or ""),
                "networkName": str(auth.get("networkName") or ""),
            }
        else:
            env_key = (os.environ.get("WB_URNETWORK_API_KEY") or "").strip()
            if env_key:
                self._auth = {
                    "token": env_key,
                    "tokenType": "api_key" if env_key.startswith("urn_") else "jwt",
                    "networkName": "",
                }

        loaded = _read_json_safe(self._state_file, None)
        if isinstance(loaded, dict):
            max_score = loaded.get("autoHealMaxScore")
            if isinstance(max_score, (int, float)) and not isinstance(max_score, bool):
                max_score = max(5, min(50, int(round(max_score))))
            else:
                max_score = 20
            favs = [
                sanitize_location(x) for x in (loaded.get("favorites") or [])
                if isinstance(x, dict)
            ]
            favs = [x for x in favs if x["key"] != "best_available"][:MAX_FAVORITE_LOCATIONS]
            recents = [
                sanitize_location(x) for x in (loaded.get("recentLocations") or [])
                if isinstance(x, dict)
            ]
            recents = [x for x in recents if x["key"] != "best_available"][:MAX_RECENT_LOCATIONS]
            self._state = {
                "enabled": bool(loaded.get("enabled")),
                "location": sanitize_location(loaded.get("location")),
                "activeClient": loaded.get("activeClient") if isinstance(loaded.get("activeClient"), dict) else None,
                "favorites": favs,
                "recentLocations": recents,
                "autoHeal": bool(loaded.get("autoHeal")),
                "autoHealMaxScore": max_score,
                "lastHeal": loaded.get("lastHeal") if isinstance(loaded.get("lastHeal"), dict) else None,
                "lastReputation": loaded.get("lastReputation") if isinstance(loaded.get("lastReputation"), dict) else None,
                "lastCleanRun": loaded.get("lastCleanRun") if isinstance(loaded.get("lastCleanRun"), dict) else None,
            }

    def _ensure_bridge_started(self):
        if not self.bridge.is_running():
            self.bridge.start()
        return self.bridge.url

    def _save_state(self):
        _write_json_atomic(self._state_file, self._state)

    def _save_auth(self):
        _write_json_atomic(self._auth_file, self._auth)

    def _push_state_to_bridge(self):
        self._ensure_bridge_started()
        client = self._state.get("activeClient")
        upstream = None
        if self._state.get("enabled") and isinstance(client, dict) and client.get("host") and client.get("port"):
            upstream = {
                "scheme": client.get("scheme") or "https",
                "host": client["host"],
                "port": int(client["port"]),
            }
        return self.bridge.set_config(bool(self._state.get("enabled")), upstream)

    def _sync_managed_slot(self, rep_info=None, create_if_missing=True):
        """Synchronize `slot-urnetwork` in settings.json and refresh account pools.

        Only accounts explicitly bound to `slot-urnetwork` route through the
        embedded URnetwork bridge. Disabling URnetwork sets the slot's `enabled`
        flag to False so bound accounts fall back to Direct while keeping their
        slot binding intact for when URnetwork is turned back on.
        """
        if not self.bridge.url and not create_if_missing:
            return
        bridge_url = self._ensure_bridge_started()
        slots = wb_settings.proxy_slots(self.accounts_dir)
        existing = None
        others = []
        for entry in slots:
            if entry.get("id") == MANAGED_SLOT_ID:
                existing = dict(entry)
            else:
                others.append(dict(entry))

        if existing is None and not create_if_missing:
            return

        slot = existing or {
            "id": MANAGED_SLOT_ID,
            "name": MANAGED_SLOT_DEFAULT_NAME,
            "url": bridge_url,
            "enabled": False,
            "ip": "",
            "country": "",
            "country_code": "",
            "ip_type": "",
            "isp": "",
            "asn": "",
            "probed_at": 0,
        }
        slot["url"] = bridge_url
        slot["enabled"] = bool(self._state.get("enabled"))
        if not slot.get("name"):
            slot["name"] = MANAGED_SLOT_DEFAULT_NAME

        info = rep_info or (self._state.get("lastReputation") if self._state.get("enabled") else None)
        if isinstance(info, dict) and info.get("ip"):
            slot["ip"] = str(info.get("ip") or "")
            slot["country"] = str(info.get("country") or info.get("countryCode") or "")
            slot["country_code"] = str(info.get("countryCode") or "").upper()
            purity = info.get("purity") if isinstance(info.get("purity"), dict) else {}
            if purity.get("datacenter"):
                slot["ip_type"] = "datacenter"
            elif purity.get("residential") is True:
                slot["ip_type"] = "residential"
            if info.get("org"):
                slot["isp"] = str(info.get("org") or "")
            if info.get("asn"):
                slot["asn"] = str(info.get("asn") or "")
            slot["probed_at"] = int(time.time())

        merged = [slot] + others
        try:
            saved = wb_settings.set_proxy_slots(self.accounts_dir, merged)
            if callable(self._on_slot_change):
                self._on_slot_change(saved)
        except Exception as exc:
            self._log("[urnetwork] slot sync warning: %s" % exc)

    def _get_balance(self, force_refresh=False):
        token = self._auth.get("token")
        if not token:
            return None
        now = time.monotonic()
        if not force_refresh and self._balance_cache["fetchedAt"] and (now - self._balance_cache["fetchedAt"]) < BALANCE_CACHE_S:
            return self._balance_cache["value"]
        val = fetch_subscription_balance(token, api_base=self._api_base)
        self._balance_cache = {"fetchedAt": now, "value": val}
        return val

    def _public_status(self, bridge_info=None, balance=None):
        if bridge_info is None:
            bridge_info = self.bridge.status()
        if balance is None:
            balance = self._balance_cache["value"]
        client = self._state.get("activeClient")
        return {
            "ok": True,
            "authenticated": bool(self._auth.get("token")),
            "tokenType": self._auth.get("tokenType") or "",
            "networkName": self._auth.get("networkName") or "",
            "enabled": bool(self._state.get("enabled")),
            "location": self._state.get("location") or dict(BEST_AVAILABLE_LOCATION),
            "favorites": list(self._state.get("favorites") or []),
            "recentLocations": list(self._state.get("recentLocations") or []),
            "autoHeal": bool(self._state.get("autoHeal")),
            "autoHealMaxScore": int(self._state.get("autoHealMaxScore") or 20),
            "lastHeal": self._state.get("lastHeal"),
            "lastReputation": self._state.get("lastReputation"),
            "lastCleanRun": self._state.get("lastCleanRun"),
            "balance": balance,
            "slotId": MANAGED_SLOT_ID,
            "activeClient": {
                "hasClient": True,
                "scheme": client.get("scheme"),
                "proxyHost": client.get("proxyHost") or "",
                "port": client.get("port"),
                "expirationTime": client.get("expirationTime"),
                "expired": is_client_expired(client),
            } if isinstance(client, dict) else None,
            "bridge": {
                "url": bridge_info.get("url") or "",
                "available": bool(bridge_info.get("available")),
                "enabled": bool(bridge_info.get("enabled")),
                "hasUpstream": bool(bridge_info.get("hasUpstream")),
                "lastError": bridge_info.get("lastError"),
                "stats": bridge_info.get("stats"),
                "error": None if bridge_info.get("available") else bridge_info.get("error"),
            },
        }

    def get_status(self, refresh=False):
        self._load_once()
        self._ensure_bridge_started()
        balance = self._get_balance(force_refresh=bool(refresh))
        return self._public_status(self.bridge.status(), balance)

    def authenticate(self, api_key="", auth_code=""):
        self._load_once()
        with self._op_lock:
            self._lock_active = True
            try:
                token = ""
                token_type = ""
                network_name = ""
                if isinstance(api_key, str) and api_key.strip():
                    token = api_key.strip()
                    token_type = "api_key" if token.startswith("urn_") else "jwt"
                elif isinstance(auth_code, str) and auth_code.strip():
                    login = login_with_auth_code(auth_code.strip(), api_base=self._api_base)
                    network_name = login["networkName"]
                    upgraded = try_create_api_key(login["jwt"], api_base=self._api_base)
                    if upgraded:
                        token = upgraded
                        token_type = "api_key"
                    else:
                        token = login["jwt"]
                        token_type = "jwt"
                else:
                    raise URnetworkAPIError("Provide either an API key (urn_...) or an Auth Code")

                locations = fetch_provider_locations(token, api_base=self._api_base)
                self._locations_cache = {"fetchedAt": time.monotonic(), "items": locations}
                self._auth = {"token": token, "tokenType": token_type, "networkName": network_name}
                self._save_auth()
                self._ensure_bridge_started()
                self._sync_managed_slot(create_if_missing=True)
                balance = self._get_balance(force_refresh=True)
                out = self._public_status(self.bridge.status(), balance)
                out["locationsCount"] = len(locations)
                return out
            finally:
                self._lock_active = False

    def get_locations(self, refresh=False):
        self._load_once()
        token = self._auth.get("token")
        if not token:
            raise URnetworkAPIError("Not authenticated", status=401)
        now = time.monotonic()
        if refresh or not self._locations_cache["items"] or (now - self._locations_cache["fetchedAt"]) > LOCATIONS_CACHE_S:
            items = fetch_provider_locations(token, api_base=self._api_base)
            self._locations_cache = {"fetchedAt": now, "items": items}
        return {"ok": True, "locations": list(self._locations_cache["items"])}

    def toggle_favorite(self, location):
        self._load_once()
        with self._op_lock:
            self._lock_active = True
            try:
                self._state["favorites"] = toggle_favorite_location(self._state.get("favorites"), location)
                self._save_state()
                return self._public_status(self.bridge.status())
            finally:
                self._lock_active = False

    def reset_stats(self):
        self._load_once()
        self._ensure_bridge_started()
        info = self.bridge.reset_stats()
        out = self._public_status(info)
        out["resetOk"] = bool(info.get("ok"))
        return out

    def _clear_broken_client_locked(self):
        """Clear a deleted/dead activeClient so state & bridge never target a removed proxy."""
        self._state["activeClient"] = None
        self._state["enabled"] = False
        self._save_state()
        self._push_state_to_bridge()
        self._sync_managed_slot(create_if_missing=False)

    def _recent_create_count(self):
        now = time.monotonic()
        cutoff = now - FREE_CREATE_WINDOW_S
        self._create_timestamps = [t for t in self._create_timestamps if t >= cutoff]
        return len(self._create_timestamps)

    def _record_create_attempt(self):
        now = time.monotonic()
        cutoff = now - FREE_CREATE_WINDOW_S
        self._create_timestamps = [t for t in self._create_timestamps if t >= cutoff]
        self._create_timestamps.append(now)

    def _provision_fresh_exit_locked(self, target_location):
        token = self._auth.get("token")
        previous = self._state.get("activeClient")
        released_prev = False
        is_pro = bool((self._balance_cache.get("value") or {}).get("pro"))
        has_live_previous = (
            isinstance(previous, dict)
            and bool(previous.get("clientId"))
            and not is_client_expired(previous)
        )

        # Protect a live working proxy on Free plan before releasing it when we are
        # already approaching URnetwork's 5 new proxies / minute hard rate limit.
        if not is_pro and has_live_previous and self._recent_create_count() >= FREE_CREATE_SOFT_LIMIT:
            raise URnetworkAPIError(
                "Approaching URnetwork Free plan rate limit (5 new proxies/min); "
                "kept your current active proxy. Wait ~60s and try again.",
                status=429,
                rate_limit=True,
            )

        # URnetwork counts refused create attempts against the Free plan's 5/minute create
        # rate limit. On Free (1 active proxy cap), releasing the previous client first uses
        # 1 create attempt per rotation instead of 2.
        if not is_pro and isinstance(previous, dict) and previous.get("clientId"):
            remove_hosted_client(token, previous["clientId"], api_base=self._api_base)
            released_prev = True

        try:
            self._record_create_attempt()
            next_client = provision_hosted_proxy(token, target_location, api_base=self._api_base)
        except URnetworkAPIError as exc:
            if exc.rate_limit:
                if released_prev:
                    self._clear_broken_client_locked()
                raise
            if exc.client_limit:
                try:
                    if not released_prev and isinstance(previous, dict) and previous.get("clientId"):
                        remove_hosted_client(token, previous["clientId"], api_base=self._api_base)
                        released_prev = True
                        self._record_create_attempt()
                        next_client = provision_hosted_proxy(token, target_location, api_base=self._api_base)
                    else:
                        active = list_active_proxies(token, api_base=self._api_base)
                        orphaned = [c for c in active if c.get("description") in (CLIENT_DESCRIPTION, "dsh-urnetwork-proxy")]
                        if orphaned:
                            for item in orphaned:
                                remove_hosted_client(token, item["clientId"], api_base=self._api_base)
                            self._record_create_attempt()
                            next_client = provision_hosted_proxy(token, target_location, api_base=self._api_base)
                        elif released_prev:
                            # Give URnetwork a brief moment for remove-client propagation and retry once.
                            time.sleep(0.5)
                            self._record_create_attempt()
                            next_client = provision_hosted_proxy(token, target_location, api_base=self._api_base)
                        else:
                            raise
                except Exception:
                    if released_prev:
                        self._clear_broken_client_locked()
                    raise
            else:
                if released_prev:
                    self._clear_broken_client_locked()
                raise

        self._state["enabled"] = True
        self._state["location"] = target_location
        self._state["activeClient"] = next_client
        self._state["recentLocations"] = push_recent_location(self._state.get("recentLocations"), target_location)
        self._save_state()
        bridge_info = self._push_state_to_bridge()
        self._sync_managed_slot(create_if_missing=True)

        if (not released_prev and isinstance(previous, dict) and previous.get("clientId")
                and previous["clientId"] != next_client.get("clientId")):
            old_id = previous["clientId"]
            threading.Thread(
                target=remove_hosted_client,
                args=(token, old_id),
                kwargs={"api_base": self._api_base},
                daemon=True,
            ).start()
        return bridge_info

    def connect(self, location=None, force_new=False):
        self._load_once()
        if not self._auth.get("token"):
            raise URnetworkAPIError("Sign in with a URnetwork API key or Auth Code first", status=401)
        with self._op_lock:
            self._lock_active = True
            try:
                target = sanitize_location(location) if isinstance(location, dict) else (
                    self._state.get("location") or dict(BEST_AVAILABLE_LOCATION)
                )
                can_reuse = (
                    not bool(force_new)
                    and same_location(self._state.get("location"), target)
                    and isinstance(self._state.get("activeClient"), dict)
                    and not is_client_expired(self._state.get("activeClient"))
                )
                if can_reuse:
                    self._state["enabled"] = True
                    self._state["recentLocations"] = push_recent_location(self._state.get("recentLocations"), target)
                    self._save_state()
                    bridge_info = self._push_state_to_bridge()
                    self._sync_managed_slot(create_if_missing=True)
                    return self._public_status(bridge_info)

                bridge_info = self._provision_fresh_exit_locked(target)
                balance = self._get_balance(force_refresh=True)
                return self._public_status(bridge_info, balance)
            finally:
                self._lock_active = False

    def disconnect(self):
        self._load_once()
        with self._op_lock:
            self._lock_active = True
            try:
                # Keep activeClient cached so re-enabling does not consume Free create quota.
                self._state["enabled"] = False
                self._save_state()
                bridge_info = self._push_state_to_bridge()
                self._sync_managed_slot(create_if_missing=False)
                return self._public_status(bridge_info)
            finally:
                self._lock_active = False

    def logout(self):
        self._load_once()
        with self._op_lock:
            self._lock_active = True
            try:
                old_token = self._auth.get("token")
                old_client_id = (self._state.get("activeClient") or {}).get("clientId")
                self._state = self._default_state()
                self._auth = {"token": "", "tokenType": "", "networkName": ""}
                self._locations_cache = {"fetchedAt": 0.0, "items": []}
                self._balance_cache = {"fetchedAt": 0.0, "value": None}
                self._create_timestamps = []
                bridge_info = self._push_state_to_bridge()
                self._sync_managed_slot(create_if_missing=False)
                for path in (self._auth_file, self._state_file):
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
                if old_token and old_client_id:
                    threading.Thread(
                        target=remove_hosted_client,
                        args=(old_token, old_client_id),
                        kwargs={"api_base": self._api_base},
                        daemon=True,
                    ).start()
                return self._public_status(bridge_info, None)
            finally:
                self._lock_active = False

    def _clean_rotate_locked(
        self,
        target_location,
        max_score=None,
        max_attempts=6,
        require_residential=True,
        skip_current=False,
        reuse_probes=2,
    ):
        if isinstance(max_score, (int, float)) and not isinstance(max_score, bool):
            score_limit = max(5, min(50, int(round(max_score))))
        else:
            score_limit = int(self._state.get("autoHealMaxScore") or 20)
        is_pro = bool((self._balance_cache.get("value") or {}).get("pro"))
        max_cap = 10 if is_pro else 4
        default_attempts = 6 if is_pro else 3
        if isinstance(max_attempts, (int, float)) and not isinstance(max_attempts, bool):
            attempts_limit = max(1, min(max_cap, int(round(max_attempts))))
        else:
            attempts_limit = default_attempts
        req_res = bool(require_residential)
        reuse_limit = max(0, min(3, int(reuse_probes))) if isinstance(reuse_probes, int) else 2

        bridge_url = self._ensure_bridge_started()
        attempts = []
        last_bridge = self.bridge.status()
        last_rep = None
        passed = False
        rate_limited = False
        rate_limit_error = ""
        measurement_down = False
        measurement_error = ""
        provisions_used = 0

        def _probe_once(action_name):
            rep = None
            probe_err = ""
            try:
                rep = probe_exit_reputation_via_bridge(bridge_url, timeout=12.0)
            except Exception as exc:
                probe_err = str(exc)
            ok_gate = rep is not None and meets_purity_gate(rep, max_score=score_limit, require_residential=req_res)
            purity = (rep or {}).get("purity") or {}
            entry = {
                "attempt": len(attempts) + 1,
                "action": action_name,
                "ip": (rep or {}).get("ip"),
                "country": (rep or {}).get("country") or "",
                "city": (rep or {}).get("city") or "",
                "org": (rep or {}).get("org") or "",
                "score": purity.get("score"),
                "tier": purity.get("tier") or ("error" if probe_err else "unknown"),
                "residential": purity.get("residential"),
                "latencyMs": (rep or {}).get("latencyMs"),
                "passed": ok_gate,
            }
            if probe_err:
                entry["error"] = probe_err
            attempts.append(entry)
            return rep, ok_gate, probe_err

        def _is_measurement_failure(rep, probe_err):
            if probe_err:
                return True
            if rep is not None and ((rep.get("purity") or {}).get("tier") == "unknown"):
                return True
            return False

        def _check_oracle_down(rep, probe_err):
            """Verify direct measurement path before burning proxy-create quota."""
            if rep is not None and not probe_err and ((rep.get("purity") or {}).get("tier") == "unknown"):
                oracle = probe_measurement_oracle_direct(timeout=6.0, check_egress=False)
                if not oracle.get("ippureOk"):
                    return True, (
                        "Measurement oracle (IPPure) is unreachable (%s); kept active proxy without rotating."
                        % (oracle.get("error") or "no score")
                    )
                return False, ""
            if probe_err:
                oracle = probe_measurement_oracle_direct(timeout=6.0, check_egress=True)
                if not oracle.get("ippureOk") and not oracle.get("egressOk"):
                    return True, (
                        "Measurement path is unreachable directly (IPPure & Cloudflare failed: %s); "
                        "kept active proxy without rotating." % (oracle.get("error") or probe_err)
                    )
                return False, ""
            return False, ""

        # Stage 1 & 2 (0 create quota): if a live proxy already exists for target_location,
        # check it first and (if alive but dirty) re-probe over a fresh connection before
        # deleting/recreating the hosted proxy on URnetwork.
        can_probe_current = (
            not bool(skip_current)
            and same_location(self._state.get("location"), target_location)
            and isinstance(self._state.get("activeClient"), dict)
            and not is_client_expired(self._state.get("activeClient"))
        )
        if can_probe_current:
            if not self._state.get("enabled"):
                self._state["enabled"] = True
                self._save_state()
                last_bridge = self._push_state_to_bridge()
                self._sync_managed_slot(create_if_missing=True)
            rep0, ok0, err0 = _probe_once("check_current")
            if rep0:
                last_rep = rep0
            if ok0:
                passed = True
            else:
                oracle_down, oracle_reason = _check_oracle_down(rep0, err0)
                if oracle_down:
                    measurement_down = True
                    measurement_error = oracle_reason
                elif rep0 is not None and not err0 and reuse_limit > 0:
                    # Hosted proxies spread connections across providers in the same location.
                    # Try fresh TCP/CONNECT probes on the existing proxy first (0 create quota).
                    # Stop early if the exit stays pinned to the exact same IP.
                    first_ip = rep0.get("ip")
                    for _ in range(reuse_limit):
                        rep_r, ok_r, err_r = _probe_once("reprobe_existing")
                        if rep_r:
                            last_rep = rep_r
                        if ok_r:
                            passed = True
                            break
                        if _is_measurement_failure(rep_r, err_r):
                            o_down, o_reason = _check_oracle_down(rep_r, err_r)
                            if o_down:
                                measurement_down = True
                                measurement_error = o_reason
                            break
                        if first_ip and rep_r.get("ip") == first_ip:
                            break

        # Stage 3: provision fresh hosted proxy exit(s) only if existing proxy did not pass
        # and the measurement oracle itself is healthy.
        if not passed and not measurement_down:
            consecutive_meas_failures = 0
            for _ in range(attempts_limit):
                try:
                    last_bridge = self._provision_fresh_exit_locked(target_location)
                except URnetworkAPIError as exc:
                    if exc.rate_limit:
                        rate_limited = True
                        rate_limit_error = str(exc)
                        if not attempts and not self._state.get("activeClient"):
                            raise
                        break
                    if attempts and self._state.get("activeClient"):
                        rate_limit_error = str(exc)
                        break
                    raise
                provisions_used += 1
                rep_n, ok_n, err_n = _probe_once("new_proxy")
                if rep_n:
                    last_rep = rep_n
                if ok_n:
                    passed = True
                    break
                if _is_measurement_failure(rep_n, err_n):
                    consecutive_meas_failures += 1
                    o_down, o_reason = _check_oracle_down(rep_n, err_n)
                    if o_down:
                        measurement_down = True
                        measurement_error = o_reason
                        break
                    if consecutive_meas_failures >= 2:
                        measurement_down = True
                        measurement_error = (
                            "Measurement probes failed on %d consecutive exits (%s); "
                            "stopped rotating to preserve quota."
                            % (consecutive_meas_failures, err_n or "unscored")
                        )
                        break
                else:
                    consecutive_meas_failures = 0

        self._state["lastCleanRun"] = {
            "at": _now_iso(),
            "location": target_location.get("name") or target_location.get("key"),
            "maxScore": score_limit,
            "passed": passed,
            "rateLimited": rate_limited,
            "measurementDown": measurement_down,
            "provisionsUsed": provisions_used,
            "attempts": attempts,
        }
        if last_rep:
            self._state["lastReputation"] = dict(last_rep, checkedAt=_now_iso())
        self._save_state()
        if last_rep:
            self._sync_managed_slot(rep_info=last_rep, create_if_missing=True)
        balance = self._get_balance(force_refresh=True)
        res = {
            "ok": True,
            "passed": passed,
            "rateLimited": rate_limited,
            "measurementDown": measurement_down,
            "provisionsUsed": provisions_used,
            "maxScore": score_limit,
            "requireResidential": req_res,
            "attempts": attempts,
            "exitIp": last_rep,
            "status": self._public_status(last_bridge, balance),
        }
        if rate_limit_error:
            res["rateLimitError"] = rate_limit_error
        if measurement_error:
            res["measurementError"] = measurement_error
        return res

    def clean_rotate(self, location=None, max_score=None, max_attempts=6, require_residential=True):
        self._load_once()
        if not self._auth.get("token"):
            raise URnetworkAPIError("Sign in with a URnetwork API key or Auth Code first", status=401)
        target = sanitize_location(location) if isinstance(location, dict) else (
            self._state.get("location") or dict(BEST_AVAILABLE_LOCATION)
        )
        with self._op_lock:
            self._lock_active = True
            try:
                return self._clean_rotate_locked(
                    target,
                    max_score=max_score,
                    max_attempts=max_attempts,
                    require_residential=require_residential,
                )
            finally:
                self._lock_active = False

    def set_auto_heal(self, enabled, max_score=None):
        self._load_once()
        with self._op_lock:
            self._lock_active = True
            try:
                self._state["autoHeal"] = bool(enabled)
                if isinstance(max_score, (int, float)) and not isinstance(max_score, bool):
                    self._state["autoHealMaxScore"] = max(5, min(50, int(round(max_score))))
                self._save_state()
                return self._public_status(self.bridge.status())
            finally:
                self._lock_active = False

    def check_ip(self):
        self._load_once()
        bridge_url = self._ensure_bridge_started()
        try:
            info = probe_exit_reputation_via_bridge(bridge_url, timeout=15.0)
        except Exception as exc:
            detail = self.bridge.status().get("lastError") if self._state.get("enabled") else ""
            if detail and detail not in str(exc):
                raise RuntimeError("%s [%s]" % (exc, detail)) from exc
            raise
        self._state["lastReputation"] = dict(info, checkedAt=_now_iso())
        try:
            self._save_state()
        except Exception:
            pass
        if self._state.get("enabled"):
            self._sync_managed_slot(rep_info=info, create_if_missing=False)
        out = dict(info)
        out["ok"] = True
        return out

    # --- Background Two-Strike Auto-Heal Patrol ---

    def _start_patrol(self):
        if self._patrol_thread is not None and self._patrol_thread.is_alive():
            return
        self._stop_event.clear()
        self._patrol_thread = threading.Thread(
            target=self._patrol_loop,
            name="wb-urnetwork-patrol",
            daemon=True,
        )
        self._patrol_thread.start()

    def _patrol_loop(self):
        while not self._stop_event.wait(AUTO_HEAL_INTERVAL_S):
            self._run_health_patrol()

    def _run_health_patrol(self):
        if self._heal_running or self._lock_active:
            return
        if not self._state.get("enabled") or not self._state.get("autoHeal") or not self._auth.get("token"):
            return
        if not self.bridge.is_running():
            return
        self._heal_running = True
        try:
            bridge_url = self.bridge.url
            try:
                https_get_via_bridge(bridge_url, "www.cloudflare.com", "/cdn-cgi/trace", accept="text/plain", timeout=8.0)
                return
            except Exception:
                if self._stop_event.wait(AUTO_HEAL_STRIKE_WAIT_S):
                    return
                if not self._state.get("enabled") or not self._state.get("autoHeal") or self._lock_active:
                    return
                try:
                    https_get_via_bridge(bridge_url, "www.cloudflare.com", "/cdn-cgi/trace", accept="text/plain", timeout=8.0)
                    return
                except Exception as second_err:
                    reason = str(second_err)
                    self._log("[urnetwork] auto-heal triggered after 2 failed probes: %s" % reason)
                    with self._op_lock:
                        self._lock_active = True
                        try:
                            outcome = self._clean_rotate_locked(
                                self._state.get("location") or dict(BEST_AVAILABLE_LOCATION),
                                max_score=self._state.get("autoHealMaxScore") or 20,
                                max_attempts=3,
                                require_residential=True,
                                skip_current=True,
                            )
                            exit_ip = outcome.get("exitIp") or {}
                            purity = exit_ip.get("purity") or {}
                            self._state["lastHeal"] = {
                                "at": _now_iso(),
                                "reason": reason,
                                "ok": True,
                                "passed": bool(outcome.get("passed")),
                                "ip": exit_ip.get("ip"),
                                "tier": purity.get("tier") or "unknown",
                            }
                            self._save_state()
                        finally:
                            self._lock_active = False
        except Exception as exc:
            self._log("[urnetwork] auto-heal failed: %s" % exc)
        finally:
            self._heal_running = False

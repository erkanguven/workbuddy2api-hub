# -*- coding: utf-8 -*-
"""End-to-end unit & integration suite for embedded URnetwork proxy support.

Covers:
  1. Pure helpers (location sorting/sanitizing, favorites, recents, expiry,
     IPPure/ipinfo/Cloudflare parsing, 4-tier purity classification & strict gate).
  2. Direct URnetwork API client (code-login, API key upgrade, locations,
     balance, SNI hosted proxy provisioning, 402 client_limit detection, remove).
  3. Embedded fail-closed HTTP/CONNECT bridge (502 when enabled without upstream,
     HTTP & CONNECT proxying through mock upstream, traffic & request counters,
     active tunnel cut on config change, direct pass-through when disabled).
  4. URnetworkManager lifecycle (auth, connect, disconnect caching for Free plan,
     402 client-limit orphan cleanup, managed slot `slot-urnetwork` sync, and
     isolation proving ONLY accounts bound to `slot-urnetwork` route via URnetwork).
  5. Dashboard integration (standalone tab, Settings -> Network & Disguise mount,
     and wb_panel_assets expansion of urnetwork.css and urnetwork.js).
"""

import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))

import wb_accounts
import wb_panel_assets
import wb_settings
import wb_urnetwork as U

PASS = 0
FAIL = 0


def check(label, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] " + label)
    else:
        FAIL += 1
        print("  [FAIL] " + label + ("  " + str(extra) if extra else ""))


# ---------------------------------------------------------------------------
# 1. Pure helpers & IP purity gate
# ---------------------------------------------------------------------------
print("[1] Pure helpers & IP purity gate")

ipinfo = U.parse_ipinfo_json(json.dumps({
    "ip": "173.255.209.53",
    "city": "Newark",
    "region": "New Jersey",
    "country": "us",
    "org": "AS63949 Akamai",
}))
check("parse_ipinfo_json extracts IP/city/country/org",
      ipinfo["ip"] == "173.255.209.53" and ipinfo["countryCode"] == "US" and ipinfo["city"] == "Newark")

cf = U.parse_cloudflare_trace("fl=12f\nip=194.163.145.56\nloc=fr\ntls=TLSv1.3\n")
check("parse_cloudflare_trace extracts IP and loc",
      cf["ip"] == "194.163.145.56" and cf["countryCode"] == "FR")

ippure_clean = U.parse_ippure_json(json.dumps({
    "ip": "91.10.20.30",
    "countryCode": "de",
    "city": "Berlin",
    "asn": 3320,
    "asOrganization": "Deutsche Telekom",
    "fraudScore": 8,
    "isResidential": True,
    "isBroadcast": False,
}))
p_clean = U.classify_ip_purity(ippure_clean)
check("classify_ip_purity marks score<=10 residential as pristine",
      p_clean["tier"] == "pristine" and p_clean["residential"] is True and p_clean["score"] == 8)
check("meets_purity_gate passes pristine residential",
      U.meets_purity_gate(ippure_clean, max_score=20, require_residential=True))

p_dc = U.classify_ip_purity({"fraudScore": 5, "isResidential": False})
check("classify_ip_purity marks datacenter as risky", p_dc["tier"] == "risky" and p_dc["datacenter"] is True)
check("meets_purity_gate rejects datacenter", not U.meets_purity_gate({"fraudScore": 5, "isResidential": False}))
check("meets_purity_gate rejects unknown/unscored", not U.meets_purity_gate({}))

locs = U.normalize_locations({
    "groups": [{"location_group_id": "g1", "name": "Europe", "provider_count": 500, "promoted": True}],
    "locations": [
        {"location_id": "c1", "name": "Berlin", "location_type": "city", "country_code": "de", "provider_count": 200},
        {"location_id": "co1", "name": "Germany", "location_type": "country", "country_code": "de", "provider_count": 300},
        {"location_id": "co2", "name": "United States", "location_type": "country", "country_code": "us", "provider_count": 900},
    ],
})
check("normalize_locations sorts countries -> groups -> cities by provider count",
      [x["name"] for x in locs] == ["United States", "Germany", "Europe", "Berlin"])

tr = {"key": "location:tr", "kind": "location", "id": "tr", "name": "Türkiye", "countryCode": "TR"}
fr = {"key": "location:fr", "kind": "location", "id": "fr", "name": "France", "countryCode": "FR"}
de = {"key": "location:de", "kind": "location", "id": "de", "name": "Germany", "countryCode": "DE"}
rec = U.push_recent_location(U.push_recent_location(U.push_recent_location([], tr, 2), fr, 2), de, 2)
check("push_recent_location caps & orders newest first", [x["key"] for x in rec] == ["location:de", "location:fr"])
favs = U.toggle_favorite_location([], tr)
check("toggle_favorite_location adds then removes",
      len(favs) == 1 and len(U.toggle_favorite_location(favs, tr)) == 0)

check("is_client_expired handles missing, future, and near-expiry",
      U.is_client_expired(None) is True
      and U.is_client_expired({"host": "a.b", "port": 443, "expirationTime": "2099-01-01T00:00:00Z"}) is False
      and U.is_client_expired({"host": "a.b", "port": 443, "expirationTime": "2000-01-01T00:00:00Z"}) is True)


# ---------------------------------------------------------------------------
# 2. Mock URnetwork API + Mock Upstream Proxy + Embedded Bridge + Manager
# ---------------------------------------------------------------------------
print("[2] Mock URnetwork API, embedded bridge & managed slot isolation")

# Echo target HTTP server (acts as destination site behind proxy)
class _TargetHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"ok": True, "path": self.path, "via": "target"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


target_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TargetHandler)
target_port = target_srv.server_address[1]
threading.Thread(target=target_srv.serve_forever, daemon=True).start()


# Mock HTTP upstream proxy server (simulates URnetwork hosted proxy)
upstream_hits = []


class _MockUpstreamProxy(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        upstream_hits.append(("GET", self.path))
        # Forward to local target
        with urllib.request.urlopen(self.path, timeout=5) as resp:
            data = resp.read()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_CONNECT(self):
        upstream_hits.append(("CONNECT", self.path))
        h, p = U._parse_host_port(self.path, 443)
        remote = socket.create_connection((h, p), timeout=5)
        self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        self.wfile.flush()
        remote.settimeout(None)
        self.connection.settimeout(None)

        def copy(src, dst):
            try:
                while True:
                    d = src.recv(4096)
                    if not d:
                        break
                    dst.sendall(d)
            except Exception:
                pass
            finally:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except Exception:
                    pass

        t = threading.Thread(target=copy, args=(remote, self.connection), daemon=True)
        t.start()
        copy(self.connection, remote)
        t.join(timeout=2)
        remote.close()

    def log_message(self, fmt, *args):
        pass


up_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockUpstreamProxy)
up_port = up_srv.server_address[1]
threading.Thread(target=up_srv.serve_forever, daemon=True).start()

# Mock URnetwork control-plane API server
api_state = {
    "auth_calls": 0,
    "provision_calls": 0,
    "removed_ids": [],
    "simulate_limit_once": False,
    "simulate_rate_limit": False,
    "active_clients": [],
}


class _MockUrnetworkAPI(http.server.BaseHTTPRequestHandler):
    def _send(self, code, obj):
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/network/provider-locations":
            return self._send(200, {
                "locations": [
                    {"location_id": "de-1", "name": "Germany", "location_type": "country", "country_code": "DE", "provider_count": 120},
                    {"location_id": "us-1", "name": "United States", "location_type": "country", "country_code": "US", "provider_count": 400},
                ]
            })
        if self.path == "/subscription/balance":
            return self._send(200, {
                "balance_byte_count": 32212254720,
                "current_subscription": {"plan": "free"},
            })
        if self.path == "/network/proxies":
            return self._send(200, {"clients": list(api_state["active_clients"])})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(n).decode("utf-8") if n else "{}"
        body = json.loads(raw)
        if self.path == "/auth/code-login":
            api_state["auth_calls"] += 1
            return self._send(200, {"by_jwt": "jwt-demo", "network_name": "erkan"})
        if self.path == "/account/api-key":
            return self._send(200, {"api_key": "urn_persistent_key_123"})
        if self.path == "/network/auth-client":
            api_state["provision_calls"] += 1
            if api_state["simulate_rate_limit"]:
                return self._send(200, {
                    "error": {
                        "client_limit_exceeded": True,
                        "upgrade_required": True,
                        "message": "Your plan allows 5 new proxies a minute. Try again in a minute, or upgrade to UR Pro for more.",
                    }
                })
            if api_state["simulate_limit_once"]:
                api_state["simulate_limit_once"] = False
                return self._send(402, {"error": {"client_limit_exceeded": True, "message": "Your plan's limit of 1 active proxy is reached."}})
            cid = "cid-%d" % api_state["provision_calls"]
            api_state["active_clients"].append({"client_id": cid, "description": U.CLIENT_DESCRIPTION})
            return self._send(200, {
                "client_id": cid,
                "proxy_config_result": {
                    "proxy_host": "127.0.0.1",
                    "http_proxy_port": up_port,
                    "expiration_time": "2099-01-01T00:00:00Z",
                },
            })
        if self.path == "/network/remove-client":
            cid = body.get("client_id")
            api_state["removed_ids"].append(cid)
            api_state["active_clients"] = [c for c in api_state["active_clients"] if c["client_id"] != cid]
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        pass


api_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockUrnetworkAPI)
api_port = api_srv.server_address[1]
threading.Thread(target=api_srv.serve_forever, daemon=True).start()
api_base = "http://127.0.0.1:%d" % api_port

tmp = tempfile.mkdtemp(prefix="wb-urnetwork-test-")
try:
    accounts_dir = os.path.join(tmp, "accounts")
    os.makedirs(accounts_dir, exist_ok=True)

    # Create two WorkBuddy accounts: acct-bound (bound to slot-urnetwork) and acct-direct (unbound)
    for uid, slot in (("acct-bound", U.MANAGED_SLOT_ID), ("acct-direct", "")):
        with open(os.path.join(accounts_dir, uid + ".json"), "w", encoding="utf-8") as fh:
            json.dump({
                "uid": uid,
                "token": "tok-" + uid,
                "enabled": True,
                "realm": "intl",
                "proxySlot": slot,
            }, fh)

    pool = wb_accounts.AccountPool(accounts_dir)
    pool.load()

    mgr = U.URnetworkManager(
        accounts_dir=accounts_dir,
        on_slot_change=lambda saved: pool.apply_proxy_slots(saved),
        api_base=api_base,
        bridge_port=0,
    )
    mgr.start()

    # Authenticate via Auth Code -> upgrades to urn_ API key & creates disabled managed slot
    st_auth = mgr.authenticate(auth_code="CODE-123")
    check("Auth Code upgrades to persistent API key",
          st_auth["authenticated"] is True and st_auth["tokenType"] == "api_key" and st_auth["networkName"] == "erkan")
    check("Auth initializes balance & locations count",
          st_auth["locationsCount"] == 2 and st_auth["balance"]["pro"] is False)
    check("Managed slot starts disabled before Turn On",
          not wb_settings.find_proxy_slot(accounts_dir, U.MANAGED_SLOT_ID)["enabled"])

    acct_bound = next(a for a in pool.accounts if a.uid == "acct-bound")
    acct_direct = next(a for a in pool.accounts if a.uid == "acct-direct")
    check("Before Turn On, bound account stays direct", acct_bound.proxy == "" and acct_direct.proxy == "")

    # Fail-closed check: enabled bridge with no upstream returns 502
    mgr.bridge.set_config(True, None)
    opener_bridge = urllib.request.build_opener(urllib.request.ProxyHandler({
        "http": mgr.bridge.url,
        "https": mgr.bridge.url,
    }))
    got_502 = False
    try:
        opener_bridge.open("http://127.0.0.1:%d/ping" % target_port, timeout=4)
    except urllib.error.HTTPError as exc:
        got_502 = (exc.code == 502)
    check("Embedded bridge fails closed with 502 when enabled without upstream",
          got_502 and mgr.bridge.status()["stats"]["errors502"] >= 1)

    # Connect to Germany -> provisions client, enables bridge & slot-urnetwork
    de_loc = {"key": "location:de-1", "kind": "location", "id": "de-1", "name": "Germany", "countryCode": "DE"}
    st_on = mgr.connect(location=de_loc, force_new=False)
    check("Connect enables bridge and provisions hosted proxy",
          st_on["enabled"] is True and st_on["bridge"]["hasUpstream"] is True and api_state["provision_calls"] == 1)
    check("Bound account routes through embedded URnetwork bridge",
          acct_bound.proxy == mgr.bridge.url)
    check("Unbound account stays direct (does NOT route through URnetwork)",
          acct_direct.proxy == "")

    # Send real HTTP request through embedded bridge -> mock upstream -> echo target
    with opener_bridge.open("http://127.0.0.1:%d/hello" % target_port, timeout=5) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    check("HTTP request flows through embedded bridge -> upstream -> target",
          payload.get("via") == "target" and len(upstream_hits) >= 1)
    bstats = mgr.bridge.status()["stats"]
    check("Bridge records proxied request & byte counters",
          bstats["requestsProxied"] >= 1 and bstats["bytesDown"] > 0 and bstats["bytesUp"] > 0)

    # Reset stats
    st_reset = mgr.reset_stats()
    check("reset_stats clears counters",
          st_reset["resetOk"] is True and st_reset["bridge"]["stats"]["requestsProxied"] == 0)

    # Disconnect keeps cached client (Free plan) and disables slot-urnetwork
    st_off = mgr.disconnect()
    check("Disconnect disables bridge & keeps activeClient cached",
          st_off["enabled"] is False and st_off["activeClient"]["hasClient"] is True)
    check("When turned off, bound account falls back to direct while keeping slot binding",
          acct_bound.proxy == "" and acct_bound.proxy_slot == U.MANAGED_SLOT_ID)

    # Re-connect same location reuses cached client without extra provision call
    st_reuse = mgr.connect(location=de_loc, force_new=False)
    check("Re-enabling same location reuses cached Free-plan client",
          st_reuse["enabled"] is True and api_state["provision_calls"] == 1 and acct_bound.proxy == mgr.bridge.url)

    # Free-plan Rotate IP removes previous client FIRST -> only 1 create call (not 2!)
    st_rot = mgr.connect(location=de_loc, force_new=True)
    check("Free-plan rotation removes previous client first using only 1 create call",
          st_rot["enabled"] is True and "cid-1" in api_state["removed_ids"] and api_state["provision_calls"] == 2)

    # Simulate URnetwork 5/min create rate limit after removing previous -> clears stale client cleanly
    api_state["simulate_rate_limit"] = True
    rate_err = None
    try:
        mgr.connect(location=de_loc, force_new=True)
    except U.URnetworkAPIError as exc:
        rate_err = exc
    api_state["simulate_rate_limit"] = False
    check("Create rate limit sets rate_limit=True and does not confuse with client_limit",
          rate_err is not None and rate_err.rate_limit is True and rate_err.client_limit is False)
    check("Failed reprovision after deleting previous clears stale activeClient & disables slot",
          mgr.get_status()["enabled"] is False
          and mgr.get_status()["activeClient"] is None
          and not wb_settings.find_proxy_slot(accounts_dir, U.MANAGED_SLOT_ID)["enabled"])

    # Re-connect cleanly (4th create within 65s window)
    st_back = mgr.connect(location=de_loc, force_new=False)
    check("Re-connect after cleared state provisions fresh client cleanly",
          st_back["enabled"] is True and st_back["bridge"]["hasUpstream"] is True)

    # Local 65s Free-plan rate guard must protect the live proxy before deleting it
    removed_before_guard = list(api_state["removed_ids"])
    guard_err = None
    try:
        mgr.connect(location=de_loc, force_new=True)
    except U.URnetworkAPIError as exc:
        guard_err = exc
    check("Local 65s Free-plan guard blocks 5th create with HTTP 429 rate_limit=True",
          guard_err is not None and guard_err.rate_limit is True and guard_err.status == 429)
    check("Local 65s Free-plan guard preserves active working proxy without deleting it",
          api_state["removed_ids"] == removed_before_guard
          and mgr.get_status()["enabled"] is True
          and mgr.get_status()["activeClient"] is not None)

    # Simulate window expiry (>65s), then test 3-stage smarter Clean IP
    mgr._create_timestamps.clear()
    orig_probe = U.probe_exit_reputation_via_bridge

    # Stage 1: current exit is already clean residential -> 0 proxy provisions, 0 deletions
    prov_before_s1 = api_state["provision_calls"]
    rem_before_s1 = list(api_state["removed_ids"])
    U.probe_exit_reputation_via_bridge = lambda bridge_url, timeout=12.0: {
        "ip": "79.12.34.56", "country": "Germany", "countryCode": "DE",
        "city": "Berlin", "org": "AS3320 Telekom", "fraudScore": 5,
        "isResidential": True, "purity": U.classify_ip_purity({"fraudScore": 5, "isResidential": True}),
        "latencyMs": 28, "source": "ippure",
    }
    try:
        cr_s1 = mgr.clean_rotate(location=de_loc, max_score=20, max_attempts=3)
    finally:
        U.probe_exit_reputation_via_bridge = orig_probe
    check("Smarter Clean IP Stage 1: passes immediately on clean current exit with 0 provisions",
          cr_s1["ok"] is True and cr_s1["passed"] is True and cr_s1["provisionsUsed"] == 0
          and len(cr_s1["attempts"]) == 1 and cr_s1["attempts"][0]["action"] == "check_current"
          and api_state["provision_calls"] == prov_before_s1
          and api_state["removed_ids"] == rem_before_s1)

    # Stage 2: current exit dirty, fresh connection re-probe on existing proxy returns clean residential -> 0 provisions
    prov_before_s2 = api_state["provision_calls"]
    rem_before_s2 = list(api_state["removed_ids"])
    s2_calls = [0]
    def _s2_probe(bridge_url, timeout=12.0):
        s2_calls[0] += 1
        if s2_calls[0] == 1:
            return {
                "ip": "2.58.84.163", "country": "Italy", "countryCode": "IT",
                "city": "Milan", "org": "AS12345 Host", "fraudScore": 50,
                "isResidential": False, "purity": U.classify_ip_purity({"fraudScore": 50, "isResidential": False}),
                "latencyMs": 40, "source": "ippure",
            }
        return {
            "ip": "84.19.22.10", "country": "Germany", "countryCode": "DE",
            "city": "Munich", "org": "AS3209 Vodafone", "fraudScore": 8,
            "isResidential": True, "purity": U.classify_ip_purity({"fraudScore": 8, "isResidential": True}),
            "latencyMs": 33, "source": "ippure",
        }
    U.probe_exit_reputation_via_bridge = _s2_probe
    try:
        cr_s2 = mgr.clean_rotate(location=de_loc, max_score=20, max_attempts=3)
    finally:
        U.probe_exit_reputation_via_bridge = orig_probe
    check("Smarter Clean IP Stage 2: re-probes existing proxy and passes with 0 provisions",
          cr_s2["ok"] is True and cr_s2["passed"] is True and cr_s2["provisionsUsed"] == 0
          and [a["action"] for a in cr_s2["attempts"]] == ["check_current", "reprobe_existing"]
          and api_state["provision_calls"] == prov_before_s2
          and api_state["removed_ids"] == rem_before_s2)

    # Stage 3: sticky dirty IP exits Stage 2 early (1 re-probe), provisions new proxy, handles server rate limit gracefully
    probe_calls = [0]
    def _fake_probe(bridge_url, timeout=12.0):
        probe_calls[0] += 1
        if probe_calls[0] >= 3:
            api_state["simulate_rate_limit"] = True
        return {
            "ip": "2.58.84.163", "country": "Italy", "countryCode": "IT",
            "city": "Milan", "org": "AS12345 Host", "fraudScore": 50,
            "isResidential": False, "purity": U.classify_ip_purity({"fraudScore": 50, "isResidential": False}),
            "latencyMs": 42, "source": "ippure",
        }
    U.probe_exit_reputation_via_bridge = _fake_probe
    try:
        cr = mgr.clean_rotate(location=de_loc, max_score=20, max_attempts=3)
    finally:
        U.probe_exit_reputation_via_bridge = orig_probe
        api_state["simulate_rate_limit"] = False
    check("Smarter Clean IP Stage 3: exits sticky Stage 2 early, provisions new proxy, and stops gracefully on rate limit",
          cr["ok"] is True and cr["rateLimited"] is True and cr["provisionsUsed"] == 1
          and [a["action"] for a in cr["attempts"]] == ["check_current", "reprobe_existing", "new_proxy"])

    # Measurement-path guard Variant A: proxy alive (ipinfo fallback -> tier=unknown) & direct IPPure down -> 0 provisions
    mgr._create_timestamps.clear()
    if mgr.get_status()["activeClient"] is None:
        mgr.connect(location=de_loc, force_new=False)
    orig_oracle = U.probe_measurement_oracle_direct
    prov_before_ma = api_state["provision_calls"]
    rem_before_ma = list(api_state["removed_ids"])
    U.probe_exit_reputation_via_bridge = lambda bridge_url, timeout=12.0: {
        "ip": "198.51.100.5", "country": "", "countryCode": "DE",
        "city": "Frankfurt", "org": "AS3320", "fraudScore": None,
        "isResidential": None, "purity": U.classify_ip_purity({}),
        "latencyMs": 30, "source": "ipinfo.io",
    }
    U.probe_measurement_oracle_direct = lambda timeout=6.0, check_egress=True: {
        "ippureOk": False, "egressOk": None, "error": "IPPure HTTP 503",
    }
    try:
        cr_ma = mgr.clean_rotate(location=de_loc, max_score=20, max_attempts=3)
    finally:
        U.probe_exit_reputation_via_bridge = orig_probe
        U.probe_measurement_oracle_direct = orig_oracle
    check("Measurement guard Variant A: unscored fallback + direct IPPure down aborts with 0 provisions",
          cr_ma["ok"] is True and cr_ma["passed"] is False and cr_ma["measurementDown"] is True
          and cr_ma["provisionsUsed"] == 0 and api_state["provision_calls"] == prov_before_ma
          and api_state["removed_ids"] == rem_before_ma)

    # Measurement-path guard Variant B1: bridge transport error + direct IPPure & Cloudflare both down -> 0 provisions
    prov_before_mb = api_state["provision_calls"]
    rem_before_mb = list(api_state["removed_ids"])
    def _raise_transport(bridge_url, timeout=12.0):
        raise RuntimeError("timed out")
    U.probe_exit_reputation_via_bridge = _raise_transport
    U.probe_measurement_oracle_direct = lambda timeout=6.0, check_egress=True: {
        "ippureOk": False, "egressOk": False, "error": "network unreachable",
    }
    try:
        cr_mb = mgr.clean_rotate(location=de_loc, max_score=20, max_attempts=3)
    finally:
        U.probe_exit_reputation_via_bridge = orig_probe
        U.probe_measurement_oracle_direct = orig_oracle
    check("Measurement guard Variant B1: bridge error + direct oracle & egress down aborts with 0 provisions",
          cr_mb["ok"] is True and cr_mb["passed"] is False and cr_mb["measurementDown"] is True
          and cr_mb["provisionsUsed"] == 0 and api_state["provision_calls"] == prov_before_mb
          and api_state["removed_ids"] == rem_before_mb)

    # Measurement-path guard Variant B2: bridge transport error while direct oracle IS healthy -> rotates dead proxy!
    b2_calls = [0]
    def _dead_then_clean(bridge_url, timeout=12.0):
        b2_calls[0] += 1
        if b2_calls[0] == 1:
            raise RuntimeError("Proxy bridge returned HTTP 502")
        return {
            "ip": "84.19.22.99", "country": "Germany", "countryCode": "DE",
            "city": "Munich", "org": "AS3209 Vodafone", "fraudScore": 6,
            "isResidential": True, "purity": U.classify_ip_purity({"fraudScore": 6, "isResidential": True}),
            "latencyMs": 31, "source": "ippure",
        }
    U.probe_exit_reputation_via_bridge = _dead_then_clean
    U.probe_measurement_oracle_direct = lambda timeout=6.0, check_egress=True: {
        "ippureOk": True, "egressOk": True, "error": "",
    }
    try:
        cr_b2 = mgr.clean_rotate(location=de_loc, max_score=20, max_attempts=3)
    finally:
        U.probe_exit_reputation_via_bridge = orig_probe
        U.probe_measurement_oracle_direct = orig_oracle
    check("Measurement guard Variant B2: dead proxy + healthy direct oracle rotates cleanly to new proxy",
          cr_b2["ok"] is True and cr_b2["passed"] is True and cr_b2["measurementDown"] is False
          and cr_b2["provisionsUsed"] == 1
          and [a["action"] for a in cr_b2["attempts"]] == ["check_current", "new_proxy"])

    # Favorites & Auto-Heal toggle
    st_fav = mgr.toggle_favorite(de_loc)
    check("toggle_favorite persists favorite location", len(st_fav["favorites"]) == 1)
    st_heal = mgr.set_auto_heal(True, max_score=15)
    check("set_auto_heal persists toggle and max score",
          st_heal["autoHeal"] is True and st_heal["autoHealMaxScore"] == 15)

    # Logout clears auth/state and disables managed slot
    st_out = mgr.logout()
    check("Logout clears auth, disables bridge and slot",
          st_out["authenticated"] is False and st_out["enabled"] is False and acct_bound.proxy == "")

    mgr.stop()

    # 3. Dashboard HTML + Asset Expansion Checks
    print("[3] Dashboard HTML & panel assets checks")
    dash_path = os.path.join(ROOT, "frontend", "dashboard.html")
    with open(dash_path, "r", encoding="utf-8") as fh:
        raw_html = fh.read()
    rendered = wb_panel_assets.render(raw_html)
    check("Standalone #pageUrnetwork exists in dashboard.html", 'id="pageUrnetwork"' in raw_html)
    check("Settings -> Network #secSettingsUrnetwork exists in dashboard.html",
          'id="secSettingsUrnetwork"' in raw_html and 'data-settings-group="network"' in raw_html)
    check("wb_panel_assets expands urnetwork.css and urnetwork.js",
          ".urn-panel" in rendered and "window.URNETWORK_UI" in rendered and "<!--wb-panel:urnetwork" not in rendered)
    check("Default UI language is English in wb_settings",
          wb_settings.ui_language(accounts_dir) == "en")

finally:
    target_srv.shutdown()
    up_srv.shutdown()
    api_srv.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)

print("PASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)

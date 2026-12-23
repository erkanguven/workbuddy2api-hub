"""Proxy slot configuration, discovery and subscription bridge synchronization.

The proxy supplies live application state explicitly; this module never imports the launcher.
"""

import json
import os
import sys
import time

import wb_codearts
import wb_raccoon
import wb_settings
import wb_urnetwork


def _urnetwork_manager(app):
    mgr = getattr(app, "URNETWORK", None)
    if mgr is None:
        mgr = app.ensure_urnetwork()
    return mgr


def _urnetwork_bound_count(app):
    count = 0
    if getattr(app, "POOL", None):
        for account in app.POOL.accounts:
            if account.proxy_slot == wb_urnetwork.MANAGED_SLOT_ID and account.enabled:
                count += 1
    try:
        for account in wb_codearts.pool_for(app.ACCOUNTS_DIR).accounts:
            if account.proxy_slot == wb_urnetwork.MANAGED_SLOT_ID and not account.disabled:
                count += 1
    except Exception:
        pass
    try:
        for account in wb_raccoon.pool_for(app.ACCOUNTS_DIR).accounts:
            if account.proxy_slot == wb_urnetwork.MANAGED_SLOT_ID and not account.disabled:
                count += 1
    except Exception:
        pass
    return count


def _attach_slot_meta(app, data):
    if isinstance(data, dict):
        if "slotId" in data:
            data["slotBound"] = _urnetwork_bound_count(app)
        if isinstance(data.get("status"), dict) and "slotId" in data["status"]:
            data["status"]["slotBound"] = _urnetwork_bound_count(app)
    return data


def urnetwork_get(app, handler, path, query):
    """URnetwork proxy GET endpoints (panel-authenticated)."""
    mgr = _urnetwork_manager(app)
    refresh = (query.get("refresh") or [""])[0] == "1"
    try:
        if path == "/proxy/urnetwork/status":
            return handler._json(200, _attach_slot_meta(app, mgr.get_status(refresh=refresh)))
        if path == "/proxy/urnetwork/locations":
            return handler._json(200, mgr.get_locations(refresh=refresh))
        if path == "/proxy/urnetwork/ip":
            return handler._json(200, mgr.check_ip())
        return handler._json(404, {"ok": False, "error": "not found"})
    except wb_urnetwork.URnetworkAPIError as exc:
        if exc.rate_limit:
            code = 429
        elif exc.status in (400, 401, 403, 404, 429):
            code = exc.status
        else:
            code = 502
        return handler._json(code, {"ok": False, "error": str(exc)})
    except Exception as exc:
        return handler._json(502, {"ok": False, "error": str(exc)})


def urnetwork_post(app, handler, path, payload):
    """URnetwork proxy POST endpoints (panel-authenticated)."""
    mgr = _urnetwork_manager(app)
    try:
        if path == "/proxy/urnetwork/auth":
            res = mgr.authenticate(
                api_key=payload.get("apiKey") or "",
                auth_code=payload.get("authCode") or "",
            )
            return handler._json(200, _attach_slot_meta(app, res))
        if path == "/proxy/urnetwork/connect":
            res = mgr.connect(
                location=payload.get("location"),
                force_new=bool(payload.get("forceNew")),
            )
            return handler._json(200, _attach_slot_meta(app, res))
        if path == "/proxy/urnetwork/disconnect":
            res = mgr.disconnect()
            return handler._json(200, _attach_slot_meta(app, res))
        if path == "/proxy/urnetwork/logout":
            res = mgr.logout()
            return handler._json(200, _attach_slot_meta(app, res))
        if path == "/proxy/urnetwork/favorites":
            res = mgr.toggle_favorite(payload.get("location"))
            return handler._json(200, _attach_slot_meta(app, res))
        if path == "/proxy/urnetwork/stats/reset":
            res = mgr.reset_stats()
            return handler._json(200, _attach_slot_meta(app, res))
        if path == "/proxy/urnetwork/clean-rotate":
            res = mgr.clean_rotate(
                location=payload.get("location"),
                max_score=payload.get("maxScore"),
                max_attempts=payload.get("maxAttempts", 6),
                require_residential=payload.get("requireResidential", True) is not False,
            )
            return handler._json(200, _attach_slot_meta(app, res))
        if path == "/proxy/urnetwork/auto-heal":
            res = mgr.set_auto_heal(
                enabled=bool(payload.get("enabled")),
                max_score=payload.get("maxScore"),
            )
            return handler._json(200, _attach_slot_meta(app, res))
        return handler._json(404, {"ok": False, "error": "not found"})
    except wb_urnetwork.URnetworkAPIError as exc:
        if path == "/proxy/urnetwork/auth":
            code = 400
        elif exc.rate_limit:
            code = 429
        elif exc.status in (400, 401, 403, 404, 429):
            code = exc.status
        else:
            code = 502
        return handler._json(code, {"ok": False, "error": str(exc)})
    except Exception as exc:
        code = 400 if path in ("/proxy/urnetwork/auth", "/proxy/urnetwork/favorites", "/proxy/urnetwork/auto-heal") else 502
        return handler._json(code, {"ok": False, "error": str(exc)})


def proxy_slots(app, handler, path, payload):
    """Proxy-slot management (panel-authenticated)."""
    if path.startswith("/proxy/urnetwork/"):
        return urnetwork_post(app, handler, path, payload)
    if path == "/proxy/slots":
        return handler._json(200, {"slots": app.proxy_slots_view()})
    if path == "/proxy/slots/save":
        raw = payload.get("slots")
        if not isinstance(raw, list):
            return handler._error(400, "slots must be a list", "invalid_request_error")
        cleaned = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            # Normalized by the same helper the store uses, so the probed
            # exit fields the panel echoes back survive a save instead of
            # being dropped by a second, hand-written field list here.
            entry = wb_settings._clean_slot_entry(item)
            if entry is not None:
                cleaned.append(entry)
        try:
            saved = wb_settings.set_proxy_slots(app.ACCOUNTS_DIR, cleaned)
        except wb_settings.SettingsCorrupt as exc:
            return handler._error(409, str(exc), "settings_corrupt")
        if app.POOL:
            # A slot may have been removed: unbind anyone still naming it
            # before recomputing, so a stale id cannot survive.
            dropped = wb_settings.drop_missing_bindings(app.POOL, saved)
            app.POOL.apply_proxy_slots(saved)
            if dropped:
                app.log("proxy slots: unbound %d account(s) from removed slots"
                    % dropped)
        try:
            dropped_ca = wb_codearts.drop_missing_bindings(app.ACCOUNTS_DIR, saved)
            if dropped_ca:
                app.log("proxy slots: unbound %d CodeArts account(s) from "
                    "removed slots" % dropped_ca)
        except Exception as exc:
            app.log("proxy slots: CodeArts rebind failed: %s" % exc)
        try:
            dropped_rc = wb_raccoon.drop_missing_bindings(app.ACCOUNTS_DIR, saved)
            if dropped_rc:
                app.log("proxy slots: unbound %d Raccoon account(s) from "
                    "removed slots" % dropped_rc)
        except Exception as exc:
            app.log("proxy slots: Raccoon rebind failed: %s" % exc)
        app.log("proxy slots saved: %d slot(s)" % len(saved))
        return handler._json(200, {"slots": app.proxy_slots_view()})
    if path == "/proxy/slots/test":
        slot_id = str(payload.get("id") or "").strip()
        slot = wb_settings.find_proxy_slot(app.ACCOUNTS_DIR, slot_id)
        if slot is None:
            return handler._error(404, "no such proxy slot")
        probe = app.probe_proxy_intel(slot["url"])
        reply = dict(probe)
        reply["id"] = slot_id
        reply["slot"] = None
        if probe["ok"]:
            # Remember what the exit turned out to be, so the panel shows it
            # without probing again. `ok` covers the IP probe only: when the
            # geo lookup came back with nothing, the exit info already stored
            # is kept rather than overwritten with blanks - a blip at the
            # lookup must not lose what the last good probe learned.
            updated_fields = {
                "ip": probe["exit_ip"],
                "probed_at": int(time.time()),
            }
            if probe.get("intel_ok"):
                updated_fields.update({
                    "country": probe["country"],
                    "country_code": probe["country_code"],
                    "ip_type": probe["ip_type"],
                    "isp": probe["isp"],
                    "asn": probe["asn"],
                })
            else:
                app.log("proxy slots: %s probed %s but the geo lookup returned "
                    "nothing; keeping the exit info already stored"
                    % (slot_id, probe["exit_ip"] or "-"))
            # The name is deliberately left alone. An empty name is how the
            # store marks a slot as auto-named ("label this slot by its
            # exit"), and slot_label() derives that label from the country
            # and kind it shows - writing the derived text into the name
            # would freeze it to the exit it happened to have at the time.
            updated = wb_settings.update_proxy_slot(
                app.ACCOUNTS_DIR,
                slot_id,
                updated_fields,
            )
            reply["slot"] = updated
            reply["name"] = (updated or {}).get("name", "")
        return handler._json(200, reply)
    if path == "/proxy/discover":
        return handler._json(200, {"candidates": app.discover_proxy_slots()})
    if path == "/proxy/subbridge":
        return handler._handle_proxy_subbridge(payload)
    return handler._error(404, "not found", "invalid_request_error")


def proxy_subbridge(app, handler, payload):
    """Manage subscription sources and synchronize their proxy slots."""
    import subprocess

    action = str(payload.get("action") or "test").strip()
    if action not in ("test", "list", "refresh", "apply"):
        return handler._error(400, "unsupported subbridge action",
                           "invalid_request_error")
    env = dict(os.environ)
    env.setdefault("WB_SUBBRIDGE_HOST", app.SUBBRIDGE_HOST)
    env.setdefault("WB_SUBBRIDGE_PORT_START", str(app.SUBBRIDGE_PORT_START))
    env.setdefault("WB_SUBBRIDGE_PORT_COUNT", str(app.SUBBRIDGE_PORT_COUNT))
    env.setdefault("WB_SUBBRIDGE_CONTROLLER_ADDR", "172.17.0.1:19090")
    secret = ""
    try:
        with open("/etc/default/wb-sub-bridge", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("WB_SUBBRIDGE_SECRET="):
                    secret = line.strip().split("=", 1)[1]
                    break
    except OSError:
        pass

    converter = os.environ.get("WB_SUBBRIDGE_SCRIPT") or os.path.join(
        os.path.dirname(os.path.abspath(app.__file__)), "wb_subbridge.py")
    script = [sys.executable, converter, "--json"]
    wanted_subs = payload.get("subs")
    if isinstance(wanted_subs, list):
        cleaned = [str(item).strip() for item in wanted_subs
                   if str(item).strip()]
        script += ["--set-subs", json.dumps(cleaned, ensure_ascii=False)]
        if action == "test":
            action = "list"
    if action == "test":
        script += ["--probe-controller"]
    elif action == "list":
        script += ["--list"]
    elif action == "apply":
        nodes = payload.get("nodes")
        if not isinstance(nodes, list) or not nodes:
            return handler._error(400, "apply requires nodes",
                               "invalid_request_error")
        script += ["--render", "--nodes", json.dumps(nodes,
                                                    ensure_ascii=False)]
    else:
        script += ["--render"]

    try:
        proc = subprocess.run(
            script,
            env={**env, "WB_SUBBRIDGE_SECRET": secret},
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    except FileNotFoundError:
        return handler._error(503, "subbridge converter is not installed",
                           "invalid_request_error")
    except subprocess.TimeoutExpired:
        return handler._error(504, "subbridge converter timed out",
                           "invalid_request_error")

    result = None
    for line in reversed((proc.stdout or "").splitlines()):
        try:
            candidate = json.loads(line)
        except Exception:
            continue
        if isinstance(candidate, dict):
            result = candidate
            break
    if result is None:
        result = {
            "ok": False,
            "error": (proc.stderr or "converter output invalid")[:300],
        }
    result["mode"] = action
    if not result.get("ok") or action in ("test", "list"):
        return handler._json(200, result)

    # The .path unit reloads mihomo after config.yaml changes. Give the
    # controller time to bind every listener, then probe concurrently and
    # retain failed nodes as disabled slots instead of silently dropping
    # them.
    time.sleep(2)
    probes = app.probe_subbridge_listeners(result.get("listeners") or [])
    result["reachable"] = probes
    result["slots_total"] = len(probes)
    result["slots_ready"] = sum(1 for item in probes if item.get("ok"))
    result["ok"] = True
    if payload.get("import") or action == "refresh":
        current = app.proxy_slots_view()
        slots = app.reconcile_subbridge_slots(current, probes)
        saved = wb_settings.set_proxy_slots(app.ACCOUNTS_DIR, slots)
        if app.POOL:
            dropped = wb_settings.drop_missing_bindings(app.POOL, saved)
            app.POOL.apply_proxy_slots(saved)
            if dropped:
                app.log("proxy slots: unbound %d account(s) from removed "
                    "subbridge slots" % dropped)
        result["imported"] = len(probes)
        result["slots_raw"] = len(saved)
        app.log("subbridge slots synchronized: %d total, %d ready"
            % (result["slots_total"], result["slots_ready"]))
    return handler._json(200, result)

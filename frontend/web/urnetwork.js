/* Embedded URnetwork Proxy UI controller (English-only, dual-mounted in tab & Settings) */
(function () {
  'use strict';

  var API_BASE = '/proxy/urnetwork';
  var BEST_AVAILABLE = {
    key: 'best_available',
    kind: 'best_available',
    id: '',
    name: 'Best Available',
    countryCode: '',
    type: 'auto',
    providerCount: 0,
  };

  var state = {
    status: null,
    locations: [],
    search: '',
    credential: '',
    busy: '',
    error: '',
    notice: '',
    exitIp: null,
    cleanLog: null,
    showCleanLog: false,
    pollTimer: null,
    tickTimer: null,
    activeMount: '',
  };

  var workbenchEl = null;

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatBytes(n) {
    var v = Number(n) || 0;
    if (v < 1024) return v + ' B';
    if (v < 1024 * 1024) return (v / 1024).toFixed(1) + ' KB';
    if (v < 1024 * 1024 * 1024) return (v / (1024 * 1024)).toFixed(1) + ' MB';
    return (v / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
  }

  function formatDuration(sinceMs) {
    if (!sinceMs) return '—';
    var sec = Math.max(0, Math.floor((Date.now() - sinceMs) / 1000));
    var hrs = Math.floor(sec / 3600);
    var mins = Math.floor((sec % 3600) / 60);
    var s = sec % 60;
    var pad = function (x) { return String(x).padStart(2, '0'); };
    return pad(hrs) + ':' + pad(mins) + ':' + pad(s);
  }

  function countryNameFromCode(code) {
    if (!code) return '';
    try {
      if (typeof Intl !== 'undefined' && typeof Intl.DisplayNames === 'function') {
        var dn = new Intl.DisplayNames(['en'], { type: 'region' });
        return dn.of(String(code).toUpperCase()) || String(code).toUpperCase();
      }
    } catch (e) {}
    return String(code).toUpperCase();
  }

  function formatExitLocation(info) {
    if (!info) return '';
    var country = info.country || countryNameFromCode(info.countryCode);
    var code = info.countryCode ? ' (' + info.countryCode + ')' : '';
    var parts = [];
    if (info.city) parts.push(info.city);
    if (country) {
      if (info.countryCode && country.toUpperCase() === info.countryCode.toUpperCase()) {
        parts.push(countryNameFromCode(info.countryCode) + code);
      } else {
        parts.push(country + code);
      }
    }
    return parts.join(', ');
  }

  function buildHeaders(extra) {
    var base = Object.assign({ 'Content-Type': 'application/json' }, extra || {});
    if (typeof window.authHeaders === 'function') {
      return window.authHeaders(base);
    }
    return base;
  }

  async function apiFetch(path, opts) {
    if (window.GATEWAY_DOWN) throw new Error('Gateway is stopped');
    opts = opts || {};
    var method = opts.method || 'GET';
    var headers = buildHeaders(opts.headers);
    var fetchOpts = {
      method: method,
      credentials: 'same-origin',
      headers: headers,
      cache: 'no-store',
    };
    if (opts.body !== undefined) {
      fetchOpts.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
    }
    var res = await fetch(API_BASE + path, fetchOpts);
    var text = await res.text();
    var data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (e) { data = {}; }
    var panelErr = data && data.error && typeof data.error === 'object' ? data.error.message : '';
    if (res.status === 401 && panelErr === 'panel password required') {
      if (typeof window.panelSessionLost === 'function') window.panelSessionLost();
      throw new Error('Panel sign-in required');
    }
    if (!res.ok || data.ok === false) {
      var msg = (typeof data.error === 'string' && data.error)
        || panelErr
        || ('HTTP ' + res.status);
      throw new Error(msg);
    }
    return data;
  }

  function updateSidebarDots() {
    var st = state.status;
    var cls = 'urn-nav-dot';
    if (st && st.enabled) {
      cls += (st.bridge && st.bridge.available && st.bridge.hasUpstream) ? ' on-ok' : ' on-err';
    }
    var ids = ['urnSidebarDot', 'urnClassicDot', 'urnMoreDot'];
    for (var i = 0; i < ids.length; i++) {
      var el = document.getElementById(ids[i]);
      if (el) el.className = cls;
    }
  }

  function syncUptimeTick() {
    var hasSince = Boolean(state.status && state.status.bridge && state.status.bridge.stats && state.status.bridge.stats.connectedSince);
    if (hasSince && !state.tickTimer) {
      state.tickTimer = setInterval(function () {
        var el = document.getElementById('urnUptimeVal');
        var since = state.status && state.status.bridge && state.status.bridge.stats && state.status.bridge.stats.connectedSince;
        if (el && since) el.textContent = formatDuration(since);
      }, 1000);
    } else if (!hasSince && state.tickTimer) {
      clearInterval(state.tickTimer);
      state.tickTimer = null;
    }
  }

  function notifySlotsUpdated() {
    if (typeof window.loadProxySlots === 'function') {
      try { window.loadProxySlots(); } catch (e) {}
    }
  }

  async function loadStatus(refresh) {
    try {
      var s = await apiFetch('/status' + (refresh ? '?refresh=1' : ''));
      state.status = s;
      updateSidebarDots();
      syncUptimeTick();
      render();
      return s;
    } catch (err) {
      if (err && err.message !== 'Panel sign-in required') {
        state.error = err.message || String(err);
        render();
      }
      return null;
    }
  }

  async function loadLocations(refresh) {
    try {
      var data = await apiFetch('/locations' + (refresh ? '?refresh=1' : ''));
      state.locations = Array.isArray(data.locations) ? data.locations : [];
      render();
    } catch (err) {
      state.error = err.message || String(err);
      render();
    }
  }

  async function probeExitIpSilent() {
    try {
      var info = await apiFetch('/ip');
      state.exitIp = info;
      render();
      notifySlotsUpdated();
    } catch (e) {}
  }

  async function handleAuth(ev) {
    if (ev && ev.preventDefault) ev.preventDefault();
    var cred = String(state.credential || '').trim();
    if (!cred || state.busy) return;
    state.busy = 'auth';
    state.error = '';
    state.notice = '';
    render();
    try {
      var body = cred.indexOf('urn_') === 0 ? { apiKey: cred } : { authCode: cred };
      var next = await apiFetch('/auth', { method: 'POST', body: body });
      state.status = next;
      state.credential = '';
      state.notice = 'Signed in (' + (next.tokenType === 'api_key' ? 'API key' : 'session JWT') + ')';
      updateSidebarDots();
      syncUptimeTick();
      notifySlotsUpdated();
      await loadLocations(false);
    } catch (err) {
      state.error = err.message || String(err);
    } finally {
      state.busy = '';
      render();
    }
  }

  async function handleConnect(location, forceNew) {
    if (state.busy) return;
    state.busy = forceNew ? 'rotate' : 'connect';
    state.error = '';
    state.notice = '';
    render();
    try {
      var next = await apiFetch('/connect', {
        method: 'POST',
        body: { location: location || BEST_AVAILABLE, forceNew: Boolean(forceNew) },
      });
      state.status = next;
      state.exitIp = null;
      var locName = (next.location && next.location.name) || 'Best Available';
      state.notice = forceNew ? ('Rotated IP: ' + locName) : ('Connected: ' + locName);
      updateSidebarDots();
      syncUptimeTick();
      notifySlotsUpdated();
      probeExitIpSilent();
    } catch (err) {
      state.error = err.message || String(err);
      loadStatus(false);
    } finally {
      state.busy = '';
      render();
    }
  }

  async function handleDisconnect() {
    if (state.busy) return;
    state.busy = 'disconnect';
    state.error = '';
    state.notice = '';
    render();
    try {
      var next = await apiFetch('/disconnect', { method: 'POST', body: {} });
      state.status = next;
      state.exitIp = null;
      state.notice = 'Proxy disabled (Direct mode — bound accounts fall back to Direct)';
      updateSidebarDots();
      syncUptimeTick();
      notifySlotsUpdated();
    } catch (err) {
      state.error = err.message || String(err);
    } finally {
      state.busy = '';
      render();
    }
  }

  async function handleToggleFavorite(loc) {
    if (state.busy || !loc) return;
    try {
      var next = await apiFetch('/favorites', { method: 'POST', body: { location: loc } });
      state.status = next;
      render();
    } catch (err) {
      state.error = err.message || String(err);
      render();
    }
  }

  async function handleResetStats() {
    if (state.busy) return;
    try {
      var next = await apiFetch('/stats/reset', { method: 'POST', body: {} });
      state.status = next;
      render();
    } catch (err) {
      state.error = err.message || String(err);
      render();
    }
  }

  async function handleLogout() {
    if (state.busy) return;
    state.busy = 'logout';
    state.error = '';
    state.notice = '';
    render();
    try {
      var next = await apiFetch('/logout', { method: 'POST', body: {} });
      state.status = next;
      state.locations = [];
      state.exitIp = null;
      state.cleanLog = null;
      state.notice = 'Signed out and released proxy client';
      updateSidebarDots();
      syncUptimeTick();
      notifySlotsUpdated();
    } catch (err) {
      state.error = err.message || String(err);
    } finally {
      state.busy = '';
      render();
    }
  }

  async function handleCheckIp() {
    if (state.busy) return;
    state.busy = 'ip';
    state.error = '';
    render();
    try {
      var info = await apiFetch('/ip');
      state.exitIp = info;
      notifySlotsUpdated();
    } catch (err) {
      state.error = err.message || String(err);
      loadStatus(false);
    } finally {
      state.busy = '';
      render();
    }
  }

  async function handleCleanRotate() {
    if (state.busy) return;
    state.busy = 'clean';
    state.error = '';
    state.notice = '';
    render();
    try {
      var isPro = Boolean(state.status && state.status.balance && state.status.balance.pro);
      var res = await apiFetch('/clean-rotate', {
        method: 'POST',
        body: {
          location: (state.status && state.status.location) || BEST_AVAILABLE,
          maxScore: (state.status && state.status.autoHealMaxScore) || 20,
          maxAttempts: isPro ? 6 : 3,
          requireResidential: true,
        },
      });
      if (res && res.status) state.status = res.status;
      if (res && res.exitIp) state.exitIp = res.exitIp;
      if (res && Array.isArray(res.attempts)) {
        state.cleanLog = {
          at: new Date().toISOString(),
          maxScore: res.maxScore != null ? res.maxScore : 20,
          passed: Boolean(res.passed),
          attempts: res.attempts,
        };
        state.showCleanLog = true;
      }
      var tried = (res && Array.isArray(res.attempts)) ? res.attempts.length : 1;
      var provUsed = (res && typeof res.provisionsUsed === 'number') ? res.provisionsUsed : tried;
      var provTxt = provUsed === 0 ? '0 proxy rotations' : (provUsed + ' new ' + (provUsed === 1 ? 'proxy' : 'proxies'));
      var p = res && res.exitIp && res.exitIp.purity;
      var scoreTxt = (p && p.score !== null && p.score !== undefined) ? ('Risk ' + p.score + '/100') : 'Risk N/A';
      var labelTxt = (p && p.label) || 'Unknown';
      if (res && res.passed && provUsed === 0) {
        state.notice = tried === 1
          ? ('Current exit is already clean residential (' + scoreTxt + ' · ' + labelTxt + ' · 0 quota used)')
          : ('Clean residential IP found on existing proxy after ' + tried + ' checks (' + scoreTxt + ' · ' + labelTxt + ' · 0 quota used)');
      } else if (res && res.passed) {
        state.notice = 'Clean residential IP found on check ' + tried + ' (' + provTxt + ' · ' + scoreTxt + ' · ' + labelTxt + ')';
      } else if (res && res.measurementDown) {
        state.error = res.measurementError || ('Measurement service unavailable (' + provTxt + '); stopped rotating to preserve active proxy & quota.');
      } else if (res && res.rateLimited) {
        state.notice = 'Checked ' + tried + ' exit(s) (' + provTxt + ') before hitting URnetwork create rate limit (Free: 5/min — wait ~60s); kept active exit: ' + scoreTxt + ' · ' + labelTxt;
      } else {
        state.notice = 'Checked ' + tried + ' exit(s) (' + provTxt + ') without hitting Risk <=' + ((res && res.maxScore) || 20) + '/100; active exit: ' + scoreTxt + ' · ' + labelTxt;
      }
      updateSidebarDots();
      syncUptimeTick();
      notifySlotsUpdated();
    } catch (err) {
      state.error = err.message || String(err);
      loadStatus(false);
    } finally {
      state.busy = '';
      render();
    }
  }

  async function handleToggleAutoHeal() {
    if (state.busy) return;
    state.busy = 'heal';
    state.error = '';
    render();
    try {
      var nextEnabled = !(state.status && state.status.autoHeal);
      var next = await apiFetch('/auto-heal', {
        method: 'POST',
        body: {
          enabled: nextEnabled,
          maxScore: (state.status && state.status.autoHealMaxScore) || 20,
        },
      });
      state.status = next;
      state.notice = nextEnabled
        ? 'Auto-Heal enabled (checks every 5m, rotates after 2 failed probes)'
        : 'Auto-Heal disabled';
    } catch (err) {
      state.error = err.message || String(err);
    } finally {
      state.busy = '';
      render();
    }
  }

  function renderPurityBadgeHtml(info) {
    var purity = info && info.purity;
    if (!purity) return '';
    var tier = purity.tier || 'unknown';
    var icons = { pristine: '✓', clean: '✓', usable: '~', risky: '⚠', unknown: '?' };
    var icon = icons[tier] || '?';
    var typeText = purity.datacenter ? 'Datacenter' : (purity.residential === true ? 'Residential' : 'IP');
    var scoreText = (purity.score !== null && purity.score !== undefined) ? ('Risk ' + purity.score + '/100') : 'Unscored';
    return '<span class="urn-purity-badge tier-' + esc(tier) + '" title="IPPure Fraud Risk (lower is cleaner): 0–10 Pristine · 11–20 Clean · 21–35 Usable · >35 or Datacenter Risky">'
      + esc(icon + ' ' + typeText + ' · ' + scoreText + ' · ' + (purity.label || 'Unknown'))
      + '</span>';
  }

  function findLocationByKey(key) {
    if (!key || key === 'best_available') return BEST_AVAILABLE;
    var i;
    for (i = 0; i < state.locations.length; i++) {
      if (state.locations[i].key === key) return state.locations[i];
    }
    var favs = (state.status && state.status.favorites) || [];
    for (i = 0; i < favs.length; i++) {
      if (favs[i].key === key) return favs[i];
    }
    var recents = (state.status && state.status.recentLocations) || [];
    for (i = 0; i < recents.length; i++) {
      if (recents[i].key === key) return recents[i];
    }
    return BEST_AVAILABLE;
  }

  function ensureWorkbench() {
    if (workbenchEl) return workbenchEl;
    workbenchEl = document.createElement('div');
    workbenchEl.id = 'urnWorkbench';
    workbenchEl.className = 'urn-panel';
    workbenchEl.setAttribute('data-no-i18n', '1');
    workbenchEl.addEventListener('click', function (ev) {
      var target = ev.target && ev.target.closest ? ev.target.closest('[data-urn-act]') : null;
      if (!target) return;
      var act = target.getAttribute('data-urn-act');
      if (act === 'fav') {
        ev.stopPropagation();
        var fkey = target.getAttribute('data-loc-key');
        handleToggleFavorite(findLocationByKey(fkey));
        return;
      }
      if (act === 'clean') return handleCleanRotate();
      if (act === 'rotate') return handleConnect((state.status && state.status.location) || BEST_AVAILABLE, true);
      if (act === 'heal') return handleToggleAutoHeal();
      if (act === 'off') return handleDisconnect();
      if (act === 'on') return handleConnect((state.status && state.status.location) || BEST_AVAILABLE, false);
      if (act === 'ip') return handleCheckIp();
      if (act === 'reset-stats') return handleResetStats();
      if (act === 'toggle-clean-log') {
        state.showCleanLog = !state.showCleanLog;
        render();
        return;
      }
      if (act === 'refresh-loc') {
        loadLocations(true);
        loadStatus(true);
        return;
      }
      if (act === 'logout') return handleLogout();
      if (act === 'select-loc') {
        if (state.busy) return;
        var key = target.getAttribute('data-loc-key');
        var loc = findLocationByKey(key);
        var isEnabled = Boolean(state.status && state.status.enabled);
        var activeKey = (state.status && state.status.location && state.status.location.key) || 'best_available';
        handleConnect(loc, isEnabled && activeKey === loc.key);
        return;
      }
      if (act === 'goto-slots') {
        if (typeof window.nextOpenSettingsGroup === 'function') {
          window.nextOpenSettingsGroup('network');
        } else if (typeof window.switchMainTab === 'function') {
          window.switchMainTab('settings');
        }
        setTimeout(function () {
          var el = document.getElementById('slotList');
          if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }, 80);
        return;
      }
      if (act === 'goto-accounts') {
        if (typeof window.nextGo === 'function') {
          window.nextGo('accounts');
        } else if (typeof window.switchMainTab === 'function') {
          window.switchMainTab('accounts');
        }
      }
    });
    workbenchEl.addEventListener('submit', function (ev) {
      if (ev.target && ev.target.id === 'urnAuthForm') {
        handleAuth(ev);
      }
    });
    workbenchEl.addEventListener('input', function (ev) {
      var t = ev.target;
      if (!t) return;
      if (t.id === 'urnCredInput') {
        state.credential = t.value;
        var btn = document.getElementById('urnSignInBtn');
        if (btn) btn.disabled = Boolean(state.busy) || !state.credential.trim();
      } else if (t.id === 'urnSearchInput') {
        state.search = t.value;
        renderLocationsGridOnly();
      }
    });
    return workbenchEl;
  }

  function renderLocationsGridHtml() {
    var st = state.status;
    var isEnabled = Boolean(st && st.enabled);
    var activeKey = (st && st.location && st.location.key) || 'best_available';
    var favKeys = {};
    var favs = (st && st.favorites) || [];
    for (var f = 0; f < favs.length; f++) favKeys[favs[f].key] = true;

    var q = String(state.search || '').trim().toLowerCase();
    var filtered = [];
    for (var i = 0; i < state.locations.length; i++) {
      var item = state.locations[i];
      if (!q || (item.name && item.name.toLowerCase().indexOf(q) !== -1)
          || (item.countryCode && item.countryCode.toLowerCase().indexOf(q) !== -1)) {
        filtered.push(item);
        if (filtered.length >= 80) break;
      }
    }

    var busyCls = state.busy ? ' disabled' : '';
    var parts = [];
    var bestSel = activeKey === 'best_available' ? ' selected' : '';
    parts.push(
      '<button type="button" class="urn-loc-tile' + bestSel + busyCls + '" data-urn-act="select-loc" data-loc-key="best_available"' + (state.busy ? ' disabled' : '') + '>'
      + '<span class="urn-loc-name">Best Available (Auto)</span>'
      + '<span class="urn-loc-count">' + (activeKey === 'best_available' && isEnabled ? 'Active' : 'Auto') + '</span>'
      + '</button>'
    );

    for (var j = 0; j < filtered.length; j++) {
      var loc = filtered[j];
      var selected = activeKey === loc.key;
      var isFav = Boolean(favKeys[loc.key]);
      parts.push(
        '<div role="button" tabindex="0" class="urn-loc-tile' + (selected ? ' selected' : '') + busyCls + '" data-urn-act="select-loc" data-loc-key="' + esc(loc.key) + '">'
        + '<span class="urn-loc-left">'
        + '<button type="button" class="urn-fav-btn' + (isFav ? ' is-fav' : '') + '" data-urn-act="fav" data-loc-key="' + esc(loc.key) + '" title="' + (isFav ? 'Remove from favorites' : 'Add to favorites') + '">' + (isFav ? '★' : '☆') + '</button>'
        + '<span class="urn-loc-name" title="' + esc(loc.name) + '">' + esc(loc.name) + '</span>'
        + (loc.countryCode ? '<span class="urn-loc-cc">' + esc(loc.countryCode) + '</span>' : '')
        + '</span>'
        + '<span class="urn-loc-count">' + (loc.providerCount ? esc(loc.providerCount) : (selected && isEnabled ? 'Active' : '')) + '</span>'
        + '</div>'
      );
    }
    return parts.join('');
  }

  function renderLocationsGridOnly() {
    var grid = document.getElementById('urnLocGrid');
    if (grid) grid.innerHTML = renderLocationsGridHtml();
  }

  function render() {
    var root = workbenchEl;
    if (!root || !root.parentNode) return;

    var activeEl = document.activeElement;
    var activeId = activeEl && root.contains(activeEl) ? activeEl.id : '';
    var selStart = (activeEl && typeof activeEl.selectionStart === 'number') ? activeEl.selectionStart : null;
    var selEnd = (activeEl && typeof activeEl.selectionEnd === 'number') ? activeEl.selectionEnd : null;

    var st = state.status;
    var isEnabled = Boolean(st && st.enabled);
    var bridgeOk = Boolean(st && st.bridge && st.bridge.available);
    var hasUp = Boolean(st && st.bridge && st.bridge.hasUpstream);
    var stats = (st && st.bridge && st.bridge.stats) || null;
    var balance = (st && st.balance) || null;
    var effectiveExitIp = state.exitIp || (isEnabled && st ? st.lastReputation : null) || null;
    var exitLocationLabel = formatExitLocation(effectiveExitIp);
    var activeKey = (st && st.location && st.location.key) || 'best_available';
    var busy = state.busy;
    var dis = busy ? ' disabled' : '';

    var badgeCls = 'urn-badge';
    var badgeLabel = 'Direct (Off)';
    if (isEnabled) {
      if (bridgeOk && hasUp) {
        badgeCls += ' is-active';
        badgeLabel = 'Active · ' + ((st.location && st.location.name) || 'Best Available');
      } else {
        badgeCls += ' is-error';
        badgeLabel = 'Fail-Closed (Error)';
      }
    }

    var subParts = [];
    if (st && st.bridge && st.bridge.url) {
      subParts.push('Bridge ' + st.bridge.url + ' (fail-closed)');
    } else {
      subParts.push('Embedded bridge initializing');
    }
    if (st && st.authenticated) {
      subParts.push('Signed in' + (st.networkName ? (' · ' + st.networkName) : '') + ' (' + (st.tokenType === 'api_key' ? 'API key' : 'JWT') + ')');
    } else {
      subParts.push('Not signed in');
    }

    var actionBtns = [];
    if (st && st.authenticated) {
      if (isEnabled) {
        actionBtns.push('<button type="button" class="urn-btn primary" data-urn-act="clean"' + dis + ' title="Checks current exit first, re-probes existing proxy, then rotates only if needed (IPPure score <= ' + esc((st.autoHealMaxScore || 20)) + ')">' + (busy === 'clean' ? 'Screening…' : 'Clean IP') + '</button>');
        actionBtns.push('<button type="button" class="urn-btn" data-urn-act="rotate"' + dis + ' title="Get a new exit IP in the current location">' + (busy === 'rotate' ? 'Rotating…' : 'Rotate IP') + '</button>');
        var healTitle = (st.lastHeal && st.lastHeal.at)
          ? ('Auto-Heal: ' + (st.autoHeal ? 'ON' : 'OFF') + ' · Last heal: ' + st.lastHeal.at)
          : 'Automatically detect dead exits (2 failed probes) and rotate to a clean residential IP';
        actionBtns.push('<button type="button" class="urn-btn' + (st.autoHeal ? ' heal-on' : '') + '" data-urn-act="heal"' + dis + ' title="' + esc(healTitle) + '">Auto-Heal: ' + (st.autoHeal ? 'ON' : 'OFF') + '</button>');
        actionBtns.push('<button type="button" class="urn-btn danger" data-urn-act="off"' + dis + '>' + (busy === 'disconnect' ? 'Stopping…' : 'Turn Off') + '</button>');
      } else {
        actionBtns.push('<button type="button" class="urn-btn primary" data-urn-act="on"' + dis + '>' + (busy === 'connect' ? 'Connecting…' : 'Turn On') + '</button>');
      }
    }
    actionBtns.push('<button type="button" class="urn-btn" data-urn-act="ip"' + dis + '>' + (busy === 'ip' ? 'Checking…' : 'Check Exit IP') + '</button>');

    var html = [];
    // Header
    html.push(
      '<div class="urn-header">'
      + '<div class="urn-title-wrap">'
      + '<span class="urn-globe-wrap"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8M3.6 15h16.8"/><path d="M12 3a13.5 13.5 0 0 1 0 18M12 3a13.5 13.5 0 0 0 0 18"/></svg></span>'
      + '<div>'
      + '<div class="urn-title-row"><h2 class="urn-title">URnetwork Proxy</h2><span class="' + badgeCls + '">' + esc(badgeLabel) + '</span></div>'
      + '<div class="urn-subtitle">' + esc(subParts.join(' · ')) + '</div>'
      + '</div></div>'
      + '<div class="urn-actions">' + actionBtns.join('') + '</div>'
      + '</div>'
    );

    // Managed slot scope banner
    var boundCount = (st && typeof st.slotBound === 'number') ? st.slotBound : 0;
    var slotId = (st && st.slotId) || 'slot-urnetwork';
    html.push(
      '<div class="urn-slot-note">'
      + '<span>Managed Slot: <strong>' + esc(slotId) + '</strong> (' + esc(boundCount) + ' enabled account' + (boundCount === 1 ? '' : 's') + ' bound) · Only accounts bound to this slot route through URnetwork (Free plan: 1 active exit).</span>'
      + '<span style="display:inline-flex;gap:6px">'
      + '<button type="button" class="urn-btn" data-urn-act="goto-accounts">Bind Accounts</button>'
      + '<button type="button" class="urn-btn" data-urn-act="goto-slots">Proxy Slots</button>'
      + '</span></div>'
    );

    if (state.error) {
      html.push('<div class="urn-banner error">' + esc(state.error) + '</div>');
    }
    if (state.notice) {
      html.push('<div class="urn-banner notice">' + esc(state.notice) + '</div>');
    }

    // Telemetry & Exit IP Card
    if (stats || effectiveExitIp) {
      html.push('<div class="urn-card">');
      if (stats) {
        var gridCls = balance ? 'urn-stats-grid' : 'urn-stats-grid cols-3';
        var connMain = isEnabled
          ? ((stats.activeProxied != null ? stats.activeProxied : stats.activeConnections) + ' active · ' + stats.requestsProxied + ' req')
          : ((stats.activeProxied || 0) + ' proxied · ' + (stats.activeDirect != null ? stats.activeDirect : stats.activeConnections) + ' direct');
        var connSub = stats.errors502 > 0
          ? ('502 errors: ' + stats.errors502)
          : ('Proxied: ' + stats.requestsProxied + ' · Direct: ' + stats.requestsDirect);
        html.push(
          '<div class="' + gridCls + '">'
          + '<div class="urn-stat-tile"><div class="urn-stat-label">Traffic (Proxied)</div><div class="urn-stat-val">↓ ' + esc(formatBytes(stats.bytesDown)) + ' · ↑ ' + esc(formatBytes(stats.bytesUp)) + '</div><div class="urn-stat-sub">Today: ' + esc(formatBytes((stats.todayBytesDown || 0) + (stats.todayBytesUp || 0))) + '</div></div>'
          + '<div class="urn-stat-tile"><div class="urn-stat-label">Connections</div><div class="urn-stat-val' + (stats.errors502 > 0 ? ' is-err' : '') + '">' + esc(connMain) + '</div><div class="urn-stat-sub">' + esc(connSub) + '</div></div>'
          + '<div class="urn-stat-tile"><div class="urn-stat-label">Uptime</div><div class="urn-stat-val" id="urnUptimeVal">' + esc(formatDuration(stats.connectedSince)) + '</div><div class="urn-stat-sub">' + (isEnabled ? 'Fail-closed' : 'Idle') + '</div></div>'
          + (balance ? ('<div class="urn-stat-tile"><div class="urn-stat-label">Quota (' + (balance.pro ? 'Pro' : 'Free') + ')</div><div class="urn-stat-val">' + esc(formatBytes(balance.balanceBytes)) + '</div><div class="urn-stat-sub">Remaining</div></div>') : '')
          + '</div>'
        );
      }

      html.push('<div class="urn-exit-row' + (stats ? '' : ' no-top') + '">');
      if (effectiveExitIp) {
        html.push(
          '<div class="urn-exit-info">'
          + '<span><strong>IP: </strong><span class="mono">' + esc(effectiveExitIp.ip || 'unknown') + '</span></span>'
          + renderPurityBadgeHtml(effectiveExitIp)
          + (exitLocationLabel ? ('<span><strong>Location: </strong>' + esc(exitLocationLabel) + '</span>') : '')
          + (effectiveExitIp.org ? ('<span style="color:var(--dim)">' + esc(effectiveExitIp.org) + '</span>') : '')
          + (effectiveExitIp.latencyMs !== undefined && effectiveExitIp.latencyMs !== null ? ('<span><strong>Latency: </strong>' + esc(effectiveExitIp.latencyMs) + ' ms</span>') : '')
          + '</div>'
        );
      } else {
        html.push('<span style="color:var(--dim)">Click "Check Exit IP" to verify live IP, purity score &amp; country.</span>');
      }
      if (stats) {
        html.push('<button type="button" class="urn-btn link-btn" data-urn-act="reset-stats"' + dis + '>Reset counters</button>');
      }
      html.push('</div>');

      var activeCleanLog = state.cleanLog || (st && st.lastCleanRun) || null;
      var attempts = (activeCleanLog && Array.isArray(activeCleanLog.attempts)) ? activeCleanLog.attempts : [];
      html.push(
        '<div class="urn-legend-row">'
        + '<span>IPPure Fraud Risk (lower = cleaner): '
        + '<span class="urn-legend-pill" style="color:#15803d;background:rgba(134,239,172,0.28)">✓ 0–10 Pristine</span> · '
        + '<span class="urn-legend-pill" style="color:#15803d;background:rgba(187,247,208,0.32)">✓ 11–20 Clean</span> · '
        + '<span class="urn-legend-pill" style="color:#a16207;background:rgba(254,240,138,0.32)">~ 21–35 Usable</span> · '
        + '<span class="urn-legend-pill" style="color:#c2410c;background:rgba(254,215,170,0.35)">⚠ 36+ / Datacenter Risky</span></span>'
        + (attempts.length ? ('<button type="button" class="urn-clean-log-toggle" data-urn-act="toggle-clean-log">' + (state.showCleanLog ? '▾' : '▸') + ' Screening log (' + attempts.length + ')</button>') : '')
        + '</div>'
      );

      if (state.showCleanLog && attempts.length) {
        html.push('<div class="urn-clean-log">');
        for (var k = 0; k < attempts.length; k++) {
          var a = attempts[k];
          var scoreStr = (a.score !== null && a.score !== undefined) ? ('Risk ' + a.score + '/100') : (a.error ? 'Error' : 'Unscored');
          var scoreColor = a.passed ? '#16a34a' : (a.tier === 'usable' ? '#ca8a04' : '#ea580c');
          var resStr = a.residential === true ? 'Residential' : (a.residential === false ? 'Datacenter' : 'Unknown');
          var actTag = a.action === 'check_current'
            ? 'Current'
            : (a.action === 'reprobe_existing' ? 'Re-probe' : (a.action === 'new_proxy' ? 'New proxy' : ''));
          html.push(
            '<div class="urn-clean-row' + (a.passed ? ' passed' : '') + '">'
            + '<span style="font-weight:600;min-width:24px;color:var(--dim)">#' + esc(a.attempt) + '</span>'
            + (actTag ? ('<span class="urn-legend-pill" style="background:rgba(128,128,128,0.14);color:var(--dim)">' + esc(actTag) + '</span>') : '')
            + '<span class="mono" style="min-width:112px">' + esc(a.ip || 'probe failed') + '</span>'
            + '<span style="font-weight:600;min-width:92px;color:' + scoreColor + '">' + esc(scoreStr) + '</span>'
            + '<span style="color:var(--dim)">' + esc(resStr) + '</span>'
            + (a.org ? ('<span style="color:var(--dim);flex:1 1 120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="' + esc(a.org) + '">' + esc(a.org) + '</span>') : '')
            + (a.latencyMs !== null && a.latencyMs !== undefined ? ('<span style="color:var(--dim)">' + esc(a.latencyMs) + ' ms</span>') : '')
            + '<span style="margin-left:auto;font-weight:600;color:' + (a.passed ? '#16a34a' : '#ea580c') + '">' + (a.passed ? '✓ Selected' : '⚠ Skipped') + '</span>'
            + '</div>'
          );
        }
        html.push('</div>');
      }
      html.push('</div>');
    }

    // Auth Card (when signed out)
    if (!st || !st.authenticated) {
      html.push(
        '<div class="urn-card">'
        + '<div class="urn-loc-title" style="margin-bottom:8px">Connect URnetwork Account</div>'
        + '<form id="urnAuthForm" class="urn-auth-form">'
        + '<input id="urnCredInput" class="urn-input" type="password" autocomplete="off" placeholder="Paste Auth Code or API Key (urn_...) from ur.io" value="' + esc(state.credential) + '">'
        + '<button id="urnSignInBtn" type="submit" class="urn-btn primary"' + (busy || !state.credential.trim() ? ' disabled' : '') + '>' + (busy === 'auth' ? 'Signing in…' : 'Sign In') + '</button>'
        + '</form>'
        + '<div class="urn-subtitle" style="margin-top:6px">Auth Code automatically upgrades to a persistent API key (stored 0600 under accounts/urnetwork/).</div>'
        + '</div>'
      );
    }

    // Location Picker Card (when signed in)
    if (st && st.authenticated) {
      var favs = st.favorites || [];
      var recents = st.recentLocations || [];
      var favKeySet = {};
      for (var fi = 0; fi < favs.length; fi++) favKeySet[favs[fi].key] = true;
      var quickChips = [];
      for (var qf = 0; qf < favs.length; qf++) quickChips.push({ loc: favs[qf], kind: 'favorite' });
      for (var qr = 0; qr < recents.length; qr++) {
        if (!favKeySet[recents[qr].key]) quickChips.push({ loc: recents[qr], kind: 'recent' });
      }

      html.push('<div class="urn-card">');
      html.push(
        '<div class="urn-loc-head">'
        + '<div class="urn-loc-title">Exit Location</div>'
        + '<div class="urn-loc-search"><input id="urnSearchInput" class="urn-input" type="search" placeholder="Search country or city…" value="' + esc(state.search) + '" style="width:100%"></div>'
        + '<div class="urn-actions">'
        + '<button type="button" class="urn-btn" data-urn-act="refresh-loc"' + dis + '>Refresh</button>'
        + '<button type="button" class="urn-btn danger" data-urn-act="logout"' + dis + '>' + (busy === 'logout' ? 'Signing out…' : 'Sign Out') + '</button>'
        + '</div></div>'
      );

      if (quickChips.length) {
        html.push('<div class="urn-chips">');
        for (var ci = 0; ci < quickChips.length; ci++) {
          var chip = quickChips[ci];
          var cActive = isEnabled && activeKey === chip.loc.key;
          html.push(
            '<button type="button" class="urn-chip' + (cActive ? ' active' : '') + '" data-urn-act="select-loc" data-loc-key="' + esc(chip.loc.key) + '"' + dis + '>'
            + '<span class="' + (chip.kind === 'favorite' ? 'urn-chip-star' : '') + '">' + (chip.kind === 'favorite' ? '★' : '↺') + '</span>'
            + '<span>' + esc(chip.loc.name) + '</span>'
            + '</button>'
          );
        }
        html.push('</div>');
      }

      html.push('<div id="urnLocGrid" class="urn-loc-grid">' + renderLocationsGridHtml() + '</div>');
      html.push('</div>');
    }

    root.innerHTML = html.join('');

    if (activeId) {
      var restored = document.getElementById(activeId);
      if (restored && typeof restored.focus === 'function') {
        restored.focus();
        if (selStart !== null && typeof restored.setSelectionRange === 'function') {
          try { restored.setSelectionRange(selStart, selEnd); } catch (e) {}
        }
      }
    }
  }

  function startPolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(function () {
      var pageOn = Boolean(document.getElementById('pageUrnetwork') && document.getElementById('pageUrnetwork').classList.contains('active'));
      var sec = document.getElementById('secSettingsUrnetwork');
      var setOn = Boolean(document.getElementById('pageSettings') && document.getElementById('pageSettings').classList.contains('active') && sec && !sec.hidden);
      if ((pageOn || setOn) && !state.busy && !window.GATEWAY_DOWN) {
        loadStatus(false);
      }
    }, 5000);
  }

  function mountUrnetwork(where) {
    var targetId = where === 'settings' ? 'urnSettingsRoot' : 'urnPageRoot';
    var host = document.getElementById(targetId);
    if (!host) return;
    var wb = ensureWorkbench();
    if (wb.parentNode !== host) {
      host.innerHTML = '';
      host.appendChild(wb);
    }
    state.activeMount = where;
    render();
    startPolling();
    loadStatus(false).then(function (s) {
      if (s && s.authenticated && !state.locations.length) {
        loadLocations(false);
      }
    });
  }

  function refreshUrnetworkBadge() {
    if (window.GATEWAY_DOWN) return;
    apiFetch('/status').then(function (s) {
      state.status = s;
      updateSidebarDots();
    }).catch(function () {});
  }

  window.mountUrnetwork = mountUrnetwork;
  window.refreshUrnetworkBadge = refreshUrnetworkBadge;
  window.URNETWORK_UI = {
    mount: mountUrnetwork,
    loadStatus: loadStatus,
    loadLocations: loadLocations,
    refreshBadge: refreshUrnetworkBadge,
    getState: function () { return state; },
  };
})();

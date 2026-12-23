# WorkBuddy2API-Hub — Multi-Exit Local API Gateway

[简体中文](README.md) | **English**

> [!IMPORTANT]
> **Project Note**: This repository is the official continuation actively developed and maintained by the original author of `ardeyouxipianyi/workbuddy2api-hub`.
>
> **Official Telegram Group**: [https://t.me/wb2apihub](https://t.me/wb2apihub)
>
> **Sponsorship**: Sponsorships to support ongoing development are warmly welcome — contact [ardeyouxipianyi@gmail.com](mailto:ardeyouxipianyi@gmail.com) or reach out via the official Telegram group [https://t.me/wb2apihub](https://t.me/wb2apihub).
>
> **Credential Security**: This gateway runs locally and only reads credentials you import from your local account directory (`data/accounts/` in source checkouts or `accounts/` in portable/Docker packages). It contains no third-party upload or hidden collection logic. If your instance was ever exposed to the public internet, shut down public access immediately and revoke all OAuth/device authorizations upstream.

> [!WARNING]
> **Risk Notice**: Since 2026-10-23, upstream has significantly tightened detection and blocking of unofficial clients. This project is strictly for protocol research and personal use. Prefer the official client, do not use your primary account, and do not share or resell access; all rate-limit or ban risks rest with the user.

<p align="center">
  <a href="https://github.com/niyouqianma/workbuddy2api-hub/releases"><img src="https://img.shields.io/badge/Release-v2.8.5-2496ED?style=flat-square" alt="Version 2.8.5"></a>
  <img src="https://img.shields.io/badge/Python-3.9+-blue.svg?style=flat-square" alt="Python">
  <img src="https://img.shields.io/badge/API-OpenAI_Compatible-412991?style=flat-square" alt="OpenAI API">
  <img src="https://img.shields.io/badge/Dual_Engine-Python_&_Go-0DBD8B?style=flat-square" alt="Dual Engine">
  <img src="https://img.shields.io/badge/License-MIT-green.svg?style=flat-square" alt="License">
</p>

## Partners

<a href="https://www.ipwo.net/?ref=githubworkbuddy2apihub"><img width="5120" height="601" alt="IPWO Residential Proxies" src="https://github.com/user-attachments/assets/e74e1c0a-d60f-46df-ae2f-84cbfb796db2" /></a>

IPWO dynamic residential proxies with free trial; static residential proxies starting at ¥9.9/month per IP, covering clean proxy resources across 195+ regions.
Supports HTTP(S) and SOCKS5 protocols, country & city-level targeting, and flexible session settings for AI API gateways, multi-account management, and cross-region network access. Promo code: `0204`

Sign up: https://www.ipwo.net/?ref=githubworkbuddy2apihub

---

<a href="https://proxylane.dev/go/wb2api-gh"><img width="2560" height="320" alt="ProxyLane Proxies" src="https://github.com/niyouqianma/workbuddy2api-hub/releases/download/v2.8.0/proxylane_workbuddy2api_2560x320.png" /></a>

ProxyLane: native static ISP and residential proxies, HTTP and SOCKS5, one fixed IP per account proxy slot. 98.7% of residential IPs rated low risk by Scamalytics. Code `WB2API30` gives 30% off your first purchase on static ISP, residential and mobile proxies.

Sign up: https://proxylane.dev/go/wb2api-gh

## Key Features

- **4 Native Exits & Multi-Protocol API**: Unifies WorkBuddy (International & China), Huawei Cloud CodeArts, and SenseTime Raccoon behind standard OpenAI Chat / Responses (plus optional Anthropic Messages) endpoints for Codex, Claude Code, NextChat, and more.
- **Ready-to-Run & Multi-Platform**: Supports Windows portable builds, one-line Docker / NAS (Synology / fnOS / UGREEN) installs, and source runs, with switchable Python and Go engines built in.
- **Multi-Account Pool & Egress Isolation**: Browser OAuth import, per-account HTTP/SOCKS5 proxy slots, device fingerprint isolation, quota rotation, and automatic failover.
- **Automated Perks & Check-ins**: Built-in CN growth tasks and campaigns, Intl daily check-in, and CodeArts auto check-in; tasks requiring real human action are reminded rather than faked.
- **Web Dashboard & Key Guardrails**: Live request/usage analytics, scoped API keys (exit/model/account allowlists), and quota/concurrency limits.
- **One-Click Workspace Launch**: On Windows, `start-workbuddy-all.bat` probes with `--probe-only` first and starts the gateway only when no healthy instance is listening.

> ⚡ **100% Vibe Coding**: Built by human direction and AI implementation. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) before submitting PRs.

---

## 1. Quick Start

### 1.1 Portable / Local Run (Recommended)

Download `WorkBuddy2API-windows-x64-v*.zip` (extract and run `WorkBuddy2API.exe`) or the standard package from [Releases](https://github.com/niyouqianma/workbuddy2api-hub/releases/latest):

- **Windows**: Double-click `start-wb-proxy.bat` (background + log window) or `start-wb-proxy-visible.bat` (foreground console).
- **macOS / Linux**: Run `./start-wb-proxy.sh [port]` (default `8788`, requires Python 3.9+).
- **LAN Sharing**: Run `start-wb-proxy-lan.bat` or `./start-wb-proxy-lan.sh` (auto-generates a strong API key).
- **Dashboard**: `http://127.0.0.1:8788/` (default password `admin`; change after first login) · **API Base URL**: `http://127.0.0.1:8788/v1`.

### 1.2 Docker / NAS Deployment

**One-line script**:

```bash
# Direct GitHub:
curl -fsSL https://raw.githubusercontent.com/niyouqianma/workbuddy2api-hub/main/quick-deploy.sh | bash

# China / NAS mirror:
curl -fsSL https://gh-proxy.com/https://raw.githubusercontent.com/niyouqianma/workbuddy2api-hub/main/quick-deploy.sh | sudo bash
```

> For public deployments behind Nginx / Caddy / Cloudflare Tunnel, set `WB_DEPLOY_MODE=public bash` before the script.

**Docker Compose**:

```yaml
services:
  wb-proxy:
    image: ghcr.io/niyouqianma/workbuddy2api-hub:latest
    container_name: wb-proxy
    restart: unless-stopped
    ports:
      - "8788:8788"
    environment:
      - PORT=8788
      - TZ=Asia/Shanghai
    volumes:
      - ./accounts:/app/accounts
      - ./usage:/app/usage
```

Update with `docker compose pull && docker compose up -d --force-recreate`. See **[docs/NAS-DOCKER.md](docs/NAS-DOCKER.md)** for Synology / fnOS / UGREEN NAS notes.

### 1.3 Run from Source

```bash
python -X utf8 backend/wb_proxy.py --port 8788
```

- Fresh source checkouts store data under `data/accounts/` and `data/usage/` (existing root `accounts/` and `usage/` folders are detected automatically).
- To try the Go engine from source, build the binary first (`go -C gateway build -buildvcs=false -o ../bin/wb-gateway ./cmd/wb-gateway`) and launch via `python3 -X utf8 backend/wb_upgrade.py` (or `start-go-panel.bat` on Windows).

---

## 2. Dual Engines & Rollback

Both engines are maintained in this repository and can be switched anytime in **Settings -> Gateway Engine** (sharing the same accounts, configuration, and SQLite ledger):

| Engine | Positioning | Storage & Behavior |
| --- | --- | --- |
| **Python Classic (`Stable · Recommended`)** | Default on fresh installs; best compatibility & stability | Supports JSONL & SQLite; adaptive multi-process workers and cooperative SQLite group commit |
| **Go Native (`High performance`)** | Lower memory, higher concurrency | Requires SQLite (automatic backup & verified conversion in wizard); may still have minor bugs compared to Python, switch back anytime |

### Engine Switching & Rollback (v2.6.1 / v2.4.1)

- **Option 1: Stay on current version, switch to Python (Recommended)**: Switch to Python in **Settings -> Gateway Engine** and restart when prompted (Go -> Python drains active requests cleanly while keeping the same SQLite ledger). If the panel is unreachable, set `WB_GATEWAY_ENGINE=python` and restart (or recreate the container); remove the env var later to restore UI switching.
- **Option 2: Stop & back up first, then downgrade**: Stop the gateway and back up your full data directory (or export a full ZIP under **Settings -> System & Maintenance -> Backup & Restore**), then choose the target release matching your ledger:
  - Prefer **[v2.6.1](https://github.com/niyouqianma/workbuddy2api-hub/releases/tag/v2.6.1)** (`ghcr.io/niyouqianma/workbuddy2api-hub:v2.6.1`) when keeping SQLite;
  - Use **[v2.4.1](https://github.com/niyouqianma/workbuddy2api-hub/releases/tag/v2.4.1)** (`ghcr.io/niyouqianma/workbuddy2api-hub:v2.4.1`) when restoring a legacy JSONL backup.

<details>
<summary>Show Windows / Docker rollback steps</summary>

- **Windows Portable**: Stop the gateway and back up `accounts/` and `usage/` (`data/` for bundled builds) -> extract the older release into a **new folder** (never overwrite in place) -> restore the matching backup and launch `start-wb-proxy.bat`.
- **Docker / NAS**: Back up your Compose file and mounted volumes, pin `image:` to `:v2.6.1` or `:v2.4.1`, remove Go-only flags, and point volumes at the matching backup copy (**never run `docker compose down -v`** or let older releases write directly to newer ledger formats):

```bash
docker compose pull wb-proxy
docker compose up -d --no-build wb-proxy
docker compose logs --tail=50 wb-proxy
```

</details>

---

## 3. Accounts, Clients & Main Endpoints

- **Onboarding**: Import WorkBuddy (Intl/CN), CodeArts, or Raccoon accounts via the dashboard (`+ Add Account`), bind optional HTTP/SOCKS5 proxy slots per account, and issue scoped API keys (realm, wildcard model allowlist, account allowlist, quotas).
- **Codex CLI**: Set `OPENAI_BASE_URL="http://127.0.0.1:8788/v1"` and `OPENAI_API_KEY`.
- **Claude Code**: Start gateway with `WB_ENABLE_ANTHROPIC_MESSAGES=1`, then set `ANTHROPIC_BASE_URL="http://127.0.0.1:8788"` and `ANTHROPIC_API_KEY`.
- **Claude Prefix Mapping & Reasoning Effort**: See **[docs/CLAUDE-DIRECT-AND-EFFORT.md](docs/CLAUDE-DIRECT-AND-EFFORT.md)**.

| Capability | Method | Path | Notes |
| --- | --- | --- | --- |
| Chat / Responses | `POST` | `/v1/chat/completions` · `/v1/responses` | OpenAI Chat & Codex Responses |
| Anthropic Messages | `POST` | `/v1/messages` | Experimental adapter (requires env opt-in) |
| Models & Health | `GET` | `/v1/models` · `/health` · `/health/live` | Catalog, pool readiness, lightweight liveness |
| Media & Audio | `POST`/`GET` | `/v1/images/*` · `/v1/videos/*` · `/v1/audio/*` | Image/watermark, async video, TTS/ASR |
| Embeddings / MCP | `POST` | `/v1/embeddings` · `/mcp` | `bge-m3` embeddings & MCP 2025-06-18 |
| External OAuth | `POST`/`GET` | `/v1/accounts/authorize` · `/v1/accounts` | Programmatic OAuth links (`realm=cn\|intl`) |

---

## 4. Common Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `PORT` | `8788` | Gateway listening port |
| `API_KEY` | Auto | Initial key (superseded once dashboard keys exist) |
| `WB_GATEWAY_ENGINE` | Unset | `python` or `go` (locks panel switching when set) |
| `WB_DEPLOY_MODE` | `lan` | `quick-deploy.sh` mode: `lan`, `local`, or `public` |
| `WB_TLS_FINGERPRINT` | `auto` | `auto` (Go/uTLS bridge with Python fallback), `python`, or `node` |
| `WB_CREDIT_AUTO_SYNC` | `0` | Set `1` to debounced-refresh active account balances (`≈` estimates) |
| `WB_ENABLE_ANTHROPIC_MESSAGES` | `0` | Set `1` to enable experimental `/v1/messages` translation |
| `WB_MAX_PAYLOAD_BYTES` | `16777216` | Max request body in bytes (1–256 MB) |
| `WB_CHAT_SLOT_WAIT` | `30` | Max seconds waiting for a concurrency slot before returning `429` |
| `WB_PANEL_LOOPBACK_OPEN` | `0` | Set `1` to skip panel login on loopback (trusted single-user hosts only) |

<details>
<summary>Advanced env vars, TLS bridge & troubleshooting</summary>

- **Go policies** (also configurable in UI): `WB_GO_AUTO_ROUTE`, `WB_GO_AUTO_TRIM`, `WB_GO_CONTEXT_GUARD`, `WB_GO_RETRY_TRANSIENT`.
- **Protocol & ledger**: `WB_USAGE_ROTATE_BYTES`, `WB_CLAUDE_ALIASES*`, `WB_EFFORT_ALIASES*`, `WB_BACKGROUND_MODEL_TARGET`, `WB_SANITIZE_LOOSE_BILLING`, `WB_MSGSTAT_SHARDS`, `WB_MSGSTAT_DAILY_SALT`, `WB_PROXY_CATALOG_REMOTE`, `WB_CA_BUNDLE`, `WB_CN_CHAT_UPSTREAM`, `WB_BRIDGE_RECOVERY`.
- **References**: [`docs/OUTBOUND-HEADER-AUDIT.md`](docs/OUTBOUND-HEADER-AUDIT.md) (outbound headers/bridge isolation), [`docs/TROUBLESHOOTING-11-128.md`](docs/TROUBLESHOOTING-11-128.md) (`400 / 11-128` triage).

</details>

---

## 5. Testing & Changelog

```bash
export PYTHONPATH=backend   # PowerShell: $env:PYTHONPATH = "backend"
python -X utf8 tests/run_all.py
```

- **393 test suites**: 298 Python + 95 JS (`node` required on `PATH`).
- Full release history: [**docs/CHANGELOG.md**](https://github.com/niyouqianma/workbuddy2api-hub/blob/main/docs/CHANGELOG.md).

---

## 6. Credits & Disclaimer

Built upon protocol research and open-source tooling from:
[Sliverkiss/workbuddy2api](https://github.com/Sliverkiss/workbuddy2api) · [L0NE-6/WorkBuddy-Daily](https://github.com/L0NE-6/WorkBuddy-Daily) · [88lin/workbuddy-auto-signin](https://github.com/88lin/workbuddy-auto-signin) · [linguo2625469/workbuddy2api-panel](https://github.com/linguo2625469/workbuddy2api-panel) · [misakano7545/workbuddy2api-panel](https://github.com/misakano7545/workbuddy2api-panel) · [Zhengyuuuui/workbuddy2api](https://github.com/Zhengyuuuui/workbuddy2api) · [yuanyuanyuan430/workbuddy2api-hub](https://github.com/yuanyuanyuan430/workbuddy2api-hub) · [CangShui/workbuddy-cliproxy-fix](https://github.com/CangShui/workbuddy-cliproxy-fix) · [lovingfish/workbuddy-cliproxy](https://github.com/lovingfish/workbuddy-cliproxy) · [mmqz/cpa-multi-plugins](https://github.com/mmqz/cpa-multi-plugins) · [rsfree/xhx2api](https://github.com/rsfree/xhx2api) · [aimod-cc/Agent2API](https://github.com/aimod-cc/Agent2API) · [ardeyouxipianyi/workbuddy2api](https://github.com/ardeyouxipianyi/workbuddy2api) · [deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) · [aodianjun/workbuddy2api-hub](https://github.com/aodianjun/workbuddy2api-hub) · [YTjungle666/workbuddy2api-hub](https://github.com/YTjungle666/workbuddy2api-hub) · [astral-sh/python-build-standalone](https://github.com/astral-sh/python-build-standalone).

**Disclaimer**: Provided strictly for protocol research and personal testing with no warranty. Use at your own risk.

<p align="center">
  <a href="https://star-history.com/#niyouqianma/workbuddy2api-hub&Date">
    <img src="https://api.star-history.com/svg?repos=niyouqianma/workbuddy2api-hub&type=Date" alt="Star History Chart" width="760">
  </a>
</p>

# WorkBuddy2API-Hub — 多出口本地 API 网关中枢

**简体中文** | [English](README_EN.md)

> [!IMPORTANT]
> **项目说明**：本项目为原仓库 `ardeyouxipianyi/workbuddy2api-hub` 原作者继续开发与持续维护的后续版本。
>
> **官方交流群**：[https://t.me/wb2apihub](https://t.me/wb2apihub)
>
> **赞助与合作**：诚邀赞助本项目持续开发与维护，欢迎联系 [ardeyouxipianyi@gmail.com](mailto:ardeyouxipianyi@gmail.com)，或通过官方交流群联系。
>
> **凭证安全**：本网关在本地运行并仅从本地账号目录（源码新装 `data/accounts/`，便携/Docker 发行包 `accounts/`）读取用户导入的凭证，不包含任何第三方上传或隐蔽收集逻辑。如曾暴露到公网，请立即停止暴露并前往官方吊销授权。

> [!WARNING]
> **风险提示**：2026-10-23 起上游显著收紧非官方客户端拦截；本项目仅供协议学习与个人自用，请优先使用官方客户端，勿用主账号、勿共享或转售，使用导致的限流、风控或封禁由使用者自行承担。

<p align="center">
  <a href="https://github.com/niyouqianma/workbuddy2api-hub/releases"><img src="https://img.shields.io/badge/Release-v2.8.5-2496ED?style=flat-square" alt="Version 2.8.5"></a>
  <img src="https://img.shields.io/badge/Python-3.9+-blue.svg?style=flat-square" alt="Python">
  <img src="https://img.shields.io/badge/API-OpenAI_Compatible-412991?style=flat-square" alt="OpenAI API">
  <img src="https://img.shields.io/badge/Dual_Engine-Python_&_Go-0DBD8B?style=flat-square" alt="Dual Engine">
  <img src="https://img.shields.io/badge/License-MIT-green.svg?style=flat-square" alt="License">
</p>

## 合作伙伴

<a href="https://www.ipwo.net/?ref=githubworkbuddy2apihub"><img width="5120" height="601" alt="IPWO 住宅代理" src="https://github.com/user-attachments/assets/e74e1c0a-d60f-46df-ae2f-84cbfb796db2" /></a>

IPWO动态住宅代理免费测试，静态住宅代理低至9.9元/月/条，覆盖195+地区纯净代理资源。
支持 HTTP(S) 和 SOCKS5 协议、国家与城市级定位及灵活会话设置，可为 AI API 网关、多账号管理和跨区域网络访问提供代理支持。优惠码：`0204`

注册地址：https://www.ipwo.net/?ref=githubworkbuddy2apihub

---

<a href="https://proxylane.dev/go/wb2api-gh"><img width="2560" height="320" alt="ProxyLane 住宅代理" src="https://github.com/niyouqianma/workbuddy2api-hub/releases/download/v2.8.0/proxylane_workbuddy2api_2560x320.png" /></a>

ProxyLane：原生静态 ISP 和动态住宅代理，支持 HTTP 和 SOCKS5，可以给每个账号的代理槽配一个固定 IP。98.7%的住宅 IP 经 Scamalytics 评定为低风险。群友首单输入优惠码 `WB2API30` 享 7 折，静态ISP、住宅、手机代理都适用。

注册地址：https://proxylane.dev/go/wb2api-gh

## 核心特性

- **四出口统一接口**：聚合 WorkBuddy（国际版 / 国内版）、CodeArts 与小浣熊（Raccoon），提供标准 OpenAI Chat / Responses（及可选 Anthropic Messages）接口，适配 Codex、Claude Code、NextChat 等客户端。
- **开箱即用与多端部署**：提供 Windows 便携版、Docker / NAS（群晖 / 飞牛 / 绿联）一键部署与源码运行，内置 Python / Go 双内核可随时切换。
- **多账号池与出口隔离**：支持浏览器 OAuth 导入、每账号独立 HTTP/SOCKS5 代理槽、设备指纹隔离、配额轮转与自动故障转移。
- **自动化福利与签到**：内置国内版成长任务与运营福利、国际版每日签到、CodeArts 自动签到；需真人操作的手机端/关注/公益任务只提示、不伪造。
- **可视化看板与 Key 分发**：实时请求与积分透视、多 API Key 权限分发（出口/模型/账号白名单）与额度护栏。
- **一键工作台启动**：Windows 下 `start-workbuddy-all.bat` 会先通过 `--probe-only` 探测已有健康实例，未运行时再拉起网关并打开工作台，避免重复启动。

> ⚡ **100% Vibe Coding**：由人类开发者提出架构与业务方向，AI 协同完成协议分析、调度与界面实现。提交贡献请先阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)。

---

## 一、快速启动

### 1. 本机便携版（推荐）

从 [Releases](https://github.com/niyouqianma/workbuddy2api-hub/releases/latest) 下载 `WorkBuddy2API-windows-x64-v*.zip`（Windows 整理版，解压双击 `WorkBuddy2API.exe`）或常规压缩包：

- **Windows**：双击 `start-wb-proxy.bat`（静默后台 + 日志窗口）或 `start-wb-proxy-visible.bat`（前台控制台）
- **macOS / Linux**：运行 `./start-wb-proxy.sh [端口]`（默认 `8788`，需 Python 3.9+）
- **局域网共享**：运行 `start-wb-proxy-lan.bat` / `./start-wb-proxy-lan.sh`（自动生成 API Key）
- **管理面板**：`http://127.0.0.1:8788/`（默认密码 `admin`，登录后请及时修改）· **API 地址**：`http://127.0.0.1:8788/v1`

### 2. Docker / NAS 部署

**一键脚本**：

```bash
# 直连 GitHub：
curl -fsSL https://raw.githubusercontent.com/niyouqianma/workbuddy2api-hub/main/quick-deploy.sh | bash

# 国内网络 / NAS 加速：
curl -fsSL https://gh-proxy.com/https://raw.githubusercontent.com/niyouqianma/workbuddy2api-hub/main/quick-deploy.sh | sudo bash
```

> 公网反代部署请在管道前指定 `WB_DEPLOY_MODE=public bash`，并搭配 Nginx / Caddy / Cloudflare Tunnel 启用 HTTPS。

**Docker Compose（示例）**：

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

更新镜像：`docker compose pull && docker compose up -d --force-recreate`。群晖 / 飞牛 / 绿联 NAS 权限与部署细节见 **[docs/NAS-DOCKER.md](docs/NAS-DOCKER.md)**。

### 3. 从源码运行

```bash
python -X utf8 backend/wb_proxy.py --port 8788
```

- 源码新装默认把数据写入 `data/accounts/` 与 `data/usage/`（已有根目录 `accounts/`、`usage/` 会自动沿用，注意不要同时在两处保留两套数据）。
- 若需在源码环境体验 Go 内核，可先构建二进制再用统一入口启动：`go -C gateway build -buildvcs=false -o ../bin/wb-gateway ./cmd/wb-gateway && python3 -X utf8 backend/wb_upgrade.py`（Windows 输出 `../bin/wb-gateway.exe` 并运行 `start-go-panel.bat`）。

---

## 二、双内核与回退

本项目**同时维护两套内核**，首次进入新版面板会弹出统一向导供确认，之后可在「设置 → 网关内核」随时切换（两者共用账号、配置与 SQLite 账本）：

| 内核 | 定位 | 存储与特性 |
| --- | --- | --- |
| **Python 经典内核（稳定 · 推荐）** | 新装默认，成熟稳定、兼容性最佳 | 支持 JSONL 与 SQLite；支持智能多进程计算池与 SQLite 并发分组提交 |
| **Go 原生内核（性能好）** | 低内存、高并发 | 需使用 SQLite 账本（向导自动备份并核对转换）；仍可能存在少量 Bug，稳定性不如 Python，支持随时切回 |

### 内核切换与回退（v2.6.1 / v2.4.1）

- **方案一：保留当前版本，切回 Python（首选）**：在「设置 → 网关内核」切换为 Python 并按提示重启（Go 切回 Python 会等待在途请求结束后平滑重启，共用全部账号、配置与 SQLite 账本）。若面板无法打开，可设置环境变量 `WB_GATEWAY_ENGINE=python` 并重启（Docker 写入 `environment` 后重建容器；日后想恢复面板自由切换需移除该变量）。
- **方案二：停服备份后回退旧版**：先停服并完整备份数据目录（或先在「设置 → 系统与维护 → 数据备份与恢复」导出完整 ZIP），再按原有账本选择：
  - 保留 SQLite 账本优先回退 **[v2.6.1](https://github.com/niyouqianma/workbuddy2api-hub/releases/tag/v2.6.1)**（Docker 镜像 `ghcr.io/niyouqianma/workbuddy2api-hub:v2.6.1`）；
  - 仅保留旧版 JSONL 备份时可选 **[v2.4.1](https://github.com/niyouqianma/workbuddy2api-hub/releases/tag/v2.4.1)**（Docker 镜像 `ghcr.io/niyouqianma/workbuddy2api-hub:v2.4.1`）。

<details>
<summary>查看 Windows / Docker 回退步骤</summary>

- **Windows 便携版**：暂停使用并完整备份 `accounts/` 与 `usage/`（整理版为 `data/`）→ 下载对应旧版压缩包解压到**新目录**（勿直接覆盖当前目录）→ 将对应账本时期的备份放入旧包目录后运行 `start-wb-proxy.bat`。
- **Docker / NAS**：先备份 Compose 文件与挂载卷，将镜像固定为 `:v2.6.1` 或 `:v2.4.1`，移除仅 Go 内核使用的参数并确保挂载的是对应旧版数据的副本（**切勿执行 `docker compose down -v`**，也不要让旧版直写新版账本），然后更新启动：

```bash
docker compose pull wb-proxy
docker compose up -d --no-build wb-proxy
docker compose logs --tail=50 wb-proxy
```

</details>

---

## 三、出口接入与客户端配置

### 1. 账号与多出口管理

- **WorkBuddy（国际版 / 国内版）**：看板点「+ 添加账号 (OAuth)」浏览器登录入库，支持按账号绑定独立代理槽（HTTP / SOCKS5）。
- **CodeArts / 小浣熊（Raccoon）**：在「设置 → 接入」开启开关后切到对应顶部视图导入；CodeArts 按 `/v1/models?realm=codearts` 返回的精确 ID 调用；小浣熊支持浏览器 OAuth、`auth.json` 扫描导入、Chat/Responses/Messages 对话及 `raccoon-image-gen` 生图/改图。
- **多 API Key 权限**：在「设置 → API Key」可限制单个 Key 允许访问的出口、模型通配符（如 `deepseek*`）、指定账号及日/累计/并发上限。

### 2. 客户端连接

- **Base URL**：`http://127.0.0.1:8788/v1`（局域网用 `<局域网IP>`）
- **Codex CLI（Responses）**：设置 `OPENAI_BASE_URL="http://127.0.0.1:8788/v1"` 与 `OPENAI_API_KEY`
- **Claude Code（Messages）**：网关开启 `WB_ENABLE_ANTHROPIC_MESSAGES=1` 后，设置 `ANTHROPIC_BASE_URL="http://127.0.0.1:8788"` 与 `ANTHROPIC_API_KEY`
- **Claude Desktop 映射与推理档位**：`claude-*` 前缀映射及 `xhigh` / `ultra` 档位归一化详情见 **[docs/CLAUDE-DIRECT-AND-EFFORT.md](docs/CLAUDE-DIRECT-AND-EFFORT.md)**

### 3. 主要 API 端点

| 能力 | 方法 | 路径 | 说明 |
| --- | --- | --- | --- |
| 聊天补全 / Responses | `POST` | `/v1/chat/completions` · `/v1/responses` | OpenAI 标准对话与 Codex Responses |
| Anthropic Messages | `POST` | `/v1/messages` | 实验性 Messages 适配（需环境变量开启） |
| 模型目录 / 健康检查 | `GET` | `/v1/models` · `/health` · `/health/live` | 模型清单、号池就绪度与轻量存活探针 |
| 媒体与语音 | `POST`/`GET` | `/v1/images/*` · `/v1/videos/*` · `/v1/audio/*` | 生图/改图/去水印、异步生视频、TTS/ASR |
| 文本嵌入 / MCP | `POST` | `/v1/embeddings` · `/mcp` | `bge-m3` 向量与 MCP 2025-06-18 工具集 |
| 外部 OAuth 授权入池 | `POST`/`GET` | `/v1/accounts/authorize` · `/v1/accounts` | 按 `realm=cn\|intl` 发起浏览器授权与查号 |

---

## 四、常用环境变量

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `PORT` | `8788` | 监听端口 |
| `API_KEY` | 自动生成 | 初始推理 Key（面板配置多 Key 后由面板接管） |
| `WB_GATEWAY_ENGINE` | 留空 | `python` 或 `go`；显式设置将锁定面板内核切换 |
| `WB_DEPLOY_MODE` | `lan` | `quick-deploy.sh` 部署模式：`lan` / `local` / `public` |
| `WB_TLS_FINGERPRINT` | `auto` | 出站 TLS：`auto`（优先 Go/uTLS 桥，失败自动回退 Python）/`python`/`node` |
| `WB_CREDIT_AUTO_SYNC` | `0` | 设为 `1` 开启请求后活跃账号余额防抖刷新（估值为 `≈` 标记） |
| `WB_ENABLE_ANTHROPIC_MESSAGES` | `0` | 设为 `1` 开启实验性 `/v1/messages` 协议转换 |
| `WB_MAX_PAYLOAD_BYTES` | `16777216` | 单次请求体上限（字节，1–256 MB） |
| `WB_CHAT_SLOT_WAIT` | `30` | 并发槽位排队等待秒数，超时返回 429 |
| `WB_PANEL_LOOPBACK_OPEN` | `0` | 设为 `1` 允许本机回环免密看面板（反代/共享主机勿开） |

<details>
<summary>进阶环境变量、TLS 桥边界与常见排查</summary>

- **Go 战略与流量策略**（均可在「设置 → 网关内核」可视化配置，环境变量优先）：`WB_GO_AUTO_ROUTE`、`WB_GO_AUTO_TRIM`、`WB_GO_CONTEXT_GUARD`、`WB_GO_RETRY_TRANSIENT`。
- **协议与账本**：`WB_USAGE_ROTATE_BYTES`（默认 `8388608`）、`WB_CLAUDE_ALIASES_ENABLED` / `WB_CLAUDE_ALIASES`、`WB_EFFORT_ALIASES_ENABLED` / `WB_EFFORT_ALIASES`、`WB_BACKGROUND_MODEL_TARGET`、`WB_SANITIZE_LOOSE_BILLING`、`WB_MSGSTAT_SHARDS`、`WB_MSGSTAT_DAILY_SALT`、`WB_PROXY_CATALOG_REMOTE`、`WB_CA_BUNDLE`、`WB_CN_CHAT_UPSTREAM`、`WB_IDENTITY_OS` / `WB_IDENTITY_ARCH` / `WB_IDENTITY_NODE_VERSION`。
- **TLS 桥细节**：各路径头顺序与桥隔离说明见 [`docs/OUTBOUND-HEADER-AUDIT.md`](docs/OUTBOUND-HEADER-AUDIT.md)；`WB_BRIDGE_RECOVERY=0` 可关闭桥异常退出自动退避恢复。
- **故障排查**：遇到 `400 / 11-128` 请按 [`docs/TROUBLESHOOTING-11-128.md`](docs/TROUBLESHOOTING-11-128.md) 抓取最小对照样本；遇到 `invalid_grant` / `refresh token revoked` 通常是多实例或与官方客户端同时刷新一次性 `refresh_token` 所致，在看板重新扫码登录即可。

</details>

---

## 五、测试与更新日志

```bash
export PYTHONPATH=backend   # PowerShell: $env:PYTHONPATH = "backend"
python -X utf8 tests/run_all.py
```

- 393 个套件：298 个 Python + 95 个 JS（`node` 须在 `PATH` 上）。
- 完整版本更新历史请参阅 [**docs/CHANGELOG.md**](https://github.com/niyouqianma/workbuddy2api-hub/blob/main/docs/CHANGELOG.md)。

---

### Unreleased

- 使用 Go 托管面板时，可设置 `WB_GO_DISABLE_ON_11140=1`。WorkBuddy 返回 HTTP 403 且错误码为 11140 时，网关会立即停止本次请求，停用该账号的模型调用和自动任务。重启后仍然生效，确认限制解除后可在面板手动启用。默认关闭，沿用 12 小时冷却。其他 403 不会触发停用。
- With the Go-managed panel, set `WB_GO_DISABLE_ON_11140=1` to stop the current request and disable both dispatch and scheduled tasks when WorkBuddy returns HTTP 403 with code 11140. The account stays disabled across restarts until you re-enable it in the panel. The default remains a 12-hour cooldown. Other 403 responses do not disable accounts.

- 上游明确吊销会话时，账号页会提示重新登录，即使本地令牌尚未到期。国内版选择 CLI 或将其加入自动切换时会显示相关风险提示。详见 [#199](https://github.com/niyouqianma/workbuddy2api-hub/issues/199)。
- The dashboard now asks you to sign in again when the upstream explicitly revokes a session, even before local expiry. A notice appears when selecting CLI for a CN account or including it in automatic switching.

- 新导航的外观菜单新增「黑白布局」，调整登录页、总览、账号工具栏和移动端排版。默认关闭，选择仅保存在当前浏览器。再次点击即可恢复原布局，切换时页面会重新加载。
- The appearance menu in the new navigation now offers a **Monochrome layout** for sign-in, the overview, account tools and mobile screens. It is off by default and saved in this browser only. Toggle it again to restore the original layout. Switching reloads the page.

## 六、致谢与免责声明

本项目在协议逆向、风控规避与工程化过程中参考并致谢以下开源项目（排名不分先后）：

- **协议与风控参考**：[Sliverkiss/workbuddy2api](https://github.com/Sliverkiss/workbuddy2api) · [L0NE-6/WorkBuddy-Daily](https://github.com/L0NE-6/WorkBuddy-Daily) · [88lin/workbuddy-auto-signin](https://github.com/88lin/workbuddy-auto-signin) · [linguo2625469/workbuddy2api-panel](https://github.com/linguo2625469/workbuddy2api-panel) · [misakano7545/workbuddy2api-panel](https://github.com/misakano7545/workbuddy2api-panel) · [Zhengyuuuui/workbuddy2api](https://github.com/Zhengyuuuui/workbuddy2api) · [yuanyuanyuan430/workbuddy2api-hub](https://github.com/yuanyuanyuan430/workbuddy2api-hub) · [CangShui/workbuddy-cliproxy-fix](https://github.com/CangShui/workbuddy-cliproxy-fix) · [lovingfish/workbuddy-cliproxy](https://github.com/lovingfish/workbuddy-cliproxy) · [mmqz/cpa-multi-plugins](https://github.com/mmqz/cpa-multi-plugins) · [rsfree/xhx2api](https://github.com/rsfree/xhx2api) · [aimod-cc/Agent2API](https://github.com/aimod-cc/Agent2API) · [ardeyouxipianyi/workbuddy2api](https://github.com/ardeyouxipianyi/workbuddy2api) · [deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
- **打包与生态**：[aodianjun/workbuddy2api-hub](https://github.com/aodianjun/workbuddy2api-hub)（OpenWrt）· [YTjungle666/workbuddy2api-hub](https://github.com/YTjungle666/workbuddy2api-hub)（Rust 分支）· [astral-sh/python-build-standalone](https://github.com/astral-sh/python-build-standalone)（便携运行时）

**免责声明**：本项目仅用于协议研究与个人开发测试，不提供商业服务或可用性担保。因使用非官方客户端导致的一切风险由使用者自行承担。

<p align="center">
  <a href="https://star-history.com/#niyouqianma/workbuddy2api-hub&Date">
    <img src="https://api.star-history.com/svg?repos=niyouqianma/workbuddy2api-hub&type=Date" alt="Star History Chart" width="760">
  </a>
</p>

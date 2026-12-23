"""GatewayDispatch mixin for the public gateway. See wb_proxy for runtime composition."""

from urllib.parse import urlparse, parse_qs
import time
import wb_chat_scheduling
import wb_pool_scope
import wb_settings


def initialize(runtime):
    global app
    app = runtime





class GatewayDispatch:
    def do_OPTIONS(self):
        raw_path = (getattr(self, "path", "") or "").split("?", 1)[0]
        if raw_path.startswith("/_internal/gateway/"):
            return self._error(404, "not found", "invalid_request_error")
        reject_ip = getattr(self, "_reject_blacklisted_ip", None)
        if reject_ip is not None and reject_ip():
            return
        self._strip_pinned_prefix_only()
        self.send_response(204)
        if app.cors_origin_allowed(self.path):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        raw_path = (getattr(self, "path", "") or "").split("?", 1)[0]
        if raw_path.startswith("/_internal/gateway/"):
            if not app._is_verified_internal_request(getattr(self, "headers", None)) or app._HYBRID_CONTROL is None:
                return self._error(404, "not found", "invalid_request_error")
            return app._HYBRID_CONTROL.handle("GET", raw_path, self)
        reject_ip = getattr(self, "_reject_blacklisted_ip", None)
        if reject_ip is not None and reject_ip():
            return
        if not self._apply_pinned_route():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path == "/v1/accounts":
            return self._get_external_accounts(query)
        if path.startswith("/v1/accounts/authorize/"):
            request_id = path[len("/v1/accounts/authorize/"):].strip("/")
            return self._get_external_authorize_status(request_id)
        if path == "/api/external/keys":
            return self._get_external_keys()
        if path == "/api/external/call-records":
            return self._get_external_call_records(query)
        # 媒体任务/目录/产物与文本模型清单、文本统计各走各的入口。
        # 媒体入口上的 /v1/models 必须拒绝，否则客户端会以为这个实例也能对话；
        # 文本入口上的媒体查询同样拒绝，避免把「没有媒体号」误报成媒体功能坏了。
        is_media_route = (
            path == "/v1/media/tasks"
            or path.startswith("/v1/videos/")
            or path in ("/v1/media/models", "/media/models")
        )
        is_text_route = path in (
            "/v1/models", "/models", "/codex/models", "/v1/balance-summary",
            "/usage", "/v1/usage", "/usage/recent", "/usage/analytics", "/usage/live",
            "/usage/model-credit-trend",
            "/usage/by-account", "/usage/remaining", "/usage/perf",
            "/usage/timeseries", "/usage/board", "/activity/history",
        )
        if is_media_route and not wb_pool_scope.entry_allows(
                wb_pool_scope.SCOPE_MEDIA):
            return self._error(
                403, "这个入口只服务文本模型；图片 / 视频请走媒体号池的入口",
                "pool_boundary")
        if is_text_route and not wb_pool_scope.entry_allows(
                wb_pool_scope.SCOPE_TEXT):
            return self._error(
                503, "这个入口只服务图片 / 视频生成；文本模型请走文本号池的入口",
                "pool_boundary")
        # The standalone configurator, for clients on machines that do not run
        # the gateway. Served before the panel gate and deliberately without a
        # session: the machines that need it are exactly the ones that cannot
        # pass the loopback check, and the body is public source code (the
        # same wb_agents.py shipped in the repository, no secrets inside).
        if path == "/agents/cli":
            return self._get_agents_cli()
        if path == "/oauth/callback":
            # 华为云 OAuth 浏览器回调：不带面板会话，靠 ticket_id/secret 匹配会话。
            return self._get_codearts_oauth_callback(query)
        if path == "/auth/callback":
            # 小浣熊 OAuth 浏览器环回回调：不带面板会话，靠 state 匹配会话。
            return self._get_raccoon_oauth_callback(query)
        if (getattr(getattr(self, "server", None), "managed_panel", False) is True
                and path in ("/v1/models", "/models", "/codex/models", "/v1/media/models", "/v1/media/tasks",
                             "/v1/usage", "/v1/balance-summary") and not self._panel_ok()):
            return self._error(401, "panel password required", "invalid_request_error")
        if self._is_panel_route(path) and not self._panel_ok():
            return self._error(401, "panel password required", "invalid_request_error")
        if path == app.MCP_PATH:
            # MCP 是无状态单发请求，GET 没有意义。明确回 405 + Allow，而不是
            # 让它掉进 404：客户端据此能分清「端点存在但方法不对」和「路径写错了」。
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            if app.cors_origin_allowed(path):
                self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            return
        if path in ("/", "/dashboard", "/ui"):
            return self._get_dashboard()
        if path == "/panel/status":
            return self._get_panel_status()
        if path == "/console/state":
            return self._get_console_state()
        if path == "/health/live":
            return self._json(200, {"ok": True})
        if path == "/health":
            return self._get_health()
        if path == "/realm":
            return self._get_realm()
        if path == "/codearts/overview":
            return self._get_codearts_overview()
        if path == "/codearts/accounts":
            return self._get_codearts_accounts()
        if path == "/raccoon/overview":
            return self._get_raccoon_overview()
        if path == "/raccoon/accounts":
            return self._get_raccoon_accounts()
        if path == "/raccoon/accounts/export":
            return self._get_raccoon_accounts_export(query)
        if path == "/raccoon/desktop/scan":
            return self._get_raccoon_desktop_scan()
        if path == "/v1/balance-summary":
            return self._get_v1_balance_summary()
        if path in ("/v1/models", "/models"):
            return self._get_v1_models()
        if path == "/codex/models":
            return self._get_codex_models(query)
        if path == "/v1/media/tasks":
            return self._get_media_tasks(query)
        if path.startswith("/v1/videos/"):
            return self._get_media_video(path, query)
        if path in ("/v1/media/models", "/media/models"):
            # 媒体模型清单（含 videoGeneration 原样）。**不进 /v1/models**：
            # 那个清单是给聊天客户端用的，塞进媒体模型会让客户端拿它去对话。
            return self._get_media_models(query)
        if path in ("/usage", "/v1/usage"):
            return self._get_v1_usage(query)
        if path == "/settings/gateway/onboarding":
            return self._gateway_onboarding(False)
        if path == "/settings/gateway/wizard":
            return self._gateway_wizard(False)
        if path == "/settings/gateway":
            return self._gateway_panel(False)
        if path == "/settings/usage-index":
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            index = app.USAGE_DB
            status = index.status() if index is not None else {"state": "off"}
            tag = app._cache_etag("usage-index", status, status.get("last_sync") or 0)
            return self._json_cached(200, lambda: status, lambda: tag)
        if path == "/usage/live":
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._json(200, wb_chat_scheduling.live(app))
        if path == "/usage/recent":
            return self._get_usage_recent(query)
        if path == "/accounts/credits/detail":
            return self._get_account_credits_detail(query)
        if path == "/accounts/credits":
            return self._get_accounts_credits()
        if path == "/accounts/credits/grants":
            return self._get_account_credits_grants()
        if path == "/accounts":
            return self._get_accounts(query)
        if path == "/accounts/export":
            return self._get_accounts_export(query)
        if path == "/accounts/login/poll":
            return self._get_accounts_login_poll(query)
        if path == "/usage/analytics":
            return self._get_usage_analytics(query)
        if path == "/usage/model-credit-trend":
            return self._get_model_credit_trend(query)
        if path == "/usage/board":
            return self._get_usage_board(query)
        if path == "/usage/by-account":
            return self._get_usage_by_account()
        if path == "/usage/remaining":
            return self._get_usage_remaining()
        if path == "/usage/perf":
            return self._get_usage_perf(query)
        if path == "/usage/timeseries":
            return self._get_usage_timeseries(query)
        if path == "/usage/retention":
            return self._get_usage_retention()
        if path == "/activity/history":
            return self._get_activity_history(query)
        if path == "/tasks":
            return self._get_tasks(query)
        if path == "/tasks/progress":
            return self._get_tasks_progress(query)
        if path == "/scheduler":
            return self._get_scheduler()
        if path == "/pricing":
            return self._get_pricing()
        if path == "/settings":
            return self._get_settings()
        if path == "/settings/data-backup":
            return self._data_backup("status")
        if path == "/settings/data-backup/export":
            return self._data_backup("export")
        if path == "/updates":
            return self._get_updates()
        if path == "/updates/backups":
            return self._get_update_backups()
        if path == "/proxy/slots":
            if not self._panel_ok():
                return self._error(
                    401, "panel password required", "invalid_request_error"
                )
            return self._json(200, {"slots": app.proxy_slots_view()})
        if path.startswith("/proxy/urnetwork/"):
            if not self._panel_ok():
                return self._error(
                    401, "panel password required", "invalid_request_error"
                )
            return self._handle_urnetwork_get(path, query)
        if path == "/logs":
            return self._get_logs(query)
        if path == "/logs/export":
            return self._get_logs_export()
        if path == "/settings/reveal":
            return self._get_settings_reveal(query)
        if path == "/agents":
            # ?realm=intl|cn：看板把当前视图（以及所选 Key 绑定的出口）带上来，
            # 后端据此挑该出口的目录；不带就退回 Key 绑定、再退回全局出口
            # （见 _agents_realm）。
            return self._get_agents({"realm": (query.get("realm") or [""])[0]})
        if path == "/agents/model-selection":
            return self._get_agents_model_selection()
        if path == "/agents/available":
            # 看板启动时用这个廉价判定决定要不要显示入口：不 import
            # wb_agents、不做任何探测（issue #246）。
            return self._json(200, {"enabled": self._agents_client_allowed()})
        return self._error(404, "not found", "invalid_request_error")

    def _anthropic_route(self):
        """True when the request path is one of the Anthropic Messages routes.

        Errors raised before the route dispatcher runs (body read, size cap)
        have to answer in the Anthropic envelope, or a Claude Code client sees
        an OpenAI-shaped error it cannot parse.
        """
        return self.path.split("?")[0] in (
            "/v1/messages", "/messages",
            "/v1/messages/count_tokens", "/messages/count_tokens",
        )

    def do_POST(self):
        raw_path = (getattr(self, "path", "") or "").split("?", 1)[0]
        if raw_path.startswith("/_internal/gateway/"):
            if not app._is_verified_internal_request(getattr(self, "headers", None)) or app._HYBRID_CONTROL is None:
                return self._error(404, "not found", "invalid_request_error")
            return app._HYBRID_CONTROL.handle("POST", raw_path, self)
        reject_ip = getattr(self, "_reject_blacklisted_ip", None)
        if reject_ip is not None and reject_ip():
            return
        if not self._apply_pinned_route():
            return
        path = self.path.split("?")[0]
        if path in ("/settings/data-backup/import", "/settings/data-backup/confirm",
                    "/settings/data-backup/cancel"):
            return self._data_backup(path.rsplit("/", 1)[1])
        if path == "/v1/accounts/authorize":
            started = time.time()
            if not self._external_authorized("account:auth"):
                if self._external_auth_failure_status() != 401:
                    self._external_call_log(
                        path, "POST", self._external_auth_failure_status(), "", started)
                return
            payload = self._payload_or_error()
            if payload is None:
                self._external_call_log(path, "POST", 400, "", started)
                return
            realm = self._external_realm(payload.get("realm"))
            if not realm:
                return self._external_error(path, "POST", "", started, 400,
                                            "realm must be cn or intl")
            if app.POOL is None:
                return self._external_error(path, "POST", realm, started, 503,
                                            "account pool unavailable", "api_error")
            try:
                started_login = app.POOL.start_login(
                    realm=realm, platform="CLI", proxy_slot=None, taken_slots=())
                auth_url = str(
                    (started_login or {}).get("authUrl") or "").strip()
                state = str((started_login or {}).get("state") or "").strip()
                if not auth_url or not state:
                    raise RuntimeError("authorization response is incomplete")
                key_id = (getattr(self, "external_key_entry", None) or {}).get("id") or ""
                request_id = app.EXTERNAL_AUTH_REQUESTS.create(
                    realm, state, auth_url, key_id=key_id)
            except Exception as exc:
                app.log("external API authorization start failed: %s" % str(exc)[:240],
                    level="WARN", tag="api")
                return self._external_error(path, "POST", realm, started, 502,
                                            "could not start authorization",
                                            "api_error")
            return self._external_json(path, "POST", realm, started, 200, {
                "request_id": request_id,
                "status": "pending",
                "realm": realm,
                "auth_url": auth_url,
            })
        if path == "/api/external/keys":
            return self._handle_external_keys_post()
        # Arrival trace for the model routes only, before any body work: the
        # chat log line is written after the body is in hand, so a request whose
        # upload is slow (or that a CDN in front of us is still buffering) left
        # no trace at all - a conversation could look "stuck for minutes" while
        # the gateway had no line to show for it. This marks the moment the
        # request head reached this process; pair it with body_wait to tell
        # "arrived but still uploading" from "never arrived".
        if path in app._CHAT_PATHS:
            app.log("chat head: %s content_length=%s key=%s"
                % (path, self.headers.get("Content-Length") or "-",
                   app.key_label(self._key_id()) or "-"), tag="chat")
        if path in app.BODYLESS_PANEL_POSTS:
            # 这一组路由不解析 body，但面板按钮确实会发一个 `{}`：不在这里排空，
            # 残留字节就会成为同一条连接上下一个请求的请求行（见 BODYLESS_PANEL_POSTS
            # 的注释）。顺序与 _error() 相同：先应对 `Expect: 100-continue`，否则客户端
            # 根本不发 body，排空会一直等一个永远不会到的载荷。
            self._handle_expect_continue()
            self._discard_body()
        if path.startswith("/v1beta/models/"):
            # Gemini 原生入口：转成 Chat 请求后走本进程的 /v1/chat/completions，
            # 响应再转回 GenerateContentResponse（含 groundingMetadata）。
            return self._route_gemini(path)
        if path.startswith("/v1/tools/"):
            # web 网关的三个能力端点（搜索 / 抓取 / 搜索+抓取）。鉴权与
            # 请求体处理都复用既有管线，不认识该路径时内部回 404。
            return self._route_web_gateway(path)
        if path == "/console/toggle":
            # Panel-only management write: 收起/唤出本进程自己的控制台窗口，
            # 与设置、定价那几个写入同一个门。按钮带 `{}` body，
            # 路由内负责排空（见 _route_console_toggle）。
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._route_console_toggle()
        if path == "/shutdown":
            # 面板顶栏的「关闭服务」：优雅退出（先回响应再 os._exit），
            # 端口随进程释放；再次启动走原来的启动脚本。
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._route_shutdown()
        if path in ("/settings/gateway/restart-panel", "/settings/gateway/reload"):
            return self._managed_panel_action(path.rsplit("/", 1)[1])
        if path == "/settings/gateway/clear-unresolved":
            return self._gateway_clear_unresolved()
        if path == "/settings/gateway/next-engine":
            return self._gateway_next_engine()
        if path == "/settings/gateway/selftest":
            import wb_gateway_selftest
            return wb_gateway_selftest.handle(self, app._GATEWAY_MANAGER)
        if path == "/settings/gateway/onboarding":
            return self._gateway_onboarding(True)
        if path == "/settings/gateway/wizard":
            return self._gateway_wizard(True)
        if path == "/settings/gateway":
            return self._gateway_panel(True)
        if path in ("/settings", "/settings/save"):
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._handle_settings_save()
        if path == "/settings/device-token/reload":
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._route_device_token_reload()
        if path == "/settings/restriction/reset":
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            app.reset_restriction_state()
            return self._json(200, {
                "ok": True,
                "message": "风控连坐暂停已立即解除 / Restriction hold cleared",
                "restriction_holds": {},
            })
        if path == "/settings/rescue/reset":
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            app.CONTENT_RESCUE.reset()
            return self._json(200, {
                "ok": True,
                "message": "11-128 内容抢救记忆已清空",
                "content_rescue": app.CONTENT_RESCUE.stats(),
            })
        if path == "/usage/prune":
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._post_usage_prune()
        if path == "/updates/check":
            # Panel-only management write, like the pricing ones. No body to
            # read: the action takes no parameters, so a button that posts
            # nothing must not be answered with "invalid JSON body".
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._route_update_check()
        if path == "/updates/install":
            # The panel session can only enqueue a version tag. The separate
            # root-owned updater rechecks the fixed repository and release
            # assets before it writes any managed application file.
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._route_update_install()
        if path == "/updates/rollback":
            # Same gate as the install button: the panel session may only queue
            # a version that already has a complete local backup, and the
            # executor re-checks everything before touching a file.
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            payload = self._payload_or_error()
            if payload is None:
                return
            return self._route_update_rollback(payload)
        if path in ("/pricing/refresh", "/pricing/mapping"):
            # Panel-only management writes (the pricing table is the panel's
            # own view of the estimate). Registered here because the generic
            # dispatcher below only routes chat and account paths - POST
            # /pricing/refresh used to 404, which made the panel's "立即取价"
            # button fail silently behind its toast.
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            payload = self._payload_or_error()
            if payload is None:
                return
            if path == "/pricing/mapping":
                return self._route_pricing_mapping(payload)
            return self._route_pricing_refresh(payload)
        if path == "/catalog/refresh":
            # Panel-only management write, like the pricing ones: it spends
            # one upstream /v3/config call and republishes that realm's
            # catalogue, so it answers to the panel session rather than to
            # an API key.
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            payload = self._payload_or_error()
            if payload is None:
                return
            return self._route_catalog_refresh(payload)
        if path == "/catalog/test-models":
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            payload = self._payload_or_error()
            if payload is None:
                return
            return self._route_catalog_test_models(payload)
        if path == "/quota-scan/run":
            if not self._panel_ok():
                return self._error(401, "panel password required", "invalid_request_error")
            return self._route_quota_scan_run()
        if path.startswith("/proxy/"):
            if not self._panel_ok():
                return self._error(
                    401, "panel password required", "invalid_request_error"
                )
            payload = self._payload_or_error()
            if payload is None:
                return
            return self._handle_proxy_slots(path, payload)
        if path in ("/agents/apply", "/agents/restore",
                    "/agents/model-selection"):
            if not self._panel_ok():
                return self._error(
                    401, "panel password required", "invalid_request_error"
                )
            payload = self._payload_or_error()
            if payload is None:
                return
            # 勾选清单只是数据、不碰本机配置目录，所以远程看板也能保存；
            # apply / restore 改的是网关所在机器的配置文件，只允许本机操作。
            if path == "/agents/model-selection":
                return self._handle_agents_model_selection(payload)
            if not self._agents_client_allowed():
                return self._error(
                    403,
                    "agent config is only available from the machine running the gateway",
                    "invalid_request_error",
                )
            if path == "/agents/apply":
                return self._handle_agents_apply(payload)
            return self._handle_agents_restore(payload)
        if path in ("/panel/login", "/panel/logout", "/panel/password"):
            return self._handle_panel(path)
        if self._is_panel_route(path) and not self._panel_ok():
            return self._error(401, "panel password required", "invalid_request_error")
        if path == app.MCP_PATH:
            # MCP 端点自己读 body：它的错误必须是 JSON-RPC 的 -32700 / -32600，
            # 而不是网关惯用的 `{"error": ...}` 信封——客户端按协议解析，给它
            # OpenAI 形状等于没回。所以在这里就分流，不进下面那套 payload 逻辑。
            # In Go managed_panel mode, Go owns API-key auth and media execution
            # and forwards only read-only get_model_remaining over the verified
            # private channel.
            if (getattr(getattr(self, "server", None), "managed_panel", False) is True
                    and getattr(self, "_hybrid_verified", False) is True):
                self.key_entry = app.identify_key(self._supplied_key())
                if not self.key_entry:
                    return self._error(401, "invalid API key", "invalid_request_error")
                return self._handle_mcp(allowed_tools=("get_model_remaining",))
            if not self._authorized():
                return
            return self._handle_mcp()
        # 生视频的取消：路径里带 task id，进不了 MEDIA_POST_PATHS 的精确匹配。
        if path.startswith("/v1/videos/") and path.endswith("/cancel"):
            if not self._authorized():
                return
            if not wb_pool_scope.entry_allows(wb_pool_scope.SCOPE_MEDIA):
                return self._error(
                    403, "这个入口只服务文本模型；图片 / 视频请走媒体号池的入口",
                    "pool_boundary")
            self._handle_expect_continue()
            self._discard_body()
            task_id = path[len("/v1/videos/"):-len("/cancel")].strip("/")
            return self._media_cancel(task_id)
        is_messages_route = path in (
            "/v1/messages", "/messages",
            "/v1/messages/count_tokens", "/messages/count_tokens",
        )
        is_account_route = (
            path.startswith("/accounts/")
            or path == "/realm"
            or path.startswith("/tasks")
            or path.startswith("/scheduler")
            or path.startswith("/logs")
            or path.startswith("/codearts")
            or path.startswith("/raccoon")
        )
        # 媒体路由（生图 / 改图 / 生视频）与 chat 并列：同一个 API Key 门，但不占
        # chat 的并发槽，也不进 chat 的模型别名与 body 改写。不在这行放行，它们
        # 会连"开关关着就 404"都走不到——直接被这里判成 not found。
        is_media_route = path in app.MEDIA_POST_PATHS
        is_audio_route = path in app.AUDIO_POST_PATHS
        # 去水印与嵌入同理：各自有独立开关，开关关着要能回 403（"功能在，没开"），
        # 所以必须先放行到各自的处理函数，而不是在这里统一判 404。
        is_watermark_route = path in app.WATERMARK_POST_PATHS
        is_embeddings_route = path in app.EMBEDDINGS_POST_PATHS
        if (not is_account_route and not is_messages_route
                and not is_media_route and not is_audio_route
                and not is_watermark_route and not is_embeddings_route
                and path not in (
                    "/v1/chat/completions", "/chat/completions",
                    "/v1/completions", "/completions",
                    "/v1/responses", "/responses",
                    "/v1/responses/compact", "/responses/compact")):
            return self._error(404, "not found", "invalid_request_error")
        if is_messages_route:
            if not self._key_ok():
                return self._anthropic_error(
                    401, "missing or invalid API key", "authentication_error")
        elif not self._authorized():
            return
        if is_audio_route:
            kind = "tts" if path.endswith("/speech") else "asr"
            if not wb_settings.audio_enabled(app.ACCOUNTS_DIR, kind):
                return self._error(
                    403,
                    "%s is disabled; enable it in Settings -> Media"
                    % ("TTS" if kind == "tts" else "ASR"),
                    "permission_error")
        if is_media_route and not wb_pool_scope.entry_allows(wb_pool_scope.SCOPE_MEDIA):
            return self._error(
                403, "这个入口只服务文本模型；图片 / 视频请走媒体号池的入口",
                "pool_boundary")
        if (not is_media_route
                and not wb_pool_scope.entry_allows(wb_pool_scope.SCOPE_TEXT)):
            return self._error(
                503, "这个入口只服务图片 / 视频生成；文本模型请走文本号池的入口",
                "pool_boundary")
        # Fail closed until the Anthropic-to-Chat bridge has verified prompt-cache
        # parity. Reject before forwarding or recording any paid usage.
        if is_messages_route and not app._anthropic_messages_enabled():
            return self._anthropic_error(
                400,
                "Anthropic Messages is disabled by default: this gateway "
                "translates requests to Chat Completions and ignores "
                "cache_control. This can cause excessive credit consumption. "
                "Enable it in the Settings panel or set WB_ENABLE_ANTHROPIC_MESSAGES=1 "
                "to opt in at your own risk (see issue #367).",
                "invalid_request_error")
        if is_audio_route:
            payload = self._audio_payload_or_error(path)
        elif is_media_route:
            # 改图的输入图是 data URL，8 MB 原图编码后约 10.7 MB；通用上限
            # （默认 16 MB，还可能被 max_payload_mb 调小）会把一次合法请求判成 413。
            payload = self._payload_or_error_for_media(path)
        elif is_watermark_route:
            # 整图 base64 比改图还大，另给一个更宽的上限。
            payload = self._payload_or_error_for_media(
                extra_min_bytes=app.WATERMARK_MAX_PAYLOAD_BYTES)
        else:
            payload = self._payload_or_error(allow_list=(path == "/accounts/import"))
        if payload is None:
            return
        if not is_account_route:
            # 每 Key 累计积分额度（0/缺省 = 不限）。同样放在并发槽位之前：
            # 已经烧完的 Key 不该先排队等 WB_CHAT_SLOT_WAIT 秒再被拒。
            # 已用积分由 wb_keyquota 从 usage.jsonl 增量合计。
            _credit_hit, _credit_used, _credit_limit = app.key_credit_exhausted(
                self.key_entry, self._key_id())
            if _credit_hit:
                key_name = (self.key_entry or {}).get("name") or self._key_id() or "当前 Key"
                message = ("Credit quota exhausted for API key '%s' (%.2f of %g credits used); "
                           "raise the limit for this key in the panel to continue"
                           % (key_name, _credit_used, _credit_limit))
                app.record_error(payload.get("model") or "unknown", 403, message,
                             stream=payload.get("stream"), key=self._key_id())
                if is_messages_route:
                    return self._anthropic_error(403, message, "permission_error")
                return self._error(403, message, "permission_error")
        if not is_account_route and not is_media_route and not is_audio_route:
            if self._maybe_web_model(payload, is_messages_route):
                return
        if is_account_route:
            return self._handle_accounts(path, payload)
        if is_audio_route:
            return self._handle_audio_post(path, payload)
        # 去水印与嵌入都在模型别名之前分流：它们的 `model` 字段是上游真实 id
        # （嵌入是 bge-m3），套 chat 的别名表只会把它改成一个 chat 模型名。
        if is_watermark_route:
            return self._handle_watermark_post(payload)
        if is_embeddings_route:
            return self._handle_embeddings_post(payload)
        if is_media_route:
            return self._handle_media_post(path, payload)
        # Operator aliases and unified names are client-facing. Remember the
        # original before either rewrite so key restrictions and reply echoing
        # can accept the name the client actually sent.
        try:
            self._client_model = str(payload.get("model") or "")
        except Exception:
            self._client_model = ""
        self._claude_alias = ""
        try:
            aliases = wb_settings.effective_model_aliases(app.ACCOUNTS_DIR)
        except Exception:
            aliases = {}
        app._apply_model_aliases(payload, aliases)
        app._apply_background_model_alias(payload)
        # Claude Desktop 只能填 claude-* 形式的模型 ID，上游一个都不认：先按前缀
        # 表解析成真实 id（回程仍回显真实 id）。推理档位在路由解析最终模型后归一化。
        app._apply_claude_model_alias(self, payload)
        # 日 token 限量（单位 M，0/缺省 = 不限）。放在并发槽位之前判断：
        # 已经被限的 key 不该先排队等 WB_CHAT_SLOT_WAIT 秒再被拒。
        # 用量来自 _daily_usage 的 keytokens 视图（默认 15s 缓存）。
        _daily_limit_m = 0
        try:
            _daily_limit_m = int((self.key_entry or {}).get("daily_token_limit") or 0)
        except (TypeError, ValueError):
            _daily_limit_m = 0
        if _daily_limit_m > 0:
            _quota_hit = False
            try:
                _stats = app.daily_usage_stats()
                if _stats is not None:
                    _used = int((_stats.get("keytokens") or {}).get(self._key_id(), 0) or 0)
                    if _used >= _daily_limit_m * 1000000:
                        _quota_hit = True
            except Exception as _qexc:
                app.log("daily quota check failed: %s" % (_qexc,))
            if _quota_hit:
                key_name = (self.key_entry or {}).get("name") or self._key_id() or "当前 Key"
                message = ("Daily token quota exhausted for API key '%s' "
                           "(%d M per day used); it resets at local midnight"
                           % (key_name, _daily_limit_m))
                app.record_error(payload.get("model") or "unknown", 403, message,
                             stream=payload.get("stream"), key=self._key_id())
                if is_messages_route:
                    return self._anthropic_error(403, message, "permission_error")
                return self._error(403, message, "permission_error")
        # Check per-key concurrency limit (#359)
        cancelled = getattr(self, "_native_cancelled", None)
        key_ok, cur_key_conc, max_key_conc = (app._acquire_key_slot(self.key_entry, cancelled)
                                               if cancelled is not None else app._acquire_key_slot(self.key_entry))
        if not key_ok:
            key_name = (self.key_entry or {}).get("name") or self._key_id() or "当前 Key"
            message = ("Rate limit reached: API key '%s' reached its concurrency limit (%d in flight); retry shortly"
                       % (key_name, max_key_conc))
            app.record_error(payload.get("model") or "unknown", 429, message,
                         stream=payload.get("stream"), key=self._key_id())
            # 什么时候能好说不了——取决于在飞的那个请求还要跑多久；但「过一小
            # 会儿再来」是确定的。给一个短窗口，别让客户端拿默认退避硬等。
            reset_at = time.time() + 2
            if is_messages_route:
                return self._anthropic_error(429, message, "rate_limit_error",
                                             reset_at=reset_at)
            return self._error(429, message, "rate_limit_error",
                               reset_at=reset_at)

        try:
            if is_messages_route:
                if path.endswith("/count_tokens"):
                    return self._handle_messages_count_tokens(payload)
                if not app._wait_inference_slot(app._chat_slots, cancelled):
                    message = ("gateway is at its concurrent chat limit "
                               "(%d in flight); retry shortly" % app.MAX_CONCURRENT_CHAT)
                    app.record_error(payload.get("model") or "unknown", 429, message,
                                 stream=payload.get("stream"), key=self._key_id())
                    return self._anthropic_rate_limited(
                        app.RateLimited(None, message, wait=5, message=message,
                                    reset_at=time.time() + 5, error_code="pool_busy"))
                app._live_usage.chat_delta(1)
                try:
                    return self._handle_messages(payload)
                finally:
                    if not getattr(self, "_native_held", False):
                        app._live_usage.chat_delta(-1)
                        app._chat_slots.release()
            # Both OpenAI-shaped routes below can hold a thread for up to 600s.
            # Take a slot for the duration; release it in finally so every early
            # return (including client disconnects) gives the slot back.
            if not app._wait_inference_slot(app._chat_slots, cancelled):
                message = ("gateway is at its concurrent chat limit "
                           "(%d in flight); retry shortly" % app.MAX_CONCURRENT_CHAT)
                app.record_error(payload.get("model") or "unknown", 429, message,
                             stream=payload.get("stream"), key=self._key_id())
                return self._rate_limited(
                    app.RateLimited(None, message, wait=5, message=message,
                                reset_at=time.time() + 5, error_code="pool_busy"))
            app._live_usage.chat_delta(1)
            try:
                return self._dispatch_chat_post(path, payload)
            finally:
                if not getattr(self, "_native_held", False):
                    app._live_usage.chat_delta(-1)
                    app._chat_slots.release()
        finally:
            if not getattr(self, "_native_held", False):
                app._release_key_slot(self.key_entry)

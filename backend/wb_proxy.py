#!/usr/bin/env python3
"""WorkBuddy (workbuddy.ai) -> OpenAI-compatible reverse proxy.
Reuses the credentials the WorkBuddy desktop app already stored on this machine
(%%LOCALAPPDATA%%\\CodeBuddyExtension\\Data\\Public\\auth\\*.info), so no separate
login is needed. Exposes:
    GET  /v1/models
    GET  /v1/balance-summary
    POST /v1/chat/completions     (stream=true and stream=false)
    GET  /health
Only the Python standard library is required.
    python3 wb_proxy.py                    # bind 127.0.0.1:8788
    python3 wb_proxy.py --port 9000
    python3 wb_proxy.py --api-key sk-local # require a bearer token
Launchers: start-wb-proxy.bat / start-wb-proxy-lan.bat on Windows,
start-wb-proxy.command (or ./start-wb-proxy.sh) on macOS/Linux.
"""
# Reload reuses the module dictionary. Clear the marker before doing any work.
_GATEWAY_MODULE_READY = False
import argparse
import base64
import bisect
import calendar
import copy
import errno
import gzip
import hashlib
import hmac
import heapq
import http.client
import io
import shutil
import ipaddress
from collections import OrderedDict, deque
from datetime import date, timedelta
import re
import atexit
import json
import math
import os
import wb_ledger
import queue
import random
import secrets
# Upstream chat calls may hold a handler thread for up to 600s, and every
# request gets its own thread, so an unbounded pool lets a handful of slow
# clients pin hundreds of threads and the memory behind them. Bound the number
# of chat/responses requests in flight; dashboard and management calls are not
# affected. Excess callers wait briefly, then get a 429 instead of queueing
# forever.
#
# The ceiling is a fixed 32 by default, which has nothing to do with how many
# accounts the pool holds: a 200-account gateway and a 5-account gateway share
# it. Set WB_MAX_CONCURRENT_CHAT=auto to size it from the pool instead - one
# slot per ready account, never below 32. The panel may override these defaults.
_CHAT_SLOTS_ENV = os.environ.get("WB_MAX_CONCURRENT_CHAT", "32").strip().lower()
CHAT_SLOTS_AUTO = _CHAT_SLOTS_ENV in ("auto", "pool", "dynamic")
CHAT_SLOTS_FLOOR = 32
try:
    MAX_CONCURRENT_CHAT = CHAT_SLOTS_FLOOR if CHAT_SLOTS_AUTO else int(_CHAT_SLOTS_ENV)
except ValueError:
    MAX_CONCURRENT_CHAT = CHAT_SLOTS_FLOOR
import threading
try:
    CHAT_SLOT_WAIT_SECONDS = float(os.environ.get("WB_CHAT_SLOT_WAIT", 30))
    if not 0 <= CHAT_SLOT_WAIT_SECONDS <= threading.TIMEOUT_MAX:
        CHAT_SLOT_WAIT_SECONDS = 30.0
except ValueError:
    CHAT_SLOT_WAIT_SECONDS = 30.0
CHAT_ENV_LIMIT = max(1, MAX_CONCURRENT_CHAT)
CHAT_ENV_WAIT = CHAT_SLOT_WAIT_SECONDS
import socket
import sys
if __name__ == "__main__":
    # `python -m wb_proxy` / `python wb_proxy.py` execute this file as `__main__`,
    # never under `sys.modules["wb_proxy"]`. Aliasing it up front ensures every
    # helper module resolves the live running module instead of loading a second
    # empty copy with POOL=None. Guarding on `__dict__ is globals()` also stops
    # external plain-dict `exec` wrappers from binding `wb_proxy` to a stub.
    _main_mod = sys.modules.get(__name__)
    if _main_mod is not None and getattr(_main_mod, "__dict__", None) is globals():
        sys.modules.setdefault("wb_proxy", _main_mod)
import time
import urllib.error
import urllib.request
import uuid
import wb_accounts
import wb_go_outbound
import wb_activity
import wb_audio
import wb_atrest
import wb_catalog
import wb_client_aliases
import wb_codearts
import wb_raccoon
import wb_realm_fallback
import wb_egress
import wb_ipintel
import wb_logstore
import wb_media
import wb_media_client
import wb_media_tasks
import wb_pool_media
import wb_pool_scope
import wb_pool_text
import wb_embeddings
import wb_mcp
import wb_watermark
import wb_pricing
import wb_usage_io
import wb_usage_sqlite

import wb_keyquota
from wb_usage_board import UsageBoard
import wb_board_rollups
import wb_settings
import wb_image_format
import wb_webprompts
import wb_tiers
import wb_upstream_pool
import wb_urnetwork
import wb_webtools
import wb_identity
import wb_model_fallback
import wb_stats_alias
import wb_prompt
import wb_rescue
import wb_modelsdev
import wb_probes
import wb_updates
import wb_update_request
import wb_time
import wb_external_api
import wb_data_backup
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import wb_management_accounts
import wb_management_agents
import wb_management_network
import wb_management_panel
import wb_management_providers
import wb_management_settings
import wb_management_tasks
import wb_management_usage
IS_WINDOWS = os.name == "nt"

# The public module owns the mutable process state. Re-export the original
# callables explicitly so imports and patches use the same namespace as CLI
# execution. Each domain owns its initialization and accesses live state
# through the runtime passed below. No handler imports the launcher.
from wb_gateway_utils import (
    configure_timezone, server_deployment_form, agents_client_allowed, enrich_agent_models, launcher_hint,
    port_owner_hint, restart_hint, detect_model_realm, exclusive_realm, install_console_close_handler,
    initialize as _init_gateway_utils,
)
from wb_classic_media import (
    MediaRateLimited, _as_text, _mcp_error_text, _mcp_task_id, acquire_media_slot, release_media_slot,
    media_inflight, media_rate_allow, _media_day_key, media_key_spend, media_key_spend_add,
    media_key_spend_allow, media_reserve, media_budget_ok, learn_video_seconds, learned_video_seconds,
    media_prices_path, media_image_prices_path, _ensure_prices_dir, learn_image_price, media_image_price,
    media_image_cost_hint, load_media_prices, _save_media_prices_locked, learn_media_price, _price_key,
    media_price_per_second, backfill_media_prices, media_cost_hint, media_task_finished,
    media_account_by_uid, resolve_reference_uploads, _pick_media_account_for, _media_realm_for_key,
    media_tasks, submit_queued_video_task, read_catalog_dump, initialize as _init_classic_media,
)
from wb_classic_aliases import (
    intl_model_alias_enabled, intl_model_alias, apply_intl_model_alias, _apply_deepseek_flash_target,
    _apply_background_model_alias, _apply_model_aliases, client_facing_model, claude_alias_table,
    effort_alias_table, _supported_efforts, _apply_claude_model_alias, _normalize_effort_in_body,
    _normalize_client_effort, initialize as _init_classic_aliases,
)
from wb_http_access import (
    BodyTooLarge, BadJSON, cors_origin_allowed, _LiveUsage, resize_chat_slots, _prune_login_attempts,
    parse_trusted_proxies, peer_is_trusted, _proxy_header_ip, _is_verified_internal_request,
    _hybrid_client_ip, login_rate_limit_key, client_ip_of, invalidate_ip_blacklist_cache,
    _ip_blacklist_networks, ip_is_blacklisted, is_ip_blacklist_exempt, configured_keys, auth_required,
    identify_key, key_label, initialize as _init_http_access,
)
from wb_usage_events import (
    _empty_stats, normalize_usage_cache_aliases, _extract_usage, row_realm, row_matches_realm, realm_scope,
    _local_midnight, _local_hour_start, _epoch_or_none, range_window, range_query, _usage_board_window,
    row_outcome, _best_cached_tokens, record_usage, key_credit_exhausted, record_upstream_usage,
    _after_usage_commit, _persist_usage, upstream_failure_response, record_error,
    apply_credit_to_account, initialize as _init_usage_events,
)
from wb_usage_performance import (
    _pct, _perf_block, _stats_settings, _stats_scan, _pricing_aliases, _pricing_estimate,
    _pricing_stats_key, _perf_stats_scope, perf_stats, perf_stats_etag, _perf_stats_uncached,
    _perf_new_bucket, _perf_new_agg, _perf_put, _perf_apply, _perf_at_token, _perf_line_entry,
    _perf_drop_oldest, _perf_push, _perf_pop_last, _perf_fold, _perf_payload, _log_complete_frontier,
    _perf_rebuild, _perf_trim_states, _perf_stats_incremental, _daily_state_copy, _scan_daily_usage,
    daily_usage_stats, daily_tokens_by_account, usage_today_by_account, seconds_until_local_midnight, apply_daily_token_limit,
    apply_daily_credit_limit, apply_reserve_credits, apply_model_daily_token_limit, apply_daily_guards,
    initialize as _init_usage_performance,
)
from wb_usage_remaining import (
    _pair_buffer, _pair_append, _pair_repair, _pair_trim, _range_sum, _range_sum_open, _merge_event,
    _drop_events, _window_sample, _cap_anchor, _cap_anchors, _cap_window_start, _remaining_activity_floor,
    _save_account_caps, note_limit_event, _fold_remaining, _remaining_refresh, _budget_means,
    _estimate_budget_entry_ok, _estimate_day_keys, _estimate_daily_stamp, _estimate_daily_read,
    _estimate_daily_write, _estimate_daily_view, _estimate_daily_sync, _remaining_archive_due,
    _remaining_archive_day, _remaining_archive_segments, _remaining_budgets, _remaining_sample_rows,
    _remaining_payload, _remaining_payload_locked, remaining_usage, remaining_usage_etag,
    _remaining_schedule_weight, remaining_priority_enabled, affinity_stable_key_enabled,
    remaining_schedule_weights, credits_is_free, model_id_is_free, free_models_by_realm,
    free_model_candidates, initialize as _init_usage_remaining,
)
from wb_usage_snapshots import (
    _usage_snapshot_scope, usage_snapshot, usage_snapshot_etag, _fold_cost, _open_usage_or_file,
    _usage_log_key, _log_offset_holds, _log_tail_signature, _log_resume_ok, _pricing_inputs,
    _pricing_unchanged, _pricing_record_new, _pricing_record_ok, _copy_pricing_record, _timeline_at_value,
    _timeline_row_at, _pricing_timeline_digest, _priced_note, _pricing_record_close,
    _pricing_used_unchanged, _realm_inputs, _account_files_key, _account_realm_map,
    _realm_fold_reproducible, _scan_usage_from, _read_usage_rows, _copy_usage_bucket, _copy_usage_snapshot,
    _row_memo_env_cap, _row_memo_at, _row_memo_tz_changed, _row_day_memo_clear, _cost_entry,
    _cost_from_memo, _row_cost, _row_cost_remember, _fold_usage_snapshot, _scan_batch_is_probe,
    _pruned_stamp_token, _usage_snap_state_advance, _usage_snap_state_cold, _fold_snapshot_state,
    _usage_snap_state_ready, initialize as _init_usage_snapshots,
)
from wb_usage_series import (
    _usage_alltime_snapshot, _scan_usage_snapshot_window, _usage_snapshot_window_from_days,
    _usage_snapshot_window_from_hours, _usage_day_window_parts, _usage_snapshot_window,
    _usage_snapshot_uncached, _tail_lines, _usage_timeseries_scope, usage_timeseries, usage_timeseries_etag,
    _line_outside_window, _line_outside_window_bytes, _usage_timeseries_scan, _usage_timeseries_uncached,
    count_usage_rows, _count_usage_line, _count_usage_scan, _count_usage_rows_uncached, initialize as
    _init_usage_series,
)
from wb_usage_recent import (
    _recent_index_enabled, _recent_index_min_bytes, _recent_index_min_seconds, _recent_index_stamp,
    _recent_index_realm_map_json, _recent_index_realm_name, _recent_index_realm_ok, _recent_index_blank,
    _recent_index_restart, _recent_index_add_realm, _recent_index_dirty, _recent_index_fold_line,
    _recent_index_extend, _recent_index_payload, _recent_index_write, _recent_index_parse,
    _recent_index_adopt, _recent_index_maybe_write, _recent_index_snapshot, _recent_index_resume_ok,
    _recent_index_ready, _recent_index_total, _recent_index_page, _recent_index_read, _recent_backward_page,
    _recent_scan_filtered, recent_filter_match, _recent_reply_stamp, _recent_cached_entry,
    _versioned_recent_reply, recent_usage, initialize as _init_usage_recent,
)
from wb_management_pool import (
    _pool_views_ready, _ensure_pools, _bind_pools, _install_web_gateway, _pool_representative, pinned_ref,
    pinned_account, _credits_sweep_gap_seconds, _credits_sweep_begin, _credits_sweep_end, _credits_sweep,
    realm_state_file, _realm_selectable, realm_options, reconcile_codearts_realm, reconcile_raccoon_realm,
    load_persisted_realm, save_persisted_realm, import_desktop_accounts, desktop_credential_scan,
    account_views, _finite_number, credit_balance_summary, _parse_stamp_epoch, _grant_status,
    _grant_actions, _grant_action, credit_grants, invalidate_tasks_cache, task_progress_counts,
    record_task_progress, task_progress_entry, task_progress_path, load_task_progress, save_task_progress,
    growth_snapshot, credits_remain_of, checkin_today_of, _both, _proxy_port_range, probe_proxy_exit,
    egress_exit, probe_proxy_intel, discover_proxy_slots, slot_label, proxy_slots_view, _is_subbridge_slot,
    reconcile_subbridge_slots, probe_subbridge_listeners, initialize as _init_management_pool,
)
from wb_usage_analytics import (
    usage_by_account, usage_by_account_etag, _fold_usage_by_account, _usage_by_account_buckets,
    _usage_by_account_uncached, _analytics_scope, compute_usage_analytics, usage_analytics_etag,
    _new_analytics_stat, _new_analytics_model_stat, _model_credit_sample_tokens,
    _advance_model_credit_buckets, model_credit_trend, KEY_MODEL_TOP_N, _ANALYTICS_WINDOW,
    _new_analytics_maps, _analytics_row_values, _feed_analytics, _bump_analytics_models,
    _fold_usage_analytics, _analytics_all_time, _analytics_state_advance, _analytics_state_cold,
    _fold_analytics_state, _analytics_state_ready, _analytics_window_from_days,
    _analytics_window_from_hours, _analytics_window, _scan_usage_analytics_window, _copy_analytics_models,
    _copy_analytics_all_time, _merge_analytics_halves, _add_analytics_stat, initialize as
    _init_usage_analytics,
)
from wb_usage_windows import (
    _usage_keep_setting, _usage_day_keep_days, _usage_hour_keep_days, _usage_day_buckets_enabled,
    _usage_hour_keep_hours, _local_day_key, _day_key_start, _window_day_key, _hour_window_key,
    _window_hour_aligned, _closed_window_hit_record, _closed_window_edge_ok, _window_day_key_safe,
    _window_hour_key_safe, _new_window_snapshot_bucket, _day_snapshot_bucket, _day_analytics_bucket,
    _new_analytics_hour_bucket, _analytics_hour_bucket, _day_series_bucket, _usage_day_bucket,
    _prune_day_buckets, _days_cover, _usage_hour_bucket, _prune_hour_buckets, _hours_cover,
    _hours_floor_on_adopt, _add_usage_bucket, _add_usage_snapshot, _add_analytics_models,
    _add_analytics_window_maps, _copy_analytics_window_maps, _scan_usage_snapshot_window_days,
    _scan_usage_snapshot_window_hours, _scan_usage_analytics_window_days,
    _scan_usage_analytics_window_hours, _new_series_bucket, _feed_series_bucket, _series_credit_entry,
    _series_credit_push, _series_minute_key, _fold_usage_series_minute, _prune_series_minutes,
    _fold_usage_series, _usage_series_state_ready, _series_output_bucket, _series_minute_grid_ok,
    _series_window_day_key, _series_closed_cut_ok, _series_slice_minutes, _series_payload, _series_slice,
    _top_models, initialize as _init_usage_windows,
)
from wb_usage_archive import (
    _build_key_rows, _enrich_accounts_from_pool, _finalize_analytics_stat,
    _compute_usage_analytics_uncached, _finish_analytics, _archive_rollup_context, _archive_rollup_states,
    _archive_rollup_valid, _get_archive_rollup, _merge_rollup_price, _add_series_totals, _merge_rollup_days,
    _merge_archive_rollup, _apply_archive_rollup, _warm_usage_board, _PrunedUsageAggregator,
    _invalidate_usage_after_prune, prune_usage_history, _maintain_usage_archive, _board_series, _board_heat,
    _board_previous, _native_board, _build_usage_board, _preview_usage_today, _start_usage_board, initialize
    as _init_usage_archive,
)
from wb_usage_cache import (
    _usage_cache_enabled, _usage_cache_path, _usage_cache_kind_path, _usage_cache_min_bytes,
    _usage_cache_min_seconds, _usage_cache_retry_min_seconds, _usage_cache_schedule_retry,
    _usage_cache_mark_reason, _usage_cache_clear_retry, _usage_cache_note_skip,
    _usage_cache_requeue_if_needed, _usage_cache_retry_loop, _usage_cache_forget, _usage_cache_kind_entries,
    _usage_cache_read_kind, _usage_cache_report_lag, _usage_cache_read_legacy_kind,
    _usage_cache_read_legacy_file, _object_digest, _realm_inputs_key, _usage_cache_number, _usage_cache_int,
    _usage_cache_counts_ok, _usage_cache_bucket_ok, _usage_cache_snapshot_bucket_ok,
    _usage_cache_snapshot_ok, _usage_cache_stat_ok, _usage_cache_model_stat_ok, _usage_cache_models_ok,
    _usage_cache_analytics_window_ok, _usage_cache_analytics_hours_ok, _usage_cache_analytics_day_ok,
    _usage_cache_analytics_ok, _usage_cache_buckets_ok, _usage_cache_remaining_ok, _usage_cache_day_key_ok,
    _usage_cache_days_ok, _usage_cache_series_bucket_ok, _usage_cache_series_minutes_ok,
    _usage_cache_minutes_state, _usage_cache_credits_ok, _usage_cache_hits_ok, _usage_cache_take,
    _usage_cache_position_ok, _usage_cache_fingerprints_ok, _usage_cache_note_adopted,
    _usage_cache_adopt_snapshot, _usage_cache_adopt_by_account, _usage_cache_adopt_remaining,
    _usage_cache_adopt_analytics, _usage_cache_adopt_series, _usage_cache_days_copy, _copy_series_day,
    _copy_snapshot_day, _usage_cache_minutes_copy, _usage_cache_snapshot_entry,
    _usage_cache_by_account_entry, _usage_cache_remaining_entry, _usage_cache_analytics_entry,
    _usage_cache_series_entry, _lock_if_free, _usage_cache_collect_kind, _usage_cache_write_kind,
    _usage_cache_signature_pending, _usage_cache_maybe_save, initialize as _init_usage_cache,
)
from wb_management_storage import (
    _panel_upstream_config, _panel_device_token_status, _init_usage_index, _decide_usage_upgrade, initialize
    as _init_management_storage,
)
from wb_classic_affinity import (
    current_account, _representative_text_scope, representative_account, quota_scan_interval_hours,
    quota_scan_snapshot, affinity_route, derive_affinity_key, _affinity_digest, affinity_prefix_key,
    _msgstat_text, msgstat_affinity_key, prebind_prefix_second_turn, prompt_fingerprint, initialize as
    _init_classic_affinity,
)
from wb_gateway_logging import (
    _mask_phone, _mask_text, _redact_account_names, _log_db_active, add_log_entry, _log_writer_loop,
    _ensure_log_writer, _stop_log_writer, flush_log_channel, log, get_logs, clear_logs,
    apply_log_db_settings, initialize as _init_gateway_logging,
)
from wb_classic_catalog import (
    is_chat_model, merge_reasoning, merge_catalog, note_bundled_reasoning, catalog_meta,
    models_available_for, fetch_models, alias_model_entries, advertise_unified_models,
    resolve_unified_model_in_payload, _fp_with_unified, model_entry, read_product_config_models,
    _read_product_config_dir, remote_config_headers, _agent_model_lists, parse_remote_catalog,
    snapshot_credits, curate_remote_catalog, fetch_remote_product_config, refresh_catalog,
    note_remote_catalog, catalog_daily_due, catalog_daily_pass, catalog_daily_loop, start_catalog_daily,
    product_config_path, catalog_cache_path, persist_remote_catalog, _ingest_catalog_payload,
    read_cached_remote_catalog, _catalog_remote_enabled, read_archived_remote_catalog, curated_live_sources,
    fetch_endpoint_models, initialize as _init_classic_catalog,
)
from wb_classic_content import (
    strip_data_prefix, clean_chunk, clean_chunk_dict, _strip_empty_fc, clean_responses_frame, normalize_roles,
    has_fingerprint, _looks_like_billing_line, _billing_payload_is_metadata,
    sanitize_billing_metadata_prefix, sanitize_message_text, sanitize_text, sanitize_content,
    preserve_request_contract_enabled, sanitize_tools, sanitize_tool_calls, sanitize_messages,
    _empty_content, _merge_reasoning_content, _merge_assistant_content, merge_adjacent_tool_calls,
    strip_replay_boundaries, reorder_early_tool_results, repack_tool_result_blocks,
    cleanup_orphan_tool_calls, is_truncated_arguments, drop_truncated_tool_calls,
    backfill_reasoning_content, mirror_upstream_reasoning, _fill_empty_text_parts, _sniffed_parts,
    guard_empty_text_parts, initialize as _init_classic_content,
)
from wb_classic_tools import (
    normalize_tool_choice, _normalize_schema_pattern, _coerce_schema_number, _coerce_schema_bool,
    _harden_schema_keywords, _deep_normalize_schema, _normalize_tool_parameters, normalize_tools,
    _schema_contains_ref, _inline_kimi_schema_node, inline_kimi_tool_schemas, normalize_stop,
    parse_dsml_tool_calls, _normalize_dsml_bars, _strip_spans, parse_leaked_tool_calls,
    repair_leaked_tool_calls, could_be_leaked_call, _split_at_call_close, _first_call_candidate,
    LeakedToolCallStreamFilter, chat_chunk, chat_text_chunk, chat_tool_call_chunks, chat_finish_chunk,
    chat_usage_chunk, chat_stream_error_frame, responses_stream_error_frame,
    translate_max_completion_tokens, initialize as _init_classic_tools,
)
from wb_classic_prompt import (
    is_model_banned, turn_metadata_fields, is_compaction_request, background_request_reason,
    client_effort_of, upstream_effort_of, background_request_message, banned_model_message,
    _inference_kwargs, key_open_kwargs, key_model_message, prompt_mode_config, apply_prompt_mode,
    min_output_budget_enabled, ensure_min_output_budget, is_starved_completion, build_starved_retry_body,
    build_upstream_body, encode_upstream_body, model_catalog_meta, model_reasoning_meta,
    model_default_max_output_tokens, model_default_effort, _thinking_off_value, _fallback_effort,
    map_reasoning_effort, default_reasoning_effort_mode, model_fixed_effort, ensure_explicit_effort,
    prompt_cache_key_enabled, inject_prompt_cache_key, initialize as _init_classic_prompt,
)
from wb_classic_limits import (
    PinnedAccountError, ContentRejected, RateLimited, gateway_hint, account_slot_acquire,
    account_slot_release, bind_account_slot_to_response, account_inflight_snapshot,
    schedule_500_token_refresh, note_rate_limited, rate_limited_summary, auto_switch_product_enabled,
    _switch_count, _try_switch_product, reset_switch_counter, retry_after_seconds, realm_model_throttled,
    _network_error_details, is_transient, upstream_error_code, http_error_detail, read_http_error,
    dump_11_128_mode, is_channel_rejection, _dump_sha12, _dump_url, _dump_text_meta, _dump_message_shape,
    _dump_tool_names, _dump_fingerprint_hits, _dump_safe_headers, _dump_request_id,
    _dump_response_request_id, _dump_outbound_body, _dump_filename_part, _dump_write_bytes,
    _dump_write_json, maybe_dump_11_128, model_scoped_errors_penalize_account, looks_like_local_network,
    LocalNetworkError, exc_detail, credential_scope_phrase, rate_limit_code, rate_limit_is_soft_shape,
    rate_limit_is_cap, rate_limit_is_credit_exhausted, rate_limit_is_account_level, _env_number,
    reset_restriction_state, restriction_hold_remaining, all_restriction_holds, clamp_restriction_holds,
    note_account_restriction, restriction_hold_message, _persist_restriction, restriction_is_account_level,
    _unescape_body, parse_rate_limit_reset, rate_limit_reset_at, _usable_reset_epoch, _iso_utc,
    rate_limit_headers, rate_limit_reset_note, upstream_timeouts, _apply_stream_idle_timeout,
    schedule_window_probe, _fallback_model_catalog, initialize as _init_classic_limits,
)
from wb_classic_upstream import (
    open_upstream, realm_fallback_enabled, realm_fallback_target, open_upstream_with_fallback,
    pool_unavailable_detail, expiring_priority_snapshot, pool_readiness, key_readiness, initialize as
    _init_classic_upstream,
)
from wb_classic_probe import (
    _is_public_addr, probe_local_network, probe_account, initialize as _init_classic_probe,
)
from wb_classic_sse import (
    extract_session_key, estimate_tokens, SSE_READ_BLOCK, StreamRequestError, _sse_error_fields,
    _sse_error_status, iter_sse_lines, SSE_HEARTBEAT_SECONDS, SSEHeartbeat, aggregate_stream,
    local_ip_addresses, initialize as _init_classic_sse,
)
from wb_classic_response_input import (
    _new_id, _flatten_content, _append_visible_reasoning, _reasoning_group_target, find_namespace_tool,
    _is_custom_tool, custom_tool_names, _downgrade_custom_tool, expand_namespace_tools,
    resolve_namespaced_name, stamp_namespace, apply_namespace_to_calls, additional_tools_from_input,
    _tools_for_chat, _unwrap_custom_input, local_web_tools_enabled, web_tools_active, sum_usage,
    build_citations, follow_up_with_tool_results, internal_calls_from_chat, tool_name_of,
    _has_compaction_trigger, _encode_compaction_summary, _decode_compaction_summary,
    _responses_input_to_messages, _looks_like_compaction_prompt, responses_to_chat, initialize as
    _init_classic_response_input,
)
from wb_classic_messages import (
    anthropic_error_type, anthropic_error_obj, anthropic_sse_frame, _anthropic_text, _anthropic_json_text,
    _anthropic_parse_tool_input, _anthropic_content_to_text, _anthropic_block_text,
    _anthropic_tool_result_content, _anthropic_image_part, _anthropic_document_text, _anthropic_system_text,
    _anthropic_tool_choice, anthropic_tools_to_chat, anthropic_effort_from_messages,
    _anthropic_blocks_to_messages, messages_to_chat, _anthropic_usage, _anthropic_message_id,
    _anthropic_stop_reason, chat_to_messages, _anthropic_estimate_chat_tokens, _parse_gemini_path,
    _web_blocks_from_call, _execute_web_tool, _web_meta_frames, stream_messages_events, initialize as
    _init_classic_messages,
)
from wb_classic_response_output import (
    _responses_usage, chat_to_response, reasoning_only_response, stream_responses_events, initialize as
    _init_classic_response_output,
)
from wb_http_cache import (
    _accepts_gzip, _dashboard_gzip_cached, _dashboard_gzip, _gzip_bytes, _if_none_match_hit, _cache_etag,
    _anthropic_messages_enabled, _wait_inference_slot, _acquire_key_slot, _release_key_slot,
    _NoSelfRedirect, initialize as _init_http_cache,
)
from wb_gateway_cli import (
    _parse_cli_args, _SilentListener, _probe_health, _probe_running_instance, _report_first_run,
    _log_startup_summary, _usage_warmup_enabled, _run_usage_warmup, _start_usage_warmup, initialize as
    _init_gateway_cli,
)
from wb_http_core import (
    MAX_PAYLOAD_BYTES, HttpTransport, initialize as _init_http_core,
)
from wb_management_http import (
    ManagementRoutes, initialize as _init_management_http,
)
from wb_http_auth import (
    RequestAuth, initialize as _init_http_auth,
)
from wb_http_dispatch import (
    GatewayDispatch, initialize as _init_http_dispatch,
)
from wb_classic_web import (
    WebRoutes, initialize as _init_classic_web,
)
from wb_http_models import (
    ModelRoutes, filter_models_by_selection, initialize as _init_http_models,
)
from wb_classic_mcp import (
    McpRoutes, initialize as _init_classic_mcp,
)
from wb_classic_audio import (
    AudioEmbeddingRoutes, initialize as _init_classic_audio,
)
from wb_classic_media_http import (
    MediaRoutes, initialize as _init_classic_media_http,
)
from wb_classic_responses_http import (
    ResponsesRoutes, initialize as _init_classic_responses_http,
)
from wb_classic_messages_http import (
    MessagesRoutes, initialize as _init_classic_messages_http,
)
from wb_classic_chat import (
    ChatRoutes, initialize as _init_classic_chat,
)
from wb_classic_providers import (
    ProviderRoutes, initialize as _init_classic_providers,
)


class Handler(
        HttpTransport, ManagementRoutes, RequestAuth, GatewayDispatch, WebRoutes, ModelRoutes,
        McpRoutes, AudioEmbeddingRoutes, MediaRoutes, ResponsesRoutes, MessagesRoutes, ChatRoutes,
        ProviderRoutes, BaseHTTPRequestHandler):
    """Shared HTTP transport with distinct management and classic protocol routes."""
    server_version = "wb-proxy/2.8.5"


def agents_module():
    """按需 import wb_agents；用不到它的部署连模块都不载入。"""
    global _AGENTS_MODULE
    if _AGENTS_MODULE is None:
        import wb_agents
        _AGENTS_MODULE = wb_agents
    return _AGENTS_MODULE


def runtime_settings_view():
    """Current panel-visible settings (never returns passwords or secrets)."""
    key = API_KEY or ""
    if len(key) > 8:
        masked = key[:4] + "*" * 6 + key[-4:]
    else:
        masked = "*" * len(key)
    keys = []
    for entry in configured_keys():
        raw = entry.get("key") or ""
        keys.append({
            "id": entry.get("id") or "",
            "name": entry.get("name") or "",
            "realm": entry.get("realm") or "",
            "models": list(entry.get("models") or []),
            "accounts": list(entry.get("accounts") or []),
            # daily_token_limit 只存不显会让面板把日限量画成 0，用户以为没设过，
            # 再保存一次就把真实值写回 0（与 #592 同类的坑）。
            "daily_token_limit": int(entry.get("daily_token_limit") or 0),
            # credit_limit 同理：累计积分额度（0 = 不限）。顺带回一个已用量，
            # 面板才能显示「已用 / 上限」，否则每次都画成 0 让人以为没设过。
            "credit_limit": float(entry.get("credit_limit") or 0),
            "credit_used": round(wb_keyquota.used(USAGE_DIR, entry.get("id") or ""), 2),
            # concurrency_limit 上游只存不显：面板读不到就显示 0，用户以为没设过，
            # 再保存一次又把真实值写回 0。
            "concurrency_limit": int(entry.get("concurrency_limit") or 0),
            "enabled": entry.get("enabled", True) is not False,
            "masked": (raw[:4] + "*" * 6 + raw[-4:]) if len(raw) > 8 else "*" * len(raw),
            "source": entry.get("source") or "panel",
            "created_at": entry.get("created_at") or "",
        })
    # Deleted keys are read-only history: the secret is gone, so the panel can
    # only list them (name and dates) and must not offer a copy button.
    deleted_keys = []
    for entry in wb_settings.api_keys(ACCOUNTS_DIR, include_deleted=True):
        if not entry.get("deleted_at"):
            continue
        deleted_keys.append({
            "id": entry.get("id") or "",
            "name": entry.get("name") or "",
            "realm": entry.get("realm") or "",
            "created_at": entry.get("created_at") or "",
            "deleted_at": entry.get("deleted_at") or "",
        })
    return {
        "panel_password_is_default": wb_settings.panel_password_is_default(ACCOUNTS_DIR),
        "api_key_set": bool(key),
        "api_key_set_by_panel": API_KEY_FILE_SET,
        "api_key_masked": masked,
        "auth_required": auth_required(),
        "api_keys": keys,
        "deleted_api_keys": deleted_keys,
        **wb_management_settings.panel_options(_management_runtime),
        "version": "2.8.5",
    }


def running_version():
    """The version this process reports, e.g. "1.6.19".

    tests/_test_release_engineering.py pins the two version literals and asserts
    they agree, so the update checker reads the running one from the handler
    instead of becoming a third copy that could drift away from both.
    """
    return Handler.server_version.split("/", 1)[-1]


def main():
    managed = os.environ.get("WB_GO_PARENT") == "1"
    if managed:
        # Reserve the pipe for the single authenticated worker-ready announcement.
        sys.stdout = sys.stderr
    args = _parse_cli_args()
    if managed and (os.environ.get("WB_RESIDENT_WORKER") != "1"
                    or os.environ.get("WB_GATEWAY_DEEP") != "1"
                    or args.gateway_engine != "go" or not args.accounts_dir or not args.usage_dir
                    or args.probe_only):
        raise SystemExit("invalid managed panel launch")
    _apply_cli_overrides(args)
    if args.probe_only:
        # 启动脚本先在本机窗口里跑一次这个检查再拉起了。静默模式下服务进程是
        # pythonw，stdout/stderr 全指向空设备，"已有一个反代在运行、所以什么都不
        # 用起"这句决定用户永远看不到，双击只表现为"启动失败"。
        # 退出码就是给 cmd.exe 的判断条件：0 = 已有实例（或端口被别的服务占着，
        # 那条错误由 _probe_running_instance 自己打印），3 = 端口是空的，可以起。
        raise SystemExit(0 if _probe_running_instance(args) else 3)
    if os.environ.get("WB_RESIDENT_WORKER") != "1" and _probe_running_instance(args):
        return
    api_key_generated = _bootstrap_runtime(args)
    try:
        wb_image_format.set_logger(
            lambda event: log("image format: %s" % json.dumps(event, ensure_ascii=False),
                              tag="media"))
    except Exception:
        pass
    if not managed and _report_first_run(args):
        return
    if not managed:
        _log_startup_summary(args, api_key_generated)
    _serve_forever(args)


def _apply_cli_overrides(args):
    global USAGE_DIR, USAGE_LOG, LIMIT_EVENTS_FILE, ESTIMATE_DAILY_FILE, \
        RECENT_INDEX_FILE
    # LAN mode binds every interface. The key is generated below, once
    # ACCOUNTS_DIR is resolved, so it can be persisted and reused.
    if args.lan and args.host == "127.0.0.1":
        args.host = "0.0.0.0"
    if args.user_agent:
        wb_accounts.USER_AGENT = args.user_agent.strip()
        log("user-agent : %s (override)" % wb_accounts.USER_AGENT)
    if args.usage_dir:
        USAGE_DIR = os.path.abspath(args.usage_dir)
        USAGE_LOG = os.path.join(USAGE_DIR, "usage.jsonl")
        # 事件日志（remaining 预算样本的来源）必须跟着 --usage-dir 走：这个
        # 常量在 import 时按默认目录算过，漏掉它真机上会一直写 ENOENT
        # （2026-10-10 实测 /usr/lib/workbuddy2api/usage/limit-events.jsonl）。
        LIMIT_EVENTS_FILE = os.path.join(USAGE_DIR, "limit-events.jsonl")
        # 按天归档的估算数据同理（少了它，跨天归档会一直写默认目录/ENOENT）。
        ESTIMATE_DAILY_FILE = os.path.join(USAGE_DIR, "estimate-daily.json")
        # recent 的行偏移索引同理（漏掉它，换目录后索引写到旧目录，
        # 新目录每次冷启动都要重扫一遍日志）。
        RECENT_INDEX_FILE = os.path.join(USAGE_DIR, "usage-recent-index.json")
    # 账号活动历史与用量日志同目录，并且要在任何后台线程起来之前定下来：调度器
    # 的第一轮巡检不能落在 --usage-dir 生效之前，否则记录会写进默认目录。
    wb_activity.set_data_dir(USAGE_DIR)


CREDIT_AUTO_SYNC = None


def _bootstrap_runtime(args):
    global POOL, ACCOUNTS_DIR, API_KEY, SYSTEM_PROMPT
    global API_KEY_FILE_SET, SCHEDULER, LOG_STORE
    managed = os.environ.get("WB_GO_PARENT") == "1"
    api_key_generated = False
    API_KEY = args.api_key
    SYSTEM_PROMPT = args.system_prompt
    if args.accounts_dir:
        ACCOUNTS_DIR = os.path.abspath(args.accounts_dir)
    # A restarted resident worker shares a ledger already opened by Go.
    restore_phase = None
    if os.environ.get("WB_RESIDENT_WORKER") != "1":
        restore_phase = wb_data_backup.apply_pending(wb_data_backup.roots(ACCOUNTS_DIR, USAGE_DIR))
    if restore_phase == "restored":
        log("data backup restore applied", tag="settings")
    elif restore_phase == "failed":
        log("data backup restore failed; original data retained", level="WARN", tag="settings")
    # 日志落库（默认关闭）：在账号池之前初始化，好让「池加载失败」这类最需要
    # 事后留档的启动日志也能进库。关闭时这里只造一个 enabled=False 的空壳，
    # 不建文件、不改日志路径。
    _init_usage_index()
    LOG_STORE = wb_logstore.LogStore(os.path.join(USAGE_DIR, "logs.sqlite3"))
    apply_log_db_settings()
    # 统计时区（默认关闭）：在账号池与任何一行日志之前定下来，免得启动头几
    # 条日志与后续行落在两个时区里。关着的时候 wb_time 全是直通，行为与上游
    # 完全一致。
    configure_timezone()
    settings_err = wb_settings.settings_load_error(ACCOUNTS_DIR)
    if settings_err:
        log(
            "ERROR: settings.json 解析失败 (%s)，已保留损坏备份于 %s；修复前将拒绝写入覆盖与默认密码回退"
            % (settings_err["error"], settings_err["backup"] or settings_err["path"]),
            level="ERROR",
            tag="settings",
        )
    # LAN mode must not ship a known key: the gateway spends the account's own
    # upstream quota, so a guessable default lets anyone on the network drain
    # it. Generate one on first use, persist it, and reuse it afterwards.
    if args.lan and not API_KEY and not managed:
        try:
            API_KEY, api_key_generated = wb_settings.ensure_launcher_key(ACCOUNTS_DIR)
        except wb_settings.SettingsCorrupt as exc:
            log(
                "ERROR: %s；本次启动改用仅内存临时密钥" % exc,
                level="ERROR",
                tag="settings",
            )
            API_KEY = "wb-" + secrets.token_urlsafe(24)
            api_key_generated = True
    # A key saved from the panel wins over an auto-generated LAN key so a
    # change made in the browser survives a restart of the .bat file. An
    # explicit --api-key on the command line still takes precedence.
    global API_KEY_FILE_SET
    saved_key, key_from_panel = wb_settings.api_key_override(ACCOUNTS_DIR)
    if key_from_panel and not args.api_key:
        API_KEY = saved_key
        API_KEY_FILE_SET = True
    crypto_ok, crypto_reason = wb_settings.check_pbkdf2_available()
    if not crypto_ok:
        log("WARN: Python 解释器缺少 hashlib.pbkdf2_hmac 支持 (%s)" % crypto_reason)
        log("WARN: 若使用 Windows 便携版 Python，请检查系统安全策略（如 Smart App Control）是否拦截了 DLLs/_hashlib.pyd")
        if not wb_settings.panel_password_is_default(ACCOUNTS_DIR):
            log("WARN: 已检测到非默认面板密码，当前环境下将无法登录面板！")
    if args.panel_password:
        try:
            wb_settings.set_panel_password(ACCOUNTS_DIR, args.panel_password)
            log("panel      : password set from --panel-password")
        except (wb_settings.PanelPasswordCryptoError, wb_settings.SettingsCorrupt) as exc:
            log("panel      : failed to set password from --panel-password: %s" % exc)
            raise SystemExit("Cannot start: the requested panel password could not be set.") from exc
    elif wb_settings.panel_password_is_default(ACCOUNTS_DIR):
        log("panel      : password is still the default 'admin' - change it in the panel")
    # 实测单价账本：读回来才能让"付得起吗"用真实价格判断，而不是每次都从
    # 26 积分/秒的上界起算。
    if wb_ledger.store(USAGE_LOG):
        USAGE_DB.keep_open()
        if not managed:
            USAGE_DB.bind_media(wb_media_tasks.default_out_dir())
    load_media_prices()
    if not managed:
        backfill_media_prices()
    POOL = wb_accounts.AccountPool(ACCOUNTS_DIR, log=log)
    POOL.load()
    POOL.apply_proxy_slots()
    _bind_pools()
    apply_reserve_credits()
    import wb_chat_scheduling
    wb_chat_scheduling.initialize(_management_runtime)
    apply_daily_guards()
    load_persisted_realm()
    global SCHEDULER
    from wb_scheduler import Scheduler
    SCHEDULER = Scheduler(POOL)
    if not managed:
        SCHEDULER.start()
    # 目录兜底：每天至少从上游 API 取一次（活跃使用的部署里 300s 缓存早就
    # 刷得更新，这个线程只兜长时间没人访问 / 一直吃缓存文件或内置快照）。
    if not managed:
        start_catalog_daily()
    global PRICING
    # The policy table and its timeline live beside the usage log, so one
    # volume carries both and the request references resolve locally.
    wb_pricing.set_data_dir(USAGE_DIR)
    # The panel's pricing switches (master switch, variant inheritance) live in
    # settings.json; point the pricing side at the same file the panel writes.
    wb_pricing.set_settings_dir(ACCOUNTS_DIR)
    # The refresher always exists so /pricing can report its state; with the
    # master switch off its loop simply parks without fetching.
    PRICING = wb_pricing.PriceRefresher(
        wb_settings.pricing_refresh_minutes(ACCOUNTS_DIR))
    if not managed:
        PRICING.start()
    # Credit balances back the expiring-credits dispatch preference, and only
    # the sign-in / daily-activity tasks used to refresh them. The refresher
    # keeps them current in the background so no request pays for a lookup.
    global CREDITS_REFRESHER
    CREDITS_REFRESHER = wb_accounts.CreditsRefresher(POOL)
    global CREDIT_AUTO_SYNC
    import wb_credit_sync
    CREDIT_AUTO_SYNC = wb_credit_sync.CreditAutoSync(sys.modules[__name__])
    if not managed:
        CREDITS_REFRESHER.start()
        CREDIT_AUTO_SYNC.start()
    global UPDATES
    # Release discovery only: the checker asks GitHub what the newest stable
    # release is and reports it. It never downloads, replaces or restarts
    # anything, and with the daily switch off (the default) it sends nothing.
    UPDATES = wb_updates.UpdateChecker(
        current_version=running_version(),
        settings_dir=ACCOUNTS_DIR,
        log=lambda msg: add_log_entry("[更新] %s" % msg, tag="update"),
    )
    if not managed:
        UPDATES.start()
    ensure_urnetwork()
    if not managed and URNETWORK is not None:
        URNETWORK.start()
    return api_key_generated


URNETWORK = None


def _on_urnetwork_slot_change(saved_slots):
    if POOL is not None:
        POOL.apply_proxy_slots(saved_slots)


def ensure_urnetwork():
    global URNETWORK
    if URNETWORK is None:
        URNETWORK = wb_urnetwork.URnetworkManager(
            accounts_dir=ACCOUNTS_DIR,
            on_slot_change=_on_urnetwork_slot_change,
            log=lambda msg: add_log_entry(msg, tag="urnetwork"),
        )
    return URNETWORK


class GatewayServer(ThreadingHTTPServer):
    """主服务的 HTTP 服务类：只为把 listen backlog 从 stdlib 默认的 5 提到 128。

    backlog=5 在突发并发下（面板打开一页就是 ~7 个并发请求，多标签更糟）会让
    内核来不及 accept 的 SYN 被丢弃、客户端按 1s 粒度重传，表现为一部分请求整整
    慢 1 秒（路由器实测：64 并发突发 43/64 卡 >=1s、最长 2.8s；backlog=128 后
    0/64、最长 0.18s）。listen() 在 TCPServer.__init__ 里就被调用，所以必须是
    类属性——实例化之后再改就晚了。
    """
    request_queue_size = 128
    _background = None

    def service_actions(self):
        # The private listener starts before Peer.attach authenticates Go. Wait
        # for Manager.attach before allowing even the first pricing lookup.
        if (getattr(self, "managed_panel", False) and self._background is None
                and _GATEWAY_MANAGER is not None and _GATEWAY_MANAGER.listener is self
                and _GATEWAY_MANAGER.state == "running" and _HYBRID_CONTROL is not None
                and _HYBRID_CONTROL.managed_panel):
            self._background = tuple(job for job in (SCHEDULER, CREDITS_REFRESHER, PRICING, CREDIT_AUTO_SYNC, URNETWORK)
                                     if job is not None)
            try:
                for job in self._background:
                    job.start()
            except Exception:
                self._stop_background()
                raise

    def _stop_background(self):
        jobs = self._background
        self._background = None
        if not jobs:
            return
        for job in jobs:
            job.stop()
        # The parent grants a short grace period. Signal all jobs first so
        # an in-progress network call cannot prevent the other loops exiting.
        deadline = time.monotonic() + 2
        for job in jobs:
            if job.is_alive():
                job.join(max(0, deadline - time.monotonic()))

    def server_close(self):
        try:
            self._stop_background()
        finally:
            super().server_close()


def _serve_forever(args):
    global _GATEWAY_MANAGER
    import wb_gateway_manager
    # Keep the handler referenced for the process lifetime: SetConsoleCtrlHandler
    # stores a raw pointer, so a collected callback would crash on close.
    _ctrl_handler = install_console_close_handler()
    _GATEWAY_MANAGER = wb_gateway_manager.Manager(sys.modules[__name__], args)
    try:
        return _GATEWAY_MANAGER.serve()
    finally:
        _GATEWAY_MANAGER = None


def _stop_wizard_writers():
    """Quiesce auxiliary writers before the launcher takes the data directories."""
    jobs = [job for job in (SCHEDULER, CREDITS_REFRESHER, CREDIT_AUTO_SYNC, PRICING, UPDATES, URNETWORK)
            if job is not None]
    for job in jobs:
        job.stop()
    deadline = time.monotonic() + 2
    for job in jobs:
        if job.is_alive():
            job.join(max(0, deadline - time.monotonic()))
    if LOG_STORE is not None:
        LOG_STORE.close()
    _stop_log_writer()


def _serve_forever_python(args):
    global USAGE_BOARD, USAGE_DB, _USAGE_UPGRADE_BYTES
    try:
        server = GatewayServer((args.host, args.port), Handler)
    except OSError as exc:
        # Port stolen between the probe above and this bind, or held by
        # something that does not answer /health: report it in plain words
        # instead of dumping a raw socketserver traceback.
        print()
        print(f"  [ERROR] failed to listen on {args.host}:{args.port} - {exc}")
        print("          the port is reserved or held by another program;")
        print("          wb-proxy did NOT start.")
        print()
        print("  Fix: stop the program holding the port, or pick another port:")
        print("          %s" % port_owner_hint(args.port))
        print("          %s" % launcher_hint(args.port + 1))
        print()
        raise SystemExit(1)
    # Only claim the address once the socket really exists, so a failed bind
    # never prints a "listening" line that contradicts the error below.
    # Report the state the request path actually enforces: the panel can turn
    # key checking on after startup, so reading API_KEY alone printed "off"
    # while every /v1 call was still being rejected with 401.
    if auth_required():
        _panel_keys = [k for k in configured_keys() if k.get("enabled")]
        _key_state = ("on (%d key(s) from the panel)" % len(_panel_keys)) if _panel_keys else "on (--api-key)"
    else:
        _key_state = "off"
    log(f"listening  : http://{args.host}:{args.port}/v1  (api key: {_key_state})")
    log(f"dashboard  : http://{args.host}:{args.port}/")
    # PID 1 must explicitly handle docker stop while the Python listener owns
    # the public socket. Restore the previous handler before switching to Go.
    import signal
    import wb_workers
    wb_workers.configure(wb_settings.load(ACCOUNTS_DIR).get("python_workers", "auto"))
    old_term = None
    if os.name == "posix" and threading.current_thread() is threading.main_thread():
        old_term = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        if USAGE_BOARD is None:
            USAGE_BOARD = _start_usage_board()
            _start_usage_warmup()
        if _GATEWAY_MANAGER is not None:
            _GATEWAY_MANAGER.attach(server)
        server.serve_forever()
    except KeyboardInterrupt:
        if _GATEWAY_MANAGER is not None:
            _GATEWAY_MANAGER.await_exit()
        log("bye")
    finally:
        wb_workers.stop()
        if old_term is not None:
            signal.signal(signal.SIGTERM, old_term)
        if _GATEWAY_MANAGER is None:
            import wb_gateway_supervisor
            wb_gateway_supervisor._close_storage(sys.modules[__name__])
        if getattr(_GATEWAY_MANAGER, "wizard_ready", False) is True:
            # Do not suppress a failed close and then exec the converter.
            server.server_close()
            _stop_wizard_writers()
        else:
            if URNETWORK is not None:
                try:
                    URNETWORK.stop()
                except Exception:
                    pass
            try:
                server.server_close()
            except Exception:
                pass


_management_runtime = sys.modules[__name__]
_init_gateway_utils(_management_runtime)
_init_classic_media(_management_runtime)
_init_classic_aliases(_management_runtime)
_init_http_access(_management_runtime)
_init_usage_events(_management_runtime)
_init_usage_performance(_management_runtime)
_init_usage_remaining(_management_runtime)
_init_usage_snapshots(_management_runtime)
_init_usage_series(_management_runtime)
_init_usage_recent(_management_runtime)
_init_management_pool(_management_runtime)
_init_usage_analytics(_management_runtime)
_init_usage_windows(_management_runtime)
_init_usage_archive(_management_runtime)
_init_usage_cache(_management_runtime)
_init_management_storage(_management_runtime)
_init_classic_affinity(_management_runtime)
_init_gateway_logging(_management_runtime)
_init_classic_catalog(_management_runtime)
_init_classic_content(_management_runtime)
_init_classic_tools(_management_runtime)
_init_classic_prompt(_management_runtime)
_init_classic_limits(_management_runtime)
_init_classic_upstream(_management_runtime)
_init_classic_probe(_management_runtime)
_init_classic_sse(_management_runtime)
_init_classic_response_input(_management_runtime)
_init_classic_messages(_management_runtime)
_init_classic_response_output(_management_runtime)
_init_http_cache(_management_runtime)
_init_gateway_cli(_management_runtime)
_init_http_core(_management_runtime)
_init_management_http(_management_runtime)
_init_http_auth(_management_runtime)
_init_http_dispatch(_management_runtime)
_init_classic_web(_management_runtime)
_init_http_models(_management_runtime)
_init_classic_mcp(_management_runtime)
_init_classic_audio(_management_runtime)
_init_classic_media_http(_management_runtime)
_init_classic_responses_http(_management_runtime)
_init_classic_messages_http(_management_runtime)
_init_classic_chat(_management_runtime)
_init_classic_providers(_management_runtime)

# The canonical alias is registered early; the helpers can use it only now.
_GATEWAY_MODULE_READY = True


if __name__ == "__main__":
    # pythonw (GUI subsystem) starts with sys.stdout/sys.stderr == None; any
    # print/log would raise. Redirect to /dev/null so the process runs headless
    # with no console window (nothing in the taskbar), while the in-memory log
    # buffer the panel "运行日志" page reads stays fully intact.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    try:
        # Keep console output readable regardless of the active code page.
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    main()

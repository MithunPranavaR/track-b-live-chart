"""Shared Global Backend Caching Layer for the NSE Swing Engine (Parts D, E, F, G).

Architecture:
  React Frontend Shared Query Cache
    -> FastAPI Response Cache, ETag / If-None-Match (304), Single-Flight Request Coalescing
    -> Shared Redis backend (when REDIS_URL is configured and reachable)
       with automatic safe bounded LRU+TTL in-process fallback
    -> PostgreSQL 16 (authoritative permanent source of truth)

Safety & Correctness Guarantees:
  - Strict dimension-aware & version-aware keys (scan_id, session, symbol, intel_version,
    config_hash, filters, sort, pagination, research_run, user_scope).
  - Private user/workspace data ALWAYS includes `user_scope` (never shared across users).
  - Stop-loss & live intraday quote monitoring ALWAYS bypasses cache (`Cache-Control: no-store`,
    `X-Cache: BYPASS`).
  - Dependency-aware selective invalidation preserves immutable historical scans, stock insight
    reports, historical research snapshots, and completed backtests.
  - Per-key single-flight locks prevent cache stampedes under concurrent load.
  - Strictly bounded memory (LRU + byte budget) with live stats & Redis-outage fallback.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from app import config

logger = logging.getLogger("market_lab.nse_swing.cache")

CACHE_SCHEMA_VERSION = "v1"


@dataclass(frozen=True)
class CachePolicy:
    name: str
    ttl_seconds: int
    swr_seconds: int = 30
    immutable: bool = False
    user_scoped: bool = False
    bypass: bool = False


CACHE_POLICIES: dict[str, CachePolicy] = {
    # Reference & Freshness
    "reference_universe": CachePolicy("reference_universe", ttl_seconds=3600, swr_seconds=600),
    "freshness": CachePolicy("freshness", ttl_seconds=15, swr_seconds=10),
    # Tab 1: Daily Dashboard
    "dashboard_summary": CachePolicy("dashboard_summary", ttl_seconds=45, swr_seconds=30),
    "scan_history": CachePolicy("scan_history", ttl_seconds=60, swr_seconds=30),
    # Immutable Historical Artifacts
    "scan_immutable": CachePolicy("scan_immutable", ttl_seconds=86400, swr_seconds=3600, immutable=True),
    "stock_insight_immutable": CachePolicy("stock_insight_immutable", ttl_seconds=86400, swr_seconds=3600, immutable=True),
    "backtest_immutable": CachePolicy("backtest_immutable", ttl_seconds=86400, swr_seconds=3600, immutable=True),
    "research_snapshot_immutable": CachePolicy("research_snapshot_immutable", ttl_seconds=86400, swr_seconds=3600, immutable=True),
    # Tab 2: Screener (Phase 2-3)
    "screening_latest": CachePolicy("screening_latest", ttl_seconds=45, swr_seconds=30),
    "screening_run": CachePolicy("screening_run", ttl_seconds=3600, swr_seconds=300, immutable=True),
    "screening_results": CachePolicy("screening_results", ttl_seconds=60, swr_seconds=30),
    "screening_static": CachePolicy("screening_static", ttl_seconds=3600, swr_seconds=600),
    # Tab 3: Catalysts & News (Phase 4)
    "research_latest": CachePolicy("research_latest", ttl_seconds=120, swr_seconds=60),
    "research_news": CachePolicy("research_news", ttl_seconds=180, swr_seconds=60),
    "research_sources": CachePolicy("research_sources", ttl_seconds=90, swr_seconds=30),
    # Tab 4 & 8: Paper Trading & Cleared Trade Plans
    "paper_plans": CachePolicy("paper_plans", ttl_seconds=20, swr_seconds=10),
    "paper_portfolio": CachePolicy("paper_portfolio", ttl_seconds=15, swr_seconds=10),
    # Tab 5: System & Audit (Phase 6 /api/v1)
    "system_health": CachePolicy("system_health", ttl_seconds=25, swr_seconds=15),
    "system_data_health": CachePolicy("system_data_health", ttl_seconds=45, swr_seconds=20),
    "system_scans": CachePolicy("system_scans", ttl_seconds=45, swr_seconds=20),
    "system_config": CachePolicy("system_config", ttl_seconds=300, swr_seconds=60),
    # Tab 6: All-Stock Ledger (501 stocks)
    "ledger_page": CachePolicy("ledger_page", ttl_seconds=60, swr_seconds=30),
    "ledger_page_historical": CachePolicy("ledger_page_historical", ttl_seconds=3600, swr_seconds=600, immutable=True),
    # Tab 7: Exclusions & Rejection Funnel
    "rejections_page": CachePolicy("rejections_page", ttl_seconds=60, swr_seconds=30),
    "rejection_funnel": CachePolicy("rejection_funnel", ttl_seconds=60, swr_seconds=30),
    "rejection_funnel_historical": CachePolicy("rejection_funnel_historical", ttl_seconds=3600, swr_seconds=600, immutable=True),
    # Tab 9: Data & Universe / Ops
    "ingestion_health": CachePolicy("ingestion_health", ttl_seconds=30, swr_seconds=15),
    "ingestion_runs": CachePolicy("ingestion_runs", ttl_seconds=30, swr_seconds=15),
    "data_quality": CachePolicy("data_quality", ttl_seconds=45, swr_seconds=20),
    # Tab 10: Backtest Lab
    "backtests_list": CachePolicy("backtests_list", ttl_seconds=120, swr_seconds=30),
    # Tab 11: My Swing Workspace (STRICTLY USER-SCOPED)
    "workspace_watchlist": CachePolicy("workspace_watchlist", ttl_seconds=20, swr_seconds=10, user_scoped=True),
    "workspace_portfolio": CachePolicy("workspace_portfolio", ttl_seconds=10, swr_seconds=5, user_scoped=True),
    "workspace_alerts": CachePolicy("workspace_alerts", ttl_seconds=10, swr_seconds=5, user_scoped=True),
    "workspace_action_plan": CachePolicy("workspace_action_plan", ttl_seconds=15, swr_seconds=10, user_scoped=True),
    # Part G: Live Quotes & Stop-Loss Monitoring — NEVER CACHED
    "live_stop_monitor": CachePolicy("live_stop_monitor", ttl_seconds=0, swr_seconds=0, user_scoped=True, bypass=True),
    # Pattern & Event-Response Intelligence (72 Patterns & 412 Events)
    "intel_catalogues": CachePolicy("intel_catalogues", ttl_seconds=3600, swr_seconds=600),
    "intel_coverage": CachePolicy("intel_coverage", ttl_seconds=120, swr_seconds=60),
    "intel_stock_detail": CachePolicy("intel_stock_detail", ttl_seconds=300, swr_seconds=120),
    "intel_event_reactions": CachePolicy("intel_event_reactions", ttl_seconds=300, swr_seconds=120),
}


@dataclass
class CacheEntry:
    key: str
    policy_name: str
    payload_bytes: bytes
    etag: str
    tags: frozenset[str]
    created_at: float
    expires_at: float
    size_bytes: int


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")


def _compute_etag(payload_bytes: bytes) -> str:
    digest = hashlib.sha256(payload_bytes).hexdigest()[:20]
    return f'"nse-{digest}"'


def build_cache_key(policy_name: str, key_parts: dict[str, Any], *, user_scope: str | None = None) -> str:
    """Build a deterministic, collision-free, dimension-aware cache key."""
    norm: dict[str, Any] = {
        "v": CACHE_SCHEMA_VERSION,
        "p": policy_name,
    }
    if user_scope is not None:
        norm["u"] = user_scope
    for k in sorted(key_parts.keys()):
        v = key_parts[k]
        if v is not None and v != "":
            norm[k] = v
    raw = json.dumps(norm, separators=(",", ":"), sort_keys=True, default=str)
    h = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    u_part = f":u={user_scope}" if user_scope else ""
    return f"nse:{CACHE_SCHEMA_VERSION}:{policy_name}{u_part}:{h}"


def resolve_user_scope(request: Request | None) -> str:
    """Derive a stable per-user isolation scope for private Workspace/Portfolio cache entries.

    Never mixes two distinct user identities in the same cache slot.
    """
    if request is None:
        return "local_default"
    for hdr in ("x-user-id", "x-paper-actor", "x-account-id", "x-workspace-user"):
        val = (request.headers.get(hdr) or "").strip()
        if val:
            safe = "".join(ch for ch in val if ch.isalnum() or ch in ("_", "-", ".", "@"))[:64]
            if safe:
                return f"actor_{safe}"
    auth = (request.headers.get("authorization") or "").strip()
    if auth:
        return f"auth_{hashlib.sha256(auth.encode('utf-8')).hexdigest()[:16]}"
    return "local_default"


class InProcessLruTtlBackend:
    """Thread-safe bounded LRU + TTL memory cache with tag index."""

    def __init__(self, *, max_entries: int = 4096, max_bytes: int = 64 * 1024 * 1024) -> None:
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, CacheEntry] = OrderedDict()
        self._tag_index: dict[str, set[str]] = {}
        self._max_entries = max(64, max_entries)
        self._max_bytes = max(1024 * 1024, max_bytes)
        self._bytes_used = 0
        self.evictions = 0

    def get(self, key: str) -> CacheEntry | None:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                self._remove_locked(key)
                return None
            self._entries.move_to_end(key)
            return entry

    def set(self, entry: CacheEntry) -> None:
        with self._lock:
            if entry.key in self._entries:
                self._remove_locked(entry.key)
            if entry.size_bytes > self._max_bytes // 2:
                # Single entry too huge for bounded cache; skip storing rather than thrashing LRU
                return
            while (
                len(self._entries) >= self._max_entries
                or (self._bytes_used + entry.size_bytes) > self._max_bytes
            ) and self._entries:
                oldest_key, _ = self._entries.popitem(last=False)
                self._cleanup_after_pop_locked(oldest_key)
                self.evictions += 1

            self._entries[entry.key] = entry
            self._bytes_used += entry.size_bytes
            for tag in entry.tags:
                self._tag_index.setdefault(tag, set()).add(entry.key)

    def invalidate_tags(self, tags: set[str] | frozenset[str] | list[str]) -> int:
        removed = 0
        with self._lock:
            keys_to_drop: set[str] = set()
            for tag in tags:
                if tag.endswith("*"):
                    prefix = tag[:-1]
                    for t_name in list(self._tag_index.keys()):
                        if t_name.startswith(prefix):
                            keys_to_drop.update(self._tag_index.get(t_name, set()))
                else:
                    keys_to_drop.update(self._tag_index.get(tag, set()))
            for k in keys_to_drop:
                if self._remove_locked(k):
                    removed += 1
        return removed

    def clear(self) -> int:
        with self._lock:
            cnt = len(self._entries)
            self._entries.clear()
            self._tag_index.clear()
            self._bytes_used = 0
            return cnt

    def stats(self) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            expired = [k for k, v in self._entries.items() if v.expires_at <= now]
            for k in expired:
                self._remove_locked(k)
            return {
                "entries": len(self._entries),
                "max_entries": self._max_entries,
                "bytes_used": self._bytes_used,
                "max_bytes": self._max_bytes,
                "active_tags": len(self._tag_index),
                "evictions": self.evictions,
            }

    def _remove_locked(self, key: str) -> bool:
        entry = self._entries.pop(key, None)
        if entry is None:
            return False
        self._bytes_used = max(0, self._bytes_used - entry.size_bytes)
        for tag in entry.tags:
            s = self._tag_index.get(tag)
            if s is not None:
                s.discard(key)
                if not s:
                    self._tag_index.pop(tag, None)
        return True

    def _cleanup_after_pop_locked(self, key: str) -> None:
        # Entry already popped; rebuild byte counter & prune key from tag index safely
        for tag in list(self._tag_index.keys()):
            s = self._tag_index[tag]
            if key in s:
                s.discard(key)
                if not s:
                    self._tag_index.pop(tag, None)
        self._bytes_used = sum(e.size_bytes for e in self._entries.values())


class RedisOptionalBackend:
    """Optional Redis shared backend with automatic fail-safe fallback when unreachable."""

    def __init__(self, redis_url: str) -> None:
        self._url = redis_url.strip()
        self._client: Any | None = None
        self._healthy = False
        self._last_error: str | None = None
        self._next_retry_at = 0.0
        self._lock = threading.Lock()
        if self._url:
            self._try_connect()

    @property
    def configured(self) -> bool:
        return bool(self._url)

    @property
    def healthy(self) -> bool:
        return self._healthy and self._client is not None

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def _try_connect(self) -> bool:
        if not self._url:
            return False
        try:
            import redis  # type: ignore

            cli = redis.Redis.from_url(self._url, socket_connect_timeout=0.5, socket_timeout=0.8)
            cli.ping()
            self._client = cli
            self._healthy = True
            self._last_error = None
            return True
        except Exception as exc:
            self._client = None
            self._healthy = False
            self._last_error = f"{type(exc).__name__}: {exc}"
            self._next_retry_at = time.monotonic() + 30.0
            return False

    def _ensure_ready(self) -> Any | None:
        if not self._url:
            return None
        with self._lock:
            if self._healthy and self._client is not None:
                return self._client
            if time.monotonic() >= self._next_retry_at:
                self._try_connect()
            return self._client if self._healthy else None

    def _mark_unhealthy(self, exc: Exception) -> None:
        with self._lock:
            self._healthy = False
            self._client = None
            self._last_error = f"{type(exc).__name__}: {exc}"
            self._next_retry_at = time.monotonic() + 30.0

    def get(self, key: str) -> tuple[bytes, str, float] | None:
        cli = self._ensure_ready()
        if cli is None:
            return None
        try:
            raw = cli.get(key)
            if not raw:
                return None
            # Format: <etag>\n<created_epoch>\n<json_bytes>
            p1, p2, body = raw.split(b"\n", 2)
            return body, p1.decode("utf-8"), float(p2.decode("utf-8"))
        except Exception as exc:
            self._mark_unhealthy(exc)
            raise

    def set(self, key: str, payload_bytes: bytes, etag: str, ttl_seconds: int, tags: frozenset[str]) -> bool:
        cli = self._ensure_ready()
        if cli is None:
            return False
        try:
            blob = etag.encode("utf-8") + b"\n" + str(time.time()).encode("utf-8") + b"\n" + payload_bytes
            pipe = cli.pipeline(transaction=False)
            pipe.setex(key, max(1, ttl_seconds), blob)
            for tag in tags:
                tkey = f"nse:tag:{tag}"
                pipe.sadd(tkey, key)
                pipe.expire(tkey, max(ttl_seconds + 60, 3600))
            pipe.execute()
            return True
        except Exception as exc:
            self._mark_unhealthy(exc)
            raise

    def invalidate_tags(self, tags: set[str] | frozenset[str] | list[str]) -> int:
        cli = self._ensure_ready()
        if cli is None:
            return 0
        try:
            keys_to_drop: set[bytes] = set()
            tag_keys_to_drop: list[str] = []
            for tag in tags:
                if tag.endswith("*"):
                    for tk in cli.scan_iter(match=f"nse:tag:{tag}"):
                        tk_s = tk.decode("utf-8") if isinstance(tk, bytes) else str(tk)
                        tag_keys_to_drop.append(tk_s)
                        keys_to_drop.update(cli.smembers(tk_s) or set())
                else:
                    tk_s = f"nse:tag:{tag}"
                    tag_keys_to_drop.append(tk_s)
                    keys_to_drop.update(cli.smembers(tk_s) or set())
            if keys_to_drop:
                cli.delete(*list(keys_to_drop))
            if tag_keys_to_drop:
                cli.delete(*tag_keys_to_drop)
            return len(keys_to_drop)
        except Exception as exc:
            self._mark_unhealthy(exc)
            raise


class NseSwingCacheService:
    """Unified shared cache with single-flight coalescing, ETag support & dependency-aware invalidation."""

    def __init__(
        self,
        *,
        redis_url: str | None = None,
        max_entries: int | None = None,
        max_bytes: int | None = None,
    ) -> None:
        eff_redis = redis_url if redis_url is not None else getattr(config, "REDIS_URL", "")
        eff_entries = max_entries or getattr(config, "NSE_SWING_CACHE_MAX_ENTRIES", 4096)
        eff_bytes = max_bytes or (getattr(config, "NSE_SWING_CACHE_MAX_MB", 64) * 1024 * 1024)

        self._memory = InProcessLruTtlBackend(max_entries=eff_entries, max_bytes=eff_bytes)
        self._redis = RedisOptionalBackend(eff_redis or "")
        self._inflight_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self._stats_lock = threading.Lock()
        self._started_at = time.time()
        self._stats: dict[str, int] = {
            "hits": 0,
            "coalesced_hits": 0,
            "misses": 0,
            "bypasses": 0,
            "not_modified_304": 0,
            "invalidations": 0,
            "redis_fallback_count": 0,
        }
        self._per_policy: dict[str, dict[str, int]] = {}

    @property
    def backend_mode(self) -> str:
        if self._redis.configured:
            return "redis+memory_l1" if self._redis.healthy else "memory_fallback"
        return "memory_lru_ttl"

    def _record_stat(self, policy_name: str, field: str, inc: int = 1) -> None:
        with self._stats_lock:
            self._stats[field] = self._stats.get(field, 0) + inc
            pp = self._per_policy.setdefault(policy_name, {"hits": 0, "misses": 0, "bypasses": 0, "not_modified_304": 0})
            if field in pp:
                pp[field] += inc
            elif field == "coalesced_hits":
                pp["hits"] += inc

    def _get_key_lock(self, key: str) -> threading.Lock:
        with self._inflight_guard:
            lk = self._key_locks.get(key)
            if lk is None:
                # Keep lock map bounded
                if len(self._key_locks) > 8192:
                    self._key_locks = {k: v for k, v in self._key_locks.items() if v.locked()}
                lk = threading.Lock()
                self._key_locks[key] = lk
            return lk

    def get_or_compute(
        self,
        policy_name: str,
        key_parts: dict[str, Any],
        loader: Callable[[], Any],
        *,
        tags: list[str] | set[str] | None = None,
        user_scope: str | None = None,
        bypass: bool = False,
        ttl_override: int | None = None,
        should_cache: Callable[[Any], bool] | None = None,
    ) -> tuple[bytes, str, str, int, str]:
        """Return `(payload_bytes, etag, cache_status, age_seconds, cache_key)` with stampede protection."""
        policy = CACHE_POLICIES.get(policy_name, CachePolicy(policy_name, ttl_seconds=30))
        eff_user = user_scope if (policy.user_scoped or user_scope is not None) else None
        cache_key = build_cache_key(policy.name, key_parts, user_scope=eff_user)

        if bypass or policy.bypass or (ttl_override is not None and ttl_override <= 0):
            payload = loader()
            raw = _canonical_json_bytes(payload)
            etag = _compute_etag(raw)
            self._record_stat(policy.name, "bypasses")
            return raw, etag, "BYPASS", 0, cache_key

        # 1. Fast L1 memory check
        entry = self._memory.get(cache_key)
        if entry is not None:
            age = max(0, int(time.monotonic() - entry.created_at))
            self._record_stat(policy.name, "hits")
            return entry.payload_bytes, entry.etag, "HIT", age, cache_key

        # 2. Optional Redis L2 check (with safe fallback)
        if self._redis.configured:
            try:
                r_hit = self._redis.get(cache_key)
                if r_hit is not None:
                    r_bytes, r_etag, r_created = r_hit
                    ttl = ttl_override if ttl_override is not None else policy.ttl_seconds
                    now_m = time.monotonic()
                    self._memory.set(
                        CacheEntry(
                            key=cache_key,
                            policy_name=policy.name,
                            payload_bytes=r_bytes,
                            etag=r_etag,
                            tags=frozenset(tags or ()),
                            created_at=now_m,
                            expires_at=now_m + min(ttl, 30),
                            size_bytes=len(r_bytes),
                        )
                    )
                    age = max(0, int(time.time() - r_created))
                    self._record_stat(policy.name, "hits")
                    return r_bytes, r_etag, "HIT_REDIS", age, cache_key
            except Exception:
                self._record_stat(policy.name, "redis_fallback_count")

        # 3. Single-flight lock to prevent cache stampede on cold key
        key_lock = self._get_key_lock(cache_key)
        with key_lock:
            # Double-check after acquiring lock — another waiter may have just populated it!
            entry2 = self._memory.get(cache_key)
            if entry2 is not None:
                age = max(0, int(time.monotonic() - entry2.created_at))
                self._record_stat(policy.name, "coalesced_hits")
                return entry2.payload_bytes, entry2.etag, "COALESCED_HIT", age, cache_key

            payload = loader()
            raw = _canonical_json_bytes(payload)
            etag = _compute_etag(raw)
            if should_cache is not None and not should_cache(payload):
                self._record_stat(policy.name, "bypasses")
                return raw, etag, "BYPASS", 0, cache_key
            ttl = ttl_override if ttl_override is not None else policy.ttl_seconds
            eff_tags = frozenset(tags or ())
            now_m = time.monotonic()

            self._memory.set(
                CacheEntry(
                    key=cache_key,
                    policy_name=policy.name,
                    payload_bytes=raw,
                    etag=etag,
                    tags=eff_tags,
                    created_at=now_m,
                    expires_at=now_m + max(1, ttl),
                    size_bytes=len(raw),
                )
            )
            if self._redis.configured:
                try:
                    self._redis.set(cache_key, raw, etag, ttl, eff_tags)
                except Exception:
                    self._record_stat(policy.name, "redis_fallback_count")

            self._record_stat(policy.name, "misses")
            return raw, etag, "MISS", 0, cache_key

    def build_http_response(
        self,
        request: Request | None,
        policy_name: str,
        key_parts: dict[str, Any],
        loader: Callable[[], Any],
        *,
        tags: list[str] | set[str] | None = None,
        user_scope: str | None = None,
        bypass: bool = False,
        ttl_override: int | None = None,
        should_cache: Callable[[Any], bool] | None = None,
    ) -> Response:
        """Serve a cached JSON response with ETag / If-None-Match (304) & diagnostic cache headers."""
        policy = CACHE_POLICIES.get(policy_name, CachePolicy(policy_name, ttl_seconds=30))
        eff_scope = user_scope
        if policy.user_scoped and eff_scope is None:
            eff_scope = resolve_user_scope(request)

        # Honor explicit client cache-bypass header (`X-Cache-Bypass: 1` or `Cache-Control: no-cache`)
        force_bypass = bypass or policy.bypass
        if request is not None and not policy.immutable:
            if request.headers.get("x-cache-bypass") in {"1", "true", "yes"}:
                force_bypass = True

        raw, etag, cache_status, age, cache_key = self.get_or_compute(
            policy_name,
            key_parts,
            loader,
            tags=tags,
            user_scope=eff_scope,
            bypass=force_bypass,
            ttl_override=ttl_override,
            should_cache=should_cache,
        )

        if cache_status == "BYPASS" or policy.bypass:
            cache_control = "no-store, no-cache, must-revalidate, max-age=0"
        elif policy.immutable:
            cache_control = f"private, max-age={policy.ttl_seconds}, immutable"
        else:
            eff_ttl = ttl_override if ttl_override is not None else policy.ttl_seconds
            cache_control = f"private, max-age={eff_ttl}, stale-while-revalidate={policy.swr_seconds}"

        headers = {
            "ETag": etag,
            "Cache-Control": cache_control,
            "X-Cache": cache_status,
            "X-Cache-Policy": policy.name,
            "X-Cache-Backend": self.backend_mode,
            "X-Cache-Age": str(age),
            "X-Cache-Key": cache_key,
            "Vary": "Accept-Encoding, X-User-Id, X-Paper-Actor, Authorization" if policy.user_scoped else "Accept-Encoding",
        }

        if request is not None and not policy.bypass:
            inm = (request.headers.get("if-none-match") or "").strip()
            if inm and (inm == etag or inm == f"W/{etag}" or etag in [x.strip() for x in inm.split(",")]):
                self._record_stat(policy.name, "not_modified_304")
                headers["X-Cache"] = f"{cache_status}_304"
                return Response(status_code=304, headers=headers)

        return Response(content=raw, media_type="application/json", headers=headers)

    def invalidate_tags(self, tags: list[str] | set[str]) -> dict[str, Any]:
        tag_set = set(tags)
        mem_dropped = self._memory.invalidate_tags(tag_set)
        redis_dropped = 0
        if self._redis.configured:
            try:
                redis_dropped = self._redis.invalidate_tags(tag_set)
            except Exception:
                self._record_stat("invalidation", "redis_fallback_count")
        total = mem_dropped + redis_dropped
        with self._stats_lock:
            self._stats["invalidations"] += max(1, total) if tag_set else 0
        return {"tags": sorted(tag_set), "memory_evicted": mem_dropped, "redis_evicted": redis_dropped}

    # =========================================================================
    # Dependency-Aware Selective Invalidation Helpers (Part F)
    # =========================================================================

    def invalidate_after_ingestion(self, trade_date: str | None = None) -> dict[str, Any]:
        """Invalidate ONLY latest market-data, freshness, ingestion & universe queries (never historical scans)."""
        tags = ["freshness", "ingestion", "universe", "system_health", "system_data_health"]
        if trade_date:
            tags.append(f"session:{trade_date}")
        return self.invalidate_tags(tags)

    def invalidate_after_scan(self, run_id: str | None = None, trade_date: str | None = None) -> dict[str, Any]:
        """Invalidate ONLY latest-scan dependent summaries (never immutable historical scans or backtests)."""
        tags = [
            "freshness",
            "latest_scan",
            "screening_latest",
            "research_latest",
            "research_sources",
            "paper_trading",
            "system_health",
            "system_scans",
            "system_data_health",
            "workspace_action_plan*",
            "intel_latest",
        ]
        if run_id:
            tags.append(f"scan_latest_alias:{run_id}")
        if trade_date:
            tags.append(f"session:{trade_date}")
        return self.invalidate_tags(tags)

    def invalidate_after_research(self, session_date: str | None = None) -> dict[str, Any]:
        """Invalidate current research, news & source health (never historical immutable research snapshots)."""
        tags = ["research_latest", "research_news", "research_sources", "freshness", "system_data_health"]
        if session_date:
            tags.append(f"research_session:{session_date}")
        return self.invalidate_tags(tags)

    def invalidate_paper_trading(self) -> dict[str, Any]:
        """Invalidate Phase 5 paper plans, positions, and cleared plans only."""
        return self.invalidate_tags(["paper_trading", "latest_scan"])

    def invalidate_backtests(self) -> dict[str, Any]:
        """Invalidate backtest lists only (immutable backtest run detail entries stay cached)."""
        return self.invalidate_tags(["backtests_list"])

    def invalidate_watchlist(self, user_scope: str) -> dict[str, Any]:
        """Invalidate ONLY this user's watchlist & daily action plan (leaves all other 10 tabs untouched)."""
        return self.invalidate_tags([
            f"user:{user_scope}:watchlist",
            f"user:{user_scope}:action_plan",
        ])

    def invalidate_portfolio(self, user_scope: str) -> dict[str, Any]:
        """Invalidate ONLY this user's portfolio, alerts & daily action plan."""
        return self.invalidate_tags([
            f"user:{user_scope}:portfolio",
            f"user:{user_scope}:alerts",
            f"user:{user_scope}:action_plan",
        ])

    def invalidate_alerts(self, user_scope: str) -> dict[str, Any]:
        """Invalidate ONLY this user's alerts & daily action plan."""
        return self.invalidate_tags([
            f"user:{user_scope}:alerts",
            f"user:{user_scope}:action_plan",
        ])

    def clear_all(self) -> dict[str, Any]:
        mem = self._memory.clear()
        return {"memory_cleared": mem}

    def get_stats(self) -> dict[str, Any]:
        mem_stats = self._memory.stats()
        with self._stats_lock:
            st = dict(self._stats)
            per_pol = {k: dict(v) for k, v in self._per_policy.items()}
        total_hits = st["hits"] + st["coalesced_hits"]
        lookups = total_hits + st["misses"]
        hit_ratio = round((total_hits / lookups) * 100.0, 2) if lookups > 0 else 0.0
        return {
            "schema_version": CACHE_SCHEMA_VERSION,
            "backend_mode": self.backend_mode,
            "redis_configured": self._redis.configured,
            "redis_healthy": self._redis.healthy,
            "redis_last_error": self._redis.last_error,
            "uptime_seconds": round(time.time() - self._started_at, 1),
            "hits": st["hits"],
            "coalesced_hits": st["coalesced_hits"],
            "misses": st["misses"],
            "bypasses": st["bypasses"],
            "not_modified_304": st["not_modified_304"],
            "invalidations": st["invalidations"],
            "redis_fallback_count": st["redis_fallback_count"],
            "hit_ratio_pct": hit_ratio,
            "memory": mem_stats,
            "policies": {
                k: {
                    "ttl_seconds": p.ttl_seconds,
                    "swr_seconds": p.swr_seconds,
                    "immutable": p.immutable,
                    "user_scoped": p.user_scoped,
                    "bypass": p.bypass,
                    "metrics": per_pol.get(k, {"hits": 0, "misses": 0, "bypasses": 0, "not_modified_304": 0}),
                }
                for k, p in CACHE_POLICIES.items()
            },
        }


# Global shared cache singleton across FastAPI routers & orchestrators
nse_swing_cache = NseSwingCacheService()

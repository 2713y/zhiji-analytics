"""滑动窗口限流。

优先使用 Redis 有序集合实现跨进程精确滑窗；未配置 Redis 或 Redis 不可达时
自动退化为进程内线程安全滑窗字典（单机演示完全够用）。

超限统一抛 ``BusinessError(429, "RATE_LIMITED")``，由全局异常处理器渲染成
与其余业务错误一致的三键结构 ``{code, message, details}``。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from fastapi import Request

from backend.app.core.cache import Redis, RedisError, analytics_cache
from backend.app.core.config import get_settings
from backend.app.core.errors import BusinessError

WINDOW_SECONDS = 60.0
MAX_TRACKED_IDENTITIES = 4096


class SlidingWindowLimiter:
    """固定窗口 60 秒、最多 ``limit`` 次的内存/Redis 双实现限流器。"""

    def __init__(
        self,
        limit: int,
        *,
        scope: str,
        window_seconds: float = WINDOW_SECONDS,
        prefix: str = "zhiji:v1:ratelimit",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.scope = scope
        self.window_seconds = window_seconds
        self.prefix = prefix
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ 内存实现
    def _allow_in_memory(self, identity: str) -> bool:
        now = self._clock()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits.get(identity)
            if bucket is None:
                bucket = self._hits[identity] = deque()
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            if len(self._hits) > MAX_TRACKED_IDENTITIES:
                for key in [k for k, v in self._hits.items() if not v]:
                    self._hits.pop(key, None)
            return True

    # ------------------------------------------------------------------ Redis 实现
    def _allow_in_redis(self, identity: str) -> bool | None:
        cache = analytics_cache()
        client = cache.client()
        if client is None:
            return None
        key = f"{self.prefix}:{self.scope}:{identity}"
        now = time.time()
        cutoff = now - self.window_seconds
        try:
            pipe = client.pipeline()
            pipe.zremrangebyscore(key, 0, cutoff)
            pipe.zadd(key, {f"{now:.6f}": now})
            pipe.zcard(key)
            pipe.expire(key, int(self.window_seconds) + 1)
            results = pipe.execute()
            count = int(results[2])
        except (RedisError, OSError):
            return None
        return count <= self.limit

    def allow(self, identity: str) -> bool:
        if self.limit <= 0:
            return True
        decision = self._allow_in_redis(identity)
        if decision is None:
            return self._allow_in_memory(identity)
        return decision

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


_LIMITERS: dict[tuple[str, int], SlidingWindowLimiter] = {}
_LIMITERS_LOCK = threading.Lock()


def limiter_for(scope: str, limit: int) -> SlidingWindowLimiter:
    key = (scope, limit)
    limiter = _LIMITERS.get(key)
    if limiter is None:
        with _LIMITERS_LOCK:
            limiter = _LIMITERS.get(key)
            if limiter is None:
                limiter = _LIMITERS[key] = SlidingWindowLimiter(limit, scope=scope)
    return limiter


def reset_limiters() -> None:
    with _LIMITERS_LOCK:
        _LIMITERS.clear()


def client_identity(request: Request) -> str:
    """优先取反向代理透传的真实 IP，其次取直连地址。"""

    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or "unknown"
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


def _enforce(request: Request, *, scope: str, limit: int) -> None:
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    limiter = limiter_for(scope, limit)
    identity = client_identity(request)
    if not limiter.allow(identity):
        raise BusinessError(
            429,
            "RATE_LIMITED",
            "请求过于频繁，请稍后再试",
            {
                "scope": scope,
                "limit": limit,
                "window_seconds": int(WINDOW_SECONDS),
            },
        )


def write_rate_limit(request: Request) -> None:
    _enforce(
        request,
        scope="write",
        limit=get_settings().rate_limit_write_per_min,
    )


def llm_rate_limit(request: Request) -> None:
    _enforce(
        request,
        scope="llm",
        limit=get_settings().rate_limit_llm_per_min,
    )


def rate_limit_snapshot() -> dict[str, Any]:
    cache = analytics_cache()
    return {
        "enabled": get_settings().rate_limit_enabled,
        "write_limit": get_settings().rate_limit_write_per_min,
        "llm_limit": get_settings().rate_limit_llm_per_min,
        "backend": "redis" if cache.client() is not None and Redis is not None else "memory",
        "scopes": sorted({scope for scope, _ in _LIMITERS}),
    }


__all__ = [
    "SlidingWindowLimiter",
    "client_identity",
    "limiter_for",
    "llm_rate_limit",
    "rate_limit_snapshot",
    "reset_limiters",
    "write_rate_limit",
]

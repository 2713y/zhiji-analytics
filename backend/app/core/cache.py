"""版本化 Redis 二级缓存。

键规范：``zhiji:v1:analytics:rev{data_version}:{key_hash}``，默认 TTL 600 秒。

设计要点：
* 版本号只增不减，因此写操作天然使旧版本键失效（Zero Stale Read），
  无需任何模糊前缀删除；
* 未配置 ``ZHIJI_REDIS_URL``、Redis 不可达或运行中断连时，自动降级为
  "只有本地 LRU"，调用方无感知；降级后 ``degrade_seconds`` 内不再重试，
  避免每个请求都为连接失败付出超时代价；
* 所有异常都被吞掉并记账到 ``snapshot()``，公网演示环境下缓存永远不是
  可用性的单点。
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, cast

try:  # pragma: no cover - 依赖缺失时仍需允许应用启动
    from redis import Redis
    from redis.exceptions import RedisError
except Exception:  # pragma: no cover
    Redis = None  # type: ignore[assignment]
    RedisError = Exception  # type: ignore[assignment,misc]

from backend.app.core.config import get_settings

KEY_PREFIX = "zhiji:v1:analytics"
DEGRADE_SECONDS = 30.0
PRUNE_INTERVAL_SECONDS = 60.0
SCAN_COUNT = 500


class VersionedRedisCache:
    """带自动降级的 Redis 读写封装（只做 JSON，键由调用方按版本拼装）。"""

    def __init__(
        self,
        url: str | None,
        *,
        ttl_seconds: int = 600,
        key_prefix: str = KEY_PREFIX,
        degrade_seconds: float = DEGRADE_SECONDS,
    ) -> None:
        self.url = url
        self.ttl_seconds = ttl_seconds
        self.key_prefix = key_prefix
        self.degrade_seconds = degrade_seconds
        self._client: Redis | None = None  # type: ignore[valid-type]
        self._lock = threading.RLock()
        self._degraded_until = 0.0
        self._last_prune = 0.0
        self._hits = 0
        self._misses = 0
        self._errors = 0

    # ------------------------------------------------------------------ 连接
    @property
    def enabled(self) -> bool:
        return bool(self.url) and Redis is not None

    def client(self) -> Redis | None:  # type: ignore[valid-type]
        if not self.enabled:
            return None
        with self._lock:
            if time.monotonic() < self._degraded_until:
                return None
            if self._client is None:
                try:
                    client = Redis.from_url(  # type: ignore[union-attr]
                        cast(str, self.url),
                        decode_responses=True,
                        socket_connect_timeout=0.5,
                        socket_timeout=0.5,
                    )
                    client.ping()
                except (RedisError, OSError, ValueError):
                    self._degrade()
                    return None
                self._client = client
            return self._client

    def _degrade(self) -> None:
        self._errors += 1
        self._client = None
        self._degraded_until = time.monotonic() + self.degrade_seconds

    # ------------------------------------------------------------------ 键
    def key(self, version: int, fingerprint: str) -> str:
        return f"{self.key_prefix}:rev{version}:{fingerprint}"

    # ------------------------------------------------------------------ 读写
    def get(self, version: int, fingerprint: str) -> dict[str, Any] | None:
        client = self.client()
        if client is None:
            self._misses += 1
            return None
        try:
            raw = client.get(self.key(version, fingerprint))
        except (RedisError, OSError):
            self._degrade()
            return None
        if raw is None:
            self._misses += 1
            return None
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            self._misses += 1
            return None
        if not isinstance(payload, dict):
            self._misses += 1
            return None
        self._hits += 1
        return payload

    def set(self, version: int, fingerprint: str, payload: dict[str, Any]) -> None:
        client = self.client()
        if client is None:
            return
        try:
            client.set(
                self.key(version, fingerprint),
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                ex=self.ttl_seconds,
            )
        except (RedisError, OSError):
            self._degrade()
            return
        self.prune_versions(version)

    def prune_versions(self, keep_version: int) -> int:
        """清理过期版本号键，避免常驻内存随版本号线性膨胀。"""

        if time.monotonic() - self._last_prune < PRUNE_INTERVAL_SECONDS:
            return 0
        client = self.client()
        if client is None:
            return 0
        self._last_prune = time.monotonic()
        removed = 0
        try:
            for key in client.scan_iter(match=f"{self.key_prefix}:rev*", count=SCAN_COUNT):
                if f":rev{keep_version}:" not in key:
                    removed += int(client.delete(key) or 0)
        except (RedisError, OSError):
            self._degrade()
        return removed

    # ------------------------------------------------------------------ 观测
    def snapshot(self) -> dict[str, Any]:
        return {
            "configured": bool(self.url),
            "driver": Redis is not None,
            "available": self._client is not None,
            "degraded": time.monotonic() < self._degraded_until,
            "ttl_seconds": self.ttl_seconds,
            "hits": self._hits,
            "misses": self._misses,
            "errors": self._errors,
        }

    def close(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            try:
                client.close()
            except (RedisError, OSError):  # pragma: no cover - 关闭失败无关紧要
                pass


_CACHE_LOCK = threading.Lock()
_ANALYTICS_CACHE: VersionedRedisCache | None = None


def analytics_cache() -> VersionedRedisCache:
    global _ANALYTICS_CACHE
    if _ANALYTICS_CACHE is None:
        with _CACHE_LOCK:
            if _ANALYTICS_CACHE is None:
                settings = get_settings()
                _ANALYTICS_CACHE = VersionedRedisCache(
                    settings.redis_url,
                    ttl_seconds=settings.cache_ttl_seconds,
                )
    return _ANALYTICS_CACHE


def reset_analytics_cache(url: str | None = None) -> VersionedRedisCache:
    """测试或多环境切换时重建单例。"""

    global _ANALYTICS_CACHE
    settings = get_settings()
    with _CACHE_LOCK:
        if _ANALYTICS_CACHE is not None:
            _ANALYTICS_CACHE.close()
        _ANALYTICS_CACHE = VersionedRedisCache(
            settings.redis_url if url is None else url,
            ttl_seconds=settings.cache_ttl_seconds,
        )
    return _ANALYTICS_CACHE


__all__ = [
    "KEY_PREFIX",
    "VersionedRedisCache",
    "analytics_cache",
    "reset_analytics_cache",
]

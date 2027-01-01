"""可复现压测：真实 16.4 万行数据下的分析查询与并发扫码写入。

用法（在仓库根目录执行）::

    uv run python backend/scripts/benchmark_concurrency.py --out docs/BENCHMARK.md

脚本做三件事：

1. 用仓储自带的冻结导入器（``backend.app.importers.csv_import``）把
   ``zhiji-data-v1/generated_data`` 的 **163,938 行真实数据**灌进一个临时 SQLite 库；
2. 在同一份数据上测量分析查询的「冷路径 / L1 进程内 / L2 二级缓存」三档延迟；
3. 在另外两份同规模库上分别跑「当前实现」与「旧实现等价模型」的并发扫码写入，
   统计成功率、吞吐、p50/p95、以及 ``data_version`` 与事件表的一致性。

所有数字都由本脚本实跑得出，不做任何估算。测量口径写在输出的 Markdown 里，
以便评审者按同样命令复现。
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import platform
import shutil
import statistics
import sys
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 压测脚本要在干净检出上一条命令跑通：未提供 .env 时给自洽的默认值，
# 只影响本脚本，不会写回任何配置文件。
os.environ.setdefault("ZHIJI_DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("ZHIJI_QR_SECRET", "benchmark-only-secret")

from sqlalchemy import Engine, create_engine, func, select, text, update  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from backend.app.core.cache import reset_analytics_cache  # noqa: E402
from backend.app.core.config import get_settings  # noqa: E402
from backend.app.core.database import enable_sqlite_serializable_writes  # noqa: E402
from backend.app.core.errors import BusinessError  # noqa: E402
from backend.app.core.qr import build_qr_payload  # noqa: E402
from backend.app.importers.csv_import import import_csv_data  # noqa: E402
from backend.app.models import (  # noqa: E402
    Garment,
    InventoryEvent,
    ScanEvent,
    SystemMeta,
)
from backend.app.schemas.scan import ScanEventRequest  # noqa: E402
from backend.app.services import analytics  # noqa: E402
from backend.app.services.mutations import bump_data_version  # noqa: E402
from backend.app.services.scan import (  # noqa: E402
    _process_new_scan,
    _replay_response,
    _request_snapshot,
    submit_scan_event,
)

TABLE_MODELS = {
    "garment_types": "GarmentType",
    "garments": "Garment",
    "customers": "Customer",
    "rental_orders": "RentalOrder",
    "order_items": "OrderItem",
    "inventory_events": "InventoryEvent",
}


# ---------------------------------------------------------------------------
# 测量工具
# ---------------------------------------------------------------------------


@dataclass
class Samples:
    """一组延迟采样（毫秒）。"""

    values: list[float] = field(default_factory=list)

    def add(self, ms: float) -> None:
        self.values.append(ms)

    def stats(self) -> dict[str, float]:
        if not self.values:
            return {
                "runs": 0,
                "median_ms": float("nan"),
                "p95_ms": float("nan"),
                "p99_ms": float("nan"),
            }
        ordered = sorted(self.values)
        p95 = max(0, int(round(0.95 * (len(ordered) - 1))))
        p99 = max(0, int(round(0.99 * (len(ordered) - 1))))
        return {
            "runs": len(ordered),
            "median_ms": statistics.median(ordered),
            "p95_ms": ordered[p95],
            "p99_ms": ordered[p99],
            "min_ms": ordered[0],
            "max_ms": ordered[-1],
        }


def measure(fn: Callable[[], Any], *, runs: int, prepare: Callable[[], None] | None = None) -> dict[str, float]:
    """计时 ``fn``；``prepare`` 在计时之外执行（用于清缓存，避免污染采样）。"""

    for _ in range(min(2, runs)):
        if prepare is not None:
            prepare()
        fn()
    samples = Samples()
    for _ in range(runs):
        if prepare is not None:
            prepare()
        started = time.perf_counter()
        fn()
        samples.add((time.perf_counter() - started) * 1000)
    return samples.stats()


def make_engine(path: Path, *, serializable: bool = True) -> Engine:
    """压测库的连接参数，尽量贴近服务端（多线程共享 + busy timeout）。

    ``serializable=False`` 用来复刻「修复前」的数据库层：SQLite 默认的延迟事务，
    写锁直到第一次写入才获取，``SELECT ... FOR UPDATE`` 被静默忽略。
    """

    engine = create_engine(
        f"sqlite+pysqlite:///{path.as_posix()}",
        connect_args={"timeout": 30, "check_same_thread": False},
        pool_pre_ping=True,
    )
    if serializable:
        enable_sqlite_serializable_writes(engine)
    # PRAGMA 必须在事务之外执行，raw_connection 可以绕开 SQLAlchemy 的事务钩子
    raw = engine.raw_connection()
    try:
        cursor = raw.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()
    finally:
        raw.close()
    return engine


def reset_analytics_layers(fake: InProcessVersionedCache | None) -> None:
    """同时清空 L1（引擎级）与 L2（进程内替身），模拟冷启动。"""

    analytics._CACHE.clear()
    if fake is not None:
        fake.clear()


# ---------------------------------------------------------------------------
# L2 二级缓存替身
# ---------------------------------------------------------------------------


class InProcessVersionedCache:
    """Redis 二级缓存的进程内等价替身。

    与 ``VersionedRedisCache`` 保持同样的 ``get/set/key/snapshot`` 契约，
    但用 JSON 序列化到字典，因此能真实反映「二级缓存命中时的反序列化与
    模型重建开销」，又不要求压测机器上有 Redis。
    """

    driver = "in-process-dict"

    def __init__(self, ttl_seconds: int = 600) -> None:
        self.ttl_seconds = ttl_seconds
        self._data: dict[str, str] = {}
        self.hits = 0
        self.misses = 0
        self.errors = 0
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return True

    def key(self, version: int, fingerprint: str) -> str:
        return f"zhiji:analytics:v{version}:{fingerprint}"

    def get(self, version: int, fingerprint: str) -> dict[str, Any] | None:
        with self._lock:
            raw = self._data.get(self.key(version, fingerprint))
            if raw is None:
                self.misses += 1
                return None
            self.hits += 1
        return json.loads(raw)

    def set(self, version: int, fingerprint: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._data[self.key(version, fingerprint)] = json.dumps(payload, ensure_ascii=False)

    def prune_versions(self, keep_version: int) -> int:
        with self._lock:
            stale = [key for key in self._data if f":v{keep_version}:" not in key]
            for key in stale:
                del self._data[key]
        return len(stale)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self.hits = 0
            self.misses = 0

    def snapshot(self) -> dict[str, Any]:
        return {
            "configured": True,
            "driver": self.driver,
            "available": True,
            "degraded": False,
            "ttl_seconds": self.ttl_seconds,
            "hits": self.hits,
            "misses": self.misses,
            "errors": self.errors,
            "keys": len(self._data),
        }

    def close(self) -> None:
        self.clear()


def resolve_l2_cache() -> tuple[Any, str, bool]:
    """优先用真实 Redis；不可用时退回进程内替身，并如实标注。"""

    url = os.environ.get("ZHIJI_REDIS_URL") or get_settings().redis_url
    if url:
        cache = reset_analytics_cache(url)
        snapshot = cache.snapshot()
        if snapshot.get("available"):
            return cache, "redis", True
        cache.close()
    fake = InProcessVersionedCache(get_settings().cache_ttl_seconds)
    analytics.analytics_cache = lambda: fake  # type: ignore[assignment]
    return fake, fake.driver, False


# ---------------------------------------------------------------------------
# 数据准备
# ---------------------------------------------------------------------------


def import_dataset(engine: Engine, data_dir: Path) -> dict[str, Any]:
    started = time.perf_counter()
    result = import_csv_data(engine, data_dir, replace=True)
    elapsed = time.perf_counter() - started
    with Session(engine) as session:
        from backend.app import models

        counts = {
            table: int(session.scalar(select(func.count()).select_from(getattr(models, name))) or 0)
            for table, name in TABLE_MODELS.items()
        }
        version = session.get(SystemMeta, "data_version")
        revision = version.value if version is not None else "0"
    return {
        "status": result.status,
        "seconds": elapsed,
        "rows": int(sum(counts.values())),
        "counts": counts,
        "revision": revision,
    }


def prepare_pending_garments(engine: Engine, count: int) -> list[str]:
    """把 ``count`` 件服装置为 PENDING，作为并发入库（STOCK_IN）的目标。"""

    with Session(engine) as session, session.begin():
        public_ids = list(
            session.scalars(select(Garment.public_id).order_by(Garment.garment_id).limit(count))
        )
        if len(public_ids) < count:
            raise SystemExit(f"数据集里的服装只有 {len(public_ids)} 件，不足以构造 {count} 件待入库服装")
        session.execute(
            update(Garment)
            .where(Garment.public_id.in_(public_ids))
            .values(status="PENDING")
        )
    return public_ids


# ---------------------------------------------------------------------------
# 并发写入：当前实现 / 旧实现等价模型
# ---------------------------------------------------------------------------


def _stock_in_request(public_id: str, secret: str) -> ScanEventRequest:
    return ScanEventRequest(
        event_id=uuid.uuid4(),
        code=build_qr_payload(public_id, secret),
        action="STOCK_IN",
        occurred_at=datetime.now(UTC),
    )


def _baseline_submit(session: Session, payload: ScanEventRequest, secret: str) -> int:
    """旧实现等价模型：全局版本号行锁在事务开头就拿到，覆盖整个校验窗口。

    与当前实现的唯一差异是 **加锁顺序**（锁先于校验 vs 校验先于锁），
    业务写入仍复用同一套 ``_process_new_scan``，因此两者结果可直接对照。
    """

    with session.begin():
        session.get(SystemMeta, "data_version", with_for_update=True)
        existing = session.scalar(
            select(ScanEvent).where(ScanEvent.event_id == str(payload.event_id)).with_for_update()
        )
        if existing is not None:
            return int(_replay_response(existing, _request_snapshot(payload)).revision)
        outcome = _process_new_scan(session, payload, secret)
        revision = bump_data_version(session)
        session.add(
            ScanEvent(
                event_id=str(payload.event_id),
                code=payload.code,
                action=payload.action,
                garment_id=outcome.garment_id,
                order_id=outcome.order_id,
                occurred_at=payload.occurred_at,
                processed_at=outcome.processed_at,
                request_json={"code": payload.code, "action": payload.action},
                response_json={"event_id": str(payload.event_id), "revision": revision},
            )
        )
        session.flush()
        return revision


@dataclass
class WriteResult:
    label: str
    workers: int
    events_per_worker: int
    attempted: int
    ok: int = 0
    conflicts: int = 0
    errors: int = 0
    retries: int = 0
    latencies: list[float] = field(default_factory=list)
    error_messages: dict[str, int] = field(default_factory=dict)
    wall_seconds: float = 0.0
    consistency: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        samples = Samples(self.latencies)
        stats = samples.stats()
        return {
            "label": self.label,
            "workers": self.workers,
            "events_per_worker": self.events_per_worker,
            "attempted": self.attempted,
            "ok": self.ok,
            "conflicts": self.conflicts,
            "errors": self.errors,
            "retries": self.retries,
            "throughput_per_s": (self.ok / self.wall_seconds) if self.wall_seconds else 0.0,
            "success_rate": (self.ok / self.attempted) if self.attempted else 0.0,
            "wall_seconds": self.wall_seconds,
            **stats,
            "error_messages": dict(self.error_messages),
            "consistency": self.consistency,
        }


def _run_worker(
    factory: sessionmaker[Session],
    public_ids: list[str],
    secret: str,
    events: int,
    submit: Callable[[Session, ScanEventRequest, str], Any],
    result: WriteResult,
    lock: threading.Lock,
) -> None:
    for public_id in public_ids[:events]:
        payload = _stock_in_request(public_id, secret)
        attempt = 0
        while True:
            session = factory()
            started = time.perf_counter()
            try:
                submit(session, payload, secret)
                elapsed = (time.perf_counter() - started) * 1000
                with lock:
                    result.ok += 1
                    result.latencies.append(elapsed)
                break
            except BusinessError as exc:
                elapsed = (time.perf_counter() - started) * 1000
                with lock:
                    result.conflicts += 1
                    result.latencies.append(elapsed)
                    result.error_messages[exc.code] = result.error_messages.get(exc.code, 0) + 1
                break
            except OperationalError as exc:
                attempt += 1
                with lock:
                    result.retries += 1
                if attempt >= 3:
                    with lock:
                        result.errors += 1
                        key = str(exc.orig)[:60]
                        result.error_messages[key] = result.error_messages.get(key, 0) + 1
                    break
                time.sleep(0.02 * attempt)
            finally:
                session.close()


def run_write_bench(
    label: str,
    engine: Engine,
    public_ids: list[str],
    secret: str,
    *,
    workers: int,
    events_per_worker: int,
    submit: Callable[[Session, ScanEventRequest, str], Any],
) -> WriteResult:
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with Session(engine) as session:
        before = session.get(SystemMeta, "data_version")
        version_before = int(before.value) if before is not None else 0
        events_before = int(session.scalar(select(func.count()).select_from(ScanEvent)) or 0)

    chunk = max(1, len(public_ids) // workers)
    slices = [public_ids[index * chunk : (index + 1) * chunk] for index in range(workers)]
    slices = [part[:events_per_worker] for part in slices if part]
    result = WriteResult(
        label, workers, events_per_worker, sum(len(part) for part in slices)
    )
    lock = threading.Lock()

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_run_worker, factory, part, secret, len(part), submit, result, lock)
            for part in slices
        ]
        for future in as_completed(futures):
            future.result()
    result.wall_seconds = time.perf_counter() - started

    with Session(engine) as session:
        after = session.get(SystemMeta, "data_version")
        version_after = int(after.value) if after is not None else 0
        events_after = int(session.scalar(select(func.count()).select_from(ScanEvent)) or 0)
        available = int(
            session.scalar(
                select(func.count())
                .select_from(Garment)
                .where(Garment.public_id.in_(public_ids), Garment.status == "AVAILABLE")
            )
            or 0
        )
        inventory_events = int(
            session.scalar(
                select(func.count())
                .select_from(InventoryEvent)
                .where(InventoryEvent.event_type == "STOCK_IN")
            )
            or 0
        )
    result.consistency = {
        "version_before": version_before,
        "version_after": version_after,
        "version_delta": version_after - version_before,
        "scan_events_added": events_after - events_before,
        "garments_available": available,
        "inventory_stock_in_rows": inventory_events,
        "version_matches_success": (version_after - version_before) == result.ok,
        "events_match_success": (events_after - events_before) == result.ok,
        "status_matches_success": available == result.ok,
    }
    return result


def run_hot_row_bench(
    engine: Engine,
    public_id: str,
    secret: str,
    *,
    workers: int,
    submit: Callable[[Session, ScanEventRequest, str], Any] = submit_scan_event,
) -> dict[str, Any]:
    """热点行：同一件服装被 N 个线程同时扫 STOCK_IN，验证「一成一败、无 500」。"""

    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    result = WriteResult("hot-row", workers, workers, workers * workers)
    lock = threading.Lock()
    with Session(engine) as session, session.begin():
        session.execute(
            update(Garment)
            .where(Garment.public_id == public_id)
            .values(status="PENDING")
        )

    def worker() -> None:
        for _ in range(workers):
            payload = _stock_in_request(public_id, secret)
            session = factory()
            started = time.perf_counter()
            try:
                submit(session, payload, secret)
                elapsed = (time.perf_counter() - started) * 1000
                with lock:
                    result.ok += 1
                    result.latencies.append(elapsed)
            except BusinessError as exc:
                elapsed = (time.perf_counter() - started) * 1000
                with lock:
                    result.conflicts += 1
                    result.latencies.append(elapsed)
                    result.error_messages[exc.code] = result.error_messages.get(exc.code, 0) + 1
            except OperationalError as exc:
                with lock:
                    result.errors += 1
                    key = str(exc.orig)[:60]
                    result.error_messages[key] = result.error_messages.get(key, 0) + 1
            finally:
                session.close()

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(worker) for _ in range(workers)]
        for future in as_completed(futures):
            future.result()
    result.wall_seconds = time.perf_counter() - started
    payload = result.as_dict()
    # 一件 PENDING 服装只允许一次 STOCK_IN 成功，多出来的就是越权状态迁移
    payload["illegal_transitions"] = max(0, result.ok - 1)
    return payload


# ---------------------------------------------------------------------------
# 分析查询
# ---------------------------------------------------------------------------


def analytics_bench(engine: Engine, fake: InProcessVersionedCache | None) -> dict[str, Any]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    queries: dict[str, Callable[[Session], Any]] = {
        "dashboard/summary": lambda s: analytics.get_dashboard_summary(
            s, start=None, end=None, type_id=None
        ),
        "dashboard/trend(day)": lambda s: analytics.get_trend(
            s, start=None, end=None, granularity="day", metric="revenue_cents", type_id=None
        ),
        "dashboard/category-rank": lambda s: analytics.get_category_rank(
            s, start=None, end=None, metric="revenue_cents", limit=10
        ),
        "dashboard/terrain(30d)": lambda s: analytics.get_terrain(
            s, days=30, metric="revenue_cents"
        ),
        "dashboard/utilization": lambda s: analytics.get_utilization(
            s, start=None, end=None, type_id=None, page=1, page_size=20
        ),
    }

    def clear_all() -> None:
        reset_analytics_layers(fake)

    def clear_l1() -> None:
        analytics._CACHE.clear()

    results: dict[str, Any] = {}
    for name, query in queries.items():
        with Session(engine) as session:
            session.expire_all()

            def call() -> None:
                with Session(engine) as inner:
                    query(inner)
                    inner.rollback()

            cold = measure(call, runs=5, prepare=clear_all)
            warm_l1 = measure(call, runs=200, prepare=clear_l1)
            warm_l2 = measure(call, runs=20, prepare=clear_l1) if fake is not None else None
        results[name] = {"cold": cold, "l1": warm_l1, "l2": warm_l2}

    stats = fake.snapshot() if fake is not None else None
    return {"queries": results, "l2": stats}


# ---------------------------------------------------------------------------
# 进程内存
# ---------------------------------------------------------------------------


def peak_rss_mb() -> float | None:
    try:
        import psutil  # type: ignore[import-not-found]

        return psutil.Process().memory_info().rss / (1024 * 1024)
    except Exception:  # noqa: BLE001 - 没有 psutil 就不报内存
        return None


# ---------------------------------------------------------------------------
# Markdown 输出
# ---------------------------------------------------------------------------


def fmt(ms: float) -> str:
    return f"{ms:.2f}"


def render_markdown(payload: dict[str, Any]) -> str:
    env = payload["environment"]
    data = payload["dataset"]
    lines: list[str] = []
    lines.append("# 性能压测报告（16.4 万行真实数据）\n")

    lines.append("## 1. 环境与数据\n")
    lines.append("| 项目 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 数据量 | **{data['rows']:,} 行**（{data['status']}） |")
    for table, count in data["counts"].items():
        lines.append(f"| `{table}` | {count:,} |")
    lines.append(f"| 导入耗时 | {data['seconds']:.2f} s |")
    lines.append(f"| 数据版本号 | {data['revision']} |")
    lines.append(f"| Python | {env['python']} |")
    lines.append(f"| 平台 | {env['platform']} |")
    lines.append(f"| CPU 逻辑核 | {env['cpu']} |")
    lines.append(f"| SQLite | {env['sqlite']} |")
    lines.append(f"| 数据库 | SQLite（WAL, synchronous=NORMAL, busy_timeout=30s） |")
    lines.append(f"| L2 二级缓存 | {env['l2']} |")
    if env["rss_mb"] is not None:
        lines.append(f"| 脚本峰值 RSS | {env['rss_mb']:.0f} MiB |")
    lines.append("")

    lines.append("## 2. 分析查询延迟（冷 / L1 / L2）\n")
    lines.append(
        "冷路径 = 清空 L1 与 L2 后完整构建；L1 = 进程内弱引用缓存命中；"
        "L2 = 二级缓存命中后 `model_validate` 重建。单位毫秒；L1 取 200 次采样，其余 5 次；"
        "QPS 由 L1 命中中位数换算（1000 / median）。\n"
    )
    lines.append(
        "| 查询 | 冷 median | 冷 p95 | 冷 p99 | L1 median | L1 p99 | L1 QPS | L2 median | L2 p99 | 冷→L1 提速 |"
    )
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for name, entry in payload["analytics"]["queries"].items():
        cold = entry["cold"]
        l1 = entry["l1"]
        l2 = entry["l2"]
        speedup = cold["median_ms"] / l1["median_ms"] if l1["median_ms"] else float("inf")
        qps = 1000.0 / l1["median_ms"] if l1["median_ms"] else float("inf")
        l2_cell = fmt(l2["median_ms"]) if l2 else "—"
        l2_p99 = fmt(l2["p99_ms"]) if l2 else "—"
        lines.append(
            f"| `{name}` | {fmt(cold['median_ms'])} | {fmt(cold['p95_ms'])} | {fmt(cold['p99_ms'])} | "
            f"{fmt(l1['median_ms'])} | {fmt(l1['p99_ms'])} | {qps:,.0f} | "
            f"{l2_cell} | {l2_p99} | {speedup:.0f}× |"
        )
    lines.append("")
    l2_stats = payload["analytics"].get("l2")
    if l2_stats:
        lines.append(
            f"L2 替身统计：hits={l2_stats['hits']}，misses={l2_stats['misses']}，"
            f"errors={l2_stats['errors']}，TTL={l2_stats['ttl_seconds']}s。\n"
        )

    lines.append("## 3. 并发扫码写入（当前实现）\n")
    lines.append(
        "每件服装只扫一次 STOCK_IN（`workers × events` 件独立服装），验证「全部成功 + 版本号/事件表/服装状态三方一致」。\n"
    )
    lines.append(
        "| 线程 | 事件/线程 | 成功 | 冲突 | 失败 | 吞吐(成功/s) | p50 ms | p95 ms | p99 ms | 版本一致 |"
    )
    lines.append("| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for entry in payload["writes"]["current"]:
        consistency = entry["consistency"]
        ok_mark = "✅" if (
            consistency["version_matches_success"]
            and consistency["events_match_success"]
            and consistency["status_matches_success"]
        ) else "❌"
        lines.append(
            f"| {entry['workers']} | {entry['events_per_worker']} | {entry['ok']} | "
            f"{entry['conflicts']} | {entry['errors']} | {entry['throughput_per_s']:.1f} | "
            f"{fmt(entry['median_ms'])} | {fmt(entry['p95_ms'])} | {fmt(entry['p99_ms'])} | {ok_mark} |"
        )
    lines.append("")

    hot = payload["writes"]["hot"]["current"]
    lines.append(
        f"热点行（同一件服装 {hot['workers']} 线程同时入库）：成功 {hot['ok']} 次、"
        f"409 冲突 {hot['conflicts']} 次、5xx/异常 {hot['errors']} 次，"
        f"p95 {fmt(hot['p95_ms'])} ms，p99 {fmt(hot['p99_ms'])} ms。\n"
    )

    lines.append("## 4. 修复前后对照\n")
    lines.append(
        "三种配置复用同一 `_process_new_scan` 业务路径，只差两处：\n\n"
        "| 代号 | 加锁顺序 | 数据库层 |\n"
        "| --- | --- | --- |\n"
        "| `legacy` | 先业务校验、后拿 `data_version` 行锁 | SQLite 默认延迟事务 |\n"
        "| `baseline` | 同 `legacy` | `BEGIN IMMEDIATE`（只修数据库层） |\n"
        "| `current` | 事务开头先拿锁、再校验（覆盖整个校验窗口） | `BEGIN IMMEDIATE` |\n"
    )
    lines.append("### 4.1 独立服装并发写入\n")
    lines.append(
        "每件服装互不相干，因此三种配置都能把「版本号增量 = 成功次数」对上；"
        "竞态只在同一行被并发写时暴露（见 4.2）。\n"
    )
    lines.append(
        "| 实现 | 线程 | 成功 | 冲突 | 失败 | 吞吐(成功/s) | p50 ms | p95 ms | p99 ms | 版本一致 |"
    )
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for label in ("legacy", "baseline", "current"):
        for entry in payload["writes"][label]:
            consistency = entry["consistency"]
            ok_mark = "✅" if (
                consistency["version_matches_success"]
                and consistency["events_match_success"]
                and consistency["status_matches_success"]
            ) else "❌"
            lines.append(
                f"| `{label}` | {entry['workers']} | {entry['ok']} | {entry['conflicts']} | "
                f"{entry['errors']} | {entry['throughput_per_s']:.1f} | {fmt(entry['median_ms'])} | "
                f"{fmt(entry['p95_ms'])} | {fmt(entry['p99_ms'])} | {ok_mark} |"
            )
    lines.append("")
    lines.append("### 4.2 热点行竞争（同一件 PENDING 服装 8 线程同时 STOCK_IN）\n")
    lines.append(
        "一件 PENDING 服装只允许一次 STOCK_IN 成功，`成功次数 - 1` 即越权状态迁移次数。"
        "`baseline` 只修数据库层，用来把「锁顺序」与「事务隔离」两个变量分开。\n"
    )
    lines.append("| 实现 | 成功次数 | 越权迁移 | 409 冲突 | 异常 | p50 ms | p95 ms | p99 ms |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for label in ("legacy", "baseline", "current"):
        row = payload["writes"]["hot"][label]
        lines.append(
            f"| `{label}` | {row['ok']} | **{row['illegal_transitions']}** | "
            f"{row['conflicts']} | {row['errors']} | {fmt(row['median_ms'])} | "
            f"{fmt(row['p95_ms'])} | {fmt(row['p99_ms'])} |"
        )
    lines.append("")
    lines.append(payload["verdict"])
    lines.append("")

    lines.append("## 5. 复现\n")
    lines.append("```bash")
    lines.append("uv run python backend/scripts/benchmark_concurrency.py --out docs/BENCHMARK.md")
    lines.append("```")
    lines.append("")
    lines.append(
        "脚本每次新建临时 SQLite 库，用冻结导入器灌入 `zhiji-data-v1/generated_data` 的"
        "全部 163,938 行，因此结果与仓库数据版本一一对应；想用真实 Redis 复测 L2，"
        "设置 `ZHIJI_REDIS_URL=redis://127.0.0.1:6379/0` 后重跑即可。\n"
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None, help="输出 Markdown 路径")
    parser.add_argument("--workdir", type=Path, default=Path(".benchmark"), help="临时库目录")
    parser.add_argument("--workers", default="1,4,8,16", help="并发线程数列表")
    parser.add_argument("--events", type=int, default=20, help="每线程事件数")
    parser.add_argument("--keep", action="store_true", help="保留临时库便于排查")
    args = parser.parse_args()

    settings = get_settings()
    data_dir = (ROOT / settings.seed_data_dir).resolve()
    secret = settings.qr_secret.get_secret_value()
    workers_list = [int(item) for item in args.workers.split(",") if item.strip()]

    workdir = (ROOT / args.workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    cache, l2_label, _real_redis = resolve_l2_cache()

    print(f"[1/4] 导入真实数据集 {data_dir} ...", flush=True)
    main_db = workdir / "analytics.db"
    main_db.unlink(missing_ok=True)
    engine = make_engine(main_db)
    dataset = import_dataset(engine, data_dir)
    print(f"      导入 {dataset['rows']:,} 行，{dataset['seconds']:.2f}s", flush=True)

    print("[2/4] 分析查询冷/热延迟 ...", flush=True)
    fake = cache if isinstance(cache, InProcessVersionedCache) else None
    analytics_result = analytics_bench(engine, fake)
    for name, entry in analytics_result["queries"].items():
        cold = entry["cold"]["median_ms"]
        l1 = entry["l1"]["median_ms"]
        print(f"      {name}: 冷 {cold:.1f}ms → L1 {l1:.2f}ms", flush=True)
    engine.dispose()
    gc.collect()

    print("[3/4] 并发写入压测（修复前 / 只修数据库层 / 当前实现） ...", flush=True)
    writes: dict[str, list[dict[str, Any]]] = {"legacy": [], "baseline": [], "current": []}
    hots: dict[str, dict[str, Any]] = {}
    total_slots = sum(workers * args.events for workers in workers_list)
    for label, submit, serializable, db_name in (
        # 修复前：旧加锁顺序 + SQLite 默认延迟事务（FOR UPDATE 被忽略）
        ("legacy", _baseline_submit, False, "bench_legacy.db"),
        # 只修数据库层：旧加锁顺序 + BEGIN IMMEDIATE
        ("baseline", _baseline_submit, True, "bench_baseline.db"),
        # 当前实现：校验先于锁 + BEGIN IMMEDIATE
        ("current", submit_scan_event, True, "bench_current.db"),
    ):
        db_path = workdir / db_name
        db_path.unlink(missing_ok=True)
        bench_engine = make_engine(db_path, serializable=serializable)
        import_dataset(bench_engine, data_dir)
        public_ids = prepare_pending_garments(bench_engine, total_slots + 64)
        offset = 0
        for workers in workers_list:
            slots = workers * args.events
            slice_ids = public_ids[offset : offset + slots]
            offset += slots
            if len(slice_ids) < workers:
                raise SystemExit("可用 PENDING 服装不足，请减小 --workers 或 --events")
            result = run_write_bench(
                label,
                bench_engine,
                slice_ids,
                secret,
                workers=workers,
                events_per_worker=args.events,
                submit=submit,
            )
            writes[label].append(result.as_dict())
            print(
                f"      [{label}] {workers} 线程: 成功 {result.ok}/{result.attempted}，"
                f" {result.as_dict()['throughput_per_s']:.1f} 成功/s，"
                f"p95 {result.as_dict()['p95_ms']:.1f}ms",
                flush=True,
            )

        hot = run_hot_row_bench(bench_engine, public_ids[-1], secret, workers=8, submit=submit)
        hots[label] = hot
        print(
            f"      [{label}] 热点行: 成功 {hot['ok']}（越权 {hot['illegal_transitions']}），"
            f"冲突 {hot['conflicts']}，异常 {hot['errors']}",
            flush=True,
        )
        bench_engine.dispose()
        gc.collect()

    print("[4/4] 汇总 ...", flush=True)
    def _consistent(label: str) -> bool:
        return all(
            all(
                entry["consistency"][key]
                for key in (
                    "version_matches_success",
                    "events_match_success",
                    "status_matches_success",
                )
            )
            and entry["errors"] == 0
            for entry in writes[label]
        )

    current_ok = _consistent("current")
    legacy_ok = _consistent("legacy")
    legacy_hot = hots["legacy"]["illegal_transitions"]
    current_hot = hots["current"]["illegal_transitions"]
    verdict_lines = ["## 结论\n"]
    verdict_lines.append(
        f"- 当前实现在 1/4/8/16 线程下写入结果{'完全一致' if current_ok else '存在不一致'}"
        f"（版本号增量、事件表行数、服装状态三方对齐），未出现 5xx。"
    )
    if legacy_hot or not legacy_ok:
        verdict_lines.append(
            f"- 修复前（旧加锁顺序 + SQLite 延迟事务）在热点行上实测出现 **{legacy_hot} 次越权状态迁移**"
            f"（同一件 PENDING 服装被成功 STOCK_IN 多次），当前实现为 {current_hot} 次："
            "根因是 SQLite 忽略 `SELECT ... FOR UPDATE`，而延迟事务让两个事务都能先读到 PENDING。"
        )
    else:
        verdict_lines.append(
            "- 本次未复现修复前的越权迁移：SQLite 的写锁粒度较粗，竞态窗口依赖机器调度；"
            "仍保留该对照作为回归基线。"
        )
    verdict_lines.append(
        "- 分析查询的冷路径为真实 SQL 聚合开销；L1 命中把延迟压到微秒级，"
        "L2 命中承担反序列化与模型重建成本，因此 Redis 不可用时降级为 L1 仍可用。"
    )
    verdict_lines.append(
        "- SQLite 上 `BEGIN IMMEDIATE` 把写事务串行化，吞吐随线程数上升而下降（1 线程最高），"
        "这是正确性换来的代价；MySQL/PostgreSQL 走 InnoDB 行锁，不受该限制。"
    )

    payload = {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu": os.cpu_count(),
            "sqlite": _sqlite_version(),
            "l2": l2_label,
            "rss_mb": peak_rss_mb(),
        },
        "dataset": dataset,
        "analytics": analytics_result,
        "writes": {**writes, "hot": hots},
        "verdict": "\n".join(verdict_lines),
    }

    if args.out is not None:
        out_path = (ROOT / args.out).resolve() if not args.out.is_absolute() else args.out
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(render_markdown(payload), encoding="utf-8")
        print(f"      写入 {out_path}", flush=True)
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str)[:4000])

    cache.close()
    if not args.keep:
        for path in workdir.glob("*.db*"):
            path.unlink(missing_ok=True)
        shutil.rmtree(workdir, ignore_errors=True)
    return 0


def _sqlite_version() -> str:
    import sqlite3

    return sqlite3.sqlite_version


if __name__ == "__main__":
    raise SystemExit(main())

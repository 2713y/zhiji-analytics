import json
from dataclasses import dataclass
from queue import Queue
from threading import Lock
from typing import Literal

EventName = Literal["data.changed", "analysis.ready", "analysis.failed"]
DATA_CHANGED_ENTITIES = ("garments", "orders", "dashboard", "analytics")
ANALYSIS_ALGORITHMS = ("forecast", "associations", "anomalies")
_CLOSE = object()


@dataclass(frozen=True)
class RealtimeEvent:
    name: EventName
    payload: dict[str, object]

    def to_sse(self) -> str:
        data = json.dumps(self.payload, ensure_ascii=False, separators=(",", ":"))
        return f"event: {self.name}\ndata: {data}\n\n"


class EventSubscription:
    def __init__(self, bus: "EventBus") -> None:
        self._bus = bus
        self._queue: Queue[RealtimeEvent | object] = Queue()
        self._lock = Lock()
        self._closed = False

    def get(self, timeout: float | None = None) -> RealtimeEvent | None:
        item = self._queue.get(timeout=timeout)
        if item is _CLOSE:
            self._queue.put(_CLOSE)
            return None
        if not isinstance(item, RealtimeEvent):
            raise RuntimeError("事件订阅队列包含无效消息")
        return item

    def close(self) -> None:
        self._bus._unsubscribe(self)

    def _publish(self, event: RealtimeEvent) -> None:
        with self._lock:
            if not self._closed:
                self._queue.put(event)

    def _close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._queue.put(_CLOSE)


class EventBus:
    def __init__(self) -> None:
        self._subscriptions: set[EventSubscription] = set()
        self._lock = Lock()

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscriptions)

    def subscribe(self) -> EventSubscription:
        subscription = EventSubscription(self)
        with self._lock:
            self._subscriptions.add(subscription)
        return subscription

    def publish(self, event: RealtimeEvent) -> None:
        with self._lock:
            subscriptions = tuple(self._subscriptions)
            for subscription in subscriptions:
                subscription._publish(event)

    def publish_data_changed(self, revision: int) -> None:
        self.publish(
            RealtimeEvent(
                name="data.changed",
                payload={"revision": revision, "entities": list(DATA_CHANGED_ENTITIES)},
            )
        )

    def publish_analysis_ready(self, revision: int, run_id: int) -> None:
        self.publish(
            RealtimeEvent(
                name="analysis.ready",
                payload={
                    "revision": revision,
                    "run_id": run_id,
                    "algorithms": list(ANALYSIS_ALGORITHMS),
                },
            )
        )

    def publish_analysis_failed(self, revision: int, run_id: int) -> None:
        self.publish(
            RealtimeEvent(
                name="analysis.failed",
                payload={"revision": revision, "run_id": run_id},
            )
        )

    def _unsubscribe(self, subscription: EventSubscription) -> None:
        with self._lock:
            self._subscriptions.discard(subscription)
        subscription._close()


event_bus = EventBus()

import asyncio
import logging
from queue import Empty
from time import monotonic
from typing import Protocol

from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.events import EventBus, EventSubscription
from backend.app.schemas.analytics import AnalysisRunStatusResponse
from backend.app.services.analysis_runs import run_all_analysis

logger = logging.getLogger(__name__)


class AnalysisRunner(Protocol):
    def __call__(
        self,
        revision: int,
        *,
        session_factory: sessionmaker[Session],
    ) -> AnalysisRunStatusResponse: ...


class AnalysisCoordinator:
    def __init__(
        self,
        events: EventBus,
        session_factory: sessionmaker[Session],
        debounce_seconds: float,
        runner: AnalysisRunner = run_all_analysis,
    ) -> None:
        self.events = events
        self.session_factory = session_factory
        self.debounce_seconds = debounce_seconds
        self.runner = runner
        self._subscription: EventSubscription | None = None
        self._task: asyncio.Task[None] | None = None
        self._stopping = False

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stopping = False
        self._subscription = self.events.subscribe()
        self._task = asyncio.create_task(self._run(), name="zhiji-analysis-coordinator")

    async def stop(self) -> None:
        self._stopping = True
        if self._subscription is not None:
            self._subscription.close()
        if self._task is not None:
            await self._task
            self._task = None
        self._subscription = None

    async def _run(self) -> None:
        subscription = self._subscription
        if subscription is None:
            return
        pending_revision: int | None = None
        deadline: float | None = None
        try:
            while not self._stopping:
                timeout = None if deadline is None else max(0.0, deadline - monotonic())
                try:
                    event = await asyncio.to_thread(subscription.get, timeout)
                except Empty:
                    if pending_revision is not None:
                        await self._analyze(pending_revision)
                    pending_revision = None
                    deadline = None
                    continue
                if event is None:
                    break
                if event.name != "data.changed":
                    continue
                pending_revision = int(event.payload["revision"])
                deadline = monotonic() + self.debounce_seconds
        finally:
            subscription.close()

    async def _analyze(self, revision: int) -> None:
        try:
            result = await asyncio.to_thread(
                self.runner,
                revision,
                session_factory=self.session_factory,
            )
        except Exception:
            logger.exception("后台全量分析异常，revision=%s", revision)
            return
        if result.status == "COMPLETED":
            self.events.publish_analysis_ready(result.revision, result.run_id)
        elif result.status == "FAILED":
            self.events.publish_analysis_failed(result.revision, result.run_id)

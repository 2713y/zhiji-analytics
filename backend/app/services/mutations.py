from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from sqlalchemy.orm import Session

from backend.app.core.errors import BusinessError
from backend.app.core.events import EventBus, event_bus
from backend.app.models import SystemMeta

ValueT = TypeVar("ValueT")


@dataclass(frozen=True)
class MutationResult(Generic[ValueT]):
    value: ValueT
    revision: int


class MutationService:
    def __init__(self, session: Session, events: EventBus = event_bus) -> None:
        self.session = session
        self.events = events

    def run(self, operation: Callable[[Session], ValueT]) -> MutationResult[ValueT]:
        with self.session.begin():
            meta = self.session.get(SystemMeta, "data_version", with_for_update=True)
            if meta is None:
                meta = SystemMeta(key="data_version", value="0")
                self.session.add(meta)
                self.session.flush()
            try:
                current_version = int(meta.value)
            except ValueError as exc:
                raise BusinessError(500, "DATA_VERSION_INVALID", "数据版本状态无效") from exc
            value = operation(self.session)
            revision = current_version + 1
            meta.value = str(revision)
            self.session.flush()
        self.events.publish_data_changed(revision)
        return MutationResult(value=value, revision=revision)

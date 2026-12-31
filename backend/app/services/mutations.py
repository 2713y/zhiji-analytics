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


def bump_data_version(session: Session) -> int:
    """在事务最末尾推进全局数据版本号。

    只有业务写入全部成功并 ``flush`` 之后才调用，因此全局行锁的持有窗口被压缩到
    “读取并改写 ``system_meta.data_version``”这一条语句的毫秒级区间；前置校验失败
    或业务写入异常时不会触碰该行，无效请求零锁占用。
    """

    meta = session.get(SystemMeta, "data_version", with_for_update=True)
    if meta is None:
        meta = SystemMeta(key="data_version", value="1")
        session.add(meta)
        session.flush()
        return 1
    try:
        revision = int(meta.value) + 1
    except ValueError as exc:
        raise BusinessError(500, "DATA_VERSION_INVALID", "数据版本状态无效") from exc
    meta.value = str(revision)
    session.flush()
    return revision


class MutationService:
    def __init__(self, session: Session, events: EventBus = event_bus) -> None:
        self.session = session
        self.events = events

    def run(self, operation: Callable[[Session], ValueT]) -> MutationResult[ValueT]:
        with self.session.begin():
            value = operation(self.session)
            revision = bump_data_version(self.session)
        self.events.publish_data_changed(revision)
        return MutationResult(value=value, revision=revision)

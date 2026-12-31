from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Literal

from openai import OpenAI
from pydantic import ValidationError

from backend.app.core.cache import Redis, RedisError, analytics_cache
from backend.app.core.config import get_settings
from backend.app.schemas.assistant import AssistantIntent, LLMRoute

MAX_PARSE_RETRIES = 2
QUOTA_PREFIX = "zhiji:v1:llm_quota"
QUOTA_KEY_TTL_SECONDS = 3 * 24 * 3600


@dataclass(frozen=True)
class LLMClassification:
    route: LLMRoute | None
    attempts: int
    json_failures: int
    error: Literal["unavailable", "invalid_response"] | None = None


def _create_client() -> OpenAI:
    settings = get_settings()
    base_url = (settings.llm_base_url or "").strip() or settings.ollama_base_url
    api_key = (
        settings.llm_api_key.get_secret_value()
        if settings.llm_api_key is not None and settings.llm_api_key.get_secret_value()
        else "ollama"
    )
    return OpenAI(
        base_url=base_url,
        api_key=api_key,
        timeout=settings.llm_timeout_seconds,
        max_retries=0,
    )


def _system_prompt(category_names: Sequence[str]) -> str:
    categories = "、".join(category_names) or "暂未提供"
    return f"""你是演出服装租赁系统的中文意图分类器，只输出一个 JSON 对象，不要输出 Markdown。
允许 intent：overview、trend、category_rank、utilization、inventory、forecast、anomalies、associations、order_search。
输出格式严格为 {{"intent":"...","filters":{{}},"confidence":0.0,"reason":"..."}}。
filters 仅可使用 start、end（YYYY-MM-DD）、category（品类名称）、type_id、metric（order_count/revenue_cents/rental_count）、granularity（day/week/month）、horizon（1-12）、keyword、status、limit、min_support、min_confidence。
当前可选品类：{categories}。品类必须原样使用可选名称并写入 category，不要推测 type_id。
只抽取用户明确给出的筛选；未提及品类时省略 category 和 type_id，未提及时间时省略 start 和 end。
forecast 用 horizon 表示未来周数；order_search 的 keyword 仅放订单号或客户名。
不得生成 SQL、程序代码或写操作，不得编造数据。无法映射或问题超出经营分析范围时，选择最接近的 intent 并把 confidence 设为 0。"""


def _completion_content(client: OpenAI, question: str, category_names: Sequence[str], retry: int) -> str:
    settings = get_settings()
    reminder = "\n上一次输出未通过 JSON 或字段校验，请只返回符合要求的 JSON。" if retry else ""
    response = client.chat.completions.create(
        model=settings.resolved_llm_model,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _system_prompt(category_names)},
            {"role": "user", "content": question + reminder},
        ],
    )
    content = response.choices[0].message.content
    if not content:
        raise ValueError("模型返回空内容")
    return content


def classify_question(question: str, *, category_names: Sequence[str]) -> LLMClassification:
    try:
        client = _create_client()
    except Exception:
        return LLMClassification(route=None, attempts=0, json_failures=0, error="unavailable")

    json_failures = 0
    for attempt in range(MAX_PARSE_RETRIES + 1):
        try:
            content = _completion_content(client, question, category_names, attempt)
            route = LLMRoute.model_validate_json(content, strict=True)
            return LLMClassification(
                route=route,
                attempts=attempt + 1,
                json_failures=json_failures,
            )
        except (ValidationError, ValueError):
            json_failures += 1
            continue
        except Exception:
            return LLMClassification(
                route=None,
                attempts=attempt + 1,
                json_failures=json_failures,
                error="unavailable",
            )
    return LLMClassification(
        route=None,
        attempts=MAX_PARSE_RETRIES + 1,
        json_failures=json_failures,
        error="invalid_response",
    )


class DailyLLMQuota:
    """每日总调用次数熔断（Redis 计数，单机退化为进程内计数）。

    ``limit <= 0`` 表示不限量。超限后调用方拿到 ``False``，据此把
    ``use_llm`` 置为 False，整条链路自动回落到确定性规则引擎。
    """

    def __init__(self, limit: int, *, prefix: str = QUOTA_PREFIX) -> None:
        self.limit = limit
        self.prefix = prefix
        self._lock = Lock()
        self._memory: dict[str, int] = {}

    @staticmethod
    def _today() -> str:
        return datetime.now(timezone.utc).strftime("%Y%m%d")

    def _key(self, day: str) -> str:
        return f"{self.prefix}:{day}"

    def _acquire_redis(self, day: str) -> bool | None:
        cache = analytics_cache()
        client = cache.client()
        if client is None or Redis is None:
            return None
        try:
            pipe = client.pipeline()
            pipe.incr(self._key(day))
            pipe.expire(self._key(day), QUOTA_KEY_TTL_SECONDS)
            used = int(pipe.execute()[0])
        except (RedisError, OSError):
            return None
        return used <= self.limit

    def _acquire_memory(self, day: str) -> bool:
        with self._lock:
            if len(self._memory) > 7:
                newest = max(self._memory)
                self._memory = {newest: self._memory[newest]}
            used = self._memory.get(day, 0) + 1
            self._memory[day] = used
        return used <= self.limit

    def try_acquire(self) -> bool:
        if self.limit <= 0:
            return True
        day = self._today()
        decision = self._acquire_redis(day)
        if decision is None:
            decision = self._acquire_memory(day)
        return decision

    def snapshot(self) -> dict[str, Any]:
        day = self._today()
        with self._lock:
            used = self._memory.get(day, 0)
        return {"limit": self.limit, "used": used, "day": day, "unlimited": self.limit <= 0}

    def reset(self) -> None:
        with self._lock:
            self._memory.clear()


llm_budget = DailyLLMQuota(get_settings().llm_daily_quota)


__all__ = [
    "DailyLLMQuota",
    "LLMClassification",
    "classify_question",
    "llm_budget",
]



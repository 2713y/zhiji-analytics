from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from openai import OpenAI
from pydantic import ValidationError

from backend.app.core.config import get_settings
from backend.app.schemas.assistant import AssistantIntent, LLMRoute

MAX_PARSE_RETRIES = 2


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


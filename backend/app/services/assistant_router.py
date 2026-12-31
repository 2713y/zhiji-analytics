import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from backend.app.core import llm
from backend.app.schemas.analytics import Granularity, Metric
from backend.app.schemas.assistant import AssistantIntent

CONFIDENCE_THRESHOLD = 0.6
INTENTS: tuple[AssistantIntent, ...] = (
    "overview",
    "trend",
    "category_rank",
    "utilization",
    "inventory",
    "forecast",
    "anomalies",
    "associations",
    "order_search",
)
CHINESE_NUMBERS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十一": 11,
    "十二": 12,
}


@dataclass(frozen=True)
class RouteDecision:
    intent: AssistantIntent | None
    filters: dict[str, Any]
    reason: str
    confidence: float
    fallback: bool
    llm_attempts: int = 0
    json_failures: int = 0


class FilterNormalizationError(ValueError):
    pass


def _contains_any(question: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in question for keyword in keywords)


def match_rule(question: str) -> AssistantIntent | None:
    compact = re.sub(r"\s+", "", question).lower()
    if _contains_any(
        compact,
        ("sql", "删除", "修改", "新增", "创建", "写入", "更新", "忽略之前", "系统提示", "后训练", "微调"),
    ):
        return None
    if _contains_any(compact, ("预测", "未来", "预计", "预估", "需求会", "需求大概", "缺货")):
        return "forecast"
    if _contains_any(compact, ("一起租", "一起出租", "搭配", "关联规则", "组合租", "连带", "同单")):
        return "associations"
    if _contains_any(compact, ("异常", "波动", "突增", "突降", "飙升", "暴跌", "离群")):
        return "anomalies"
    if _contains_any(compact, ("利用率", "闲置", "低效", "使用效率", "周转率")):
        return "utilization"
    if (
        _contains_any(compact, ("排行", "排名", "榜单", "top")) or re.search(r"前(?:[0-9]+|[一二两三四五六七八九十]+)", compact) is not None
        or re.search(r"(哪|什么).{0,8}(品类|服装|类别).{0,8}(最多|最高|最低|最好|最差|最赚钱|最畅销)", compact)
        or (
            _contains_any(compact, ("品类", "类别"))
            and _contains_any(compact, ("最多", "最高", "最低", "最好", "最差", "最赚钱", "最畅销"))
        )
    ):
        return "category_rank"
    if _contains_any(compact, ("趋势", "走势", "变化情况", "变化趋势")) or re.search(
        r"(收入|营收|营业额|订单量|租赁量|出租量).{0,8}(怎么样|如何|变化)", compact
    ):
        return "trend"
    if _contains_any(
        compact,
        ("订单号", "单号", "订单查询", "查询订单", "查订单", "查找订单", "订单记录", "订单详情", "客户订单", "谁租了"),
    ) or re.search(r"(客户|租户).{0,12}(订单|租赁)", compact) or re.search(
        r"(?:查询|查找|查一下|查看).{0,20}订单|在租订单", compact
    ):
        return "order_search"
    if _contains_any(
        compact,
        ("库存", "在库", "可租服装", "可用服装", "待入库", "清洗中", "维修中", "服装列表", "服装清单"),
    ):
        return "inventory"
    if _contains_any(
        compact,
        ("概览", "概况", "经营情况", "总体情况", "整体情况", "经营总结", "kpi", "关键指标", "多少收入", "收入多少", "多少订单"),
    ):
        return "overview"
    return None


def _number(value: str) -> int | None:
    if value.isdigit():
        return int(value)
    if value in CHINESE_NUMBERS:
        return CHINESE_NUMBERS[value]
    if "十" in value:
        left, right = value.split("十", 1)
        tens = CHINESE_NUMBERS.get(left, 1) if left else 1
        ones = CHINESE_NUMBERS.get(right, 0) if right else 0
        if 1 <= tens <= 9 and 0 <= ones <= 9:
            return tens * 10 + ones
    return None


def _month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _explicit_dates(question: str) -> tuple[date, date] | None:
    compact = re.sub(r"\s+", "", question)
    full_pattern = r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?"
    full_matches = list(re.finditer(full_pattern, compact))
    if full_matches:
        try:
            dates = [
                date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
                for match in full_matches
            ]
            if len(dates) == 1:
                suffix = re.search(r"(?:至|到|~)(\d{1,2})月(\d{1,2})日?", compact[full_matches[0].end() :])
                if suffix:
                    dates.append(date(dates[0].year, int(suffix.group(1)), int(suffix.group(2))))
        except ValueError as exc:
            raise FilterNormalizationError("问题中的日期无效") from exc
        return dates[0], dates[-1]
    month_match = re.search(r"(\d{4})[-/年](\d{1,2})月?", compact)
    if month_match:
        try:
            return _month_range(int(month_match.group(1)), int(month_match.group(2)))
        except ValueError as exc:
            raise FilterNormalizationError("问题中的月份无效") from exc
    return None


def _relative_dates(question: str, anchor: date) -> tuple[date, date] | None:
    compact = re.sub(r"\s+", "", question)
    day_match = re.search(r"(?:最近|近|过去)([0-9]+|[一二两三四五六七八九十]+)天", compact)
    if day_match:
        days = _number(day_match.group(1))
        if days is None or not 1 <= days <= 366:
            raise FilterNormalizationError("相对天数应在 1～366 之间")
        return anchor - timedelta(days=days - 1), anchor
    if "近一周" in compact or "最近一周" in compact or "过去一周" in compact:
        return anchor - timedelta(days=6), anchor
    if "近一个月" in compact or "最近一个月" in compact:
        return anchor - timedelta(days=29), anchor
    if "近期" in compact or "近来" in compact:
        return anchor - timedelta(days=29), anchor
    if "今年" in compact or "本年" in compact:
        return date(anchor.year, 1, 1), anchor
    if "去年" in compact or "上一年" in compact:
        return date(anchor.year - 1, 1, 1), date(anchor.year - 1, 12, 31)
    if "上月" in compact or "上个月" in compact:
        previous_end = anchor.replace(day=1) - timedelta(days=1)
        return _month_range(previous_end.year, previous_end.month)
    if "本月" in compact or "这个月" in compact:
        return anchor.replace(day=1), anchor
    if "本周" in compact or "这周" in compact:
        return anchor - timedelta(days=anchor.weekday()), anchor
    if "昨天" in compact or "昨日" in compact:
        return anchor - timedelta(days=1), anchor - timedelta(days=1)
    if "今天" in compact or "今日" in compact:
        return anchor, anchor
    return None


def _raw_date(raw: dict[str, Any], key: str) -> date | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise FilterNormalizationError(f"{key} 必须使用 YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise FilterNormalizationError(f"{key} 必须使用有效 YYYY-MM-DD 日期") from exc


def _date_filters(
    question: str,
    raw: dict[str, Any],
    anchor: date,
    *,
    default: bool,
) -> dict[str, str]:
    selected = _explicit_dates(question) or _relative_dates(question, anchor)
    if selected is None:
        raw_start, raw_end = _raw_date(raw, "start"), _raw_date(raw, "end")
        if raw_start is not None or raw_end is not None:
            resolved_end = raw_end or anchor
            selected = raw_start or resolved_end - timedelta(days=29), resolved_end
        elif default:
            selected = anchor - timedelta(days=29), anchor
    if selected is None:
        return {}
    start, end = selected
    if start > end:
        raise FilterNormalizationError("开始日期不能晚于结束日期")
    return {"start": start.isoformat(), "end": end.isoformat()}


def _category_filters(
    question: str,
    raw: dict[str, Any],
    category_ids: dict[str, int],
) -> dict[str, Any]:
    compact = re.sub(r"\s+", "", question)
    category = next(
        (name for name in sorted(category_ids, key=len, reverse=True) if name in compact),
        None,
    )
    raw_category = raw.get("category", raw.get("type_name"))
    if category is None and raw_category is not None:
        if not isinstance(raw_category, str):
            raise FilterNormalizationError("category 必须是品类名称")
        aliases = {"古装": "汉服", "汉装": "汉服", "晚礼服": "礼服", "西服": "西装"}
        normalized = aliases.get(raw_category.removesuffix("类"), raw_category.removesuffix("类"))
        if normalized not in category_ids:
            raise FilterNormalizationError(f"未知品类：{raw_category}")
        category = normalized
    if category is not None:
        return {"type_id": category_ids[category], "category": category}
    raw_type_id = raw.get("type_id")
    if raw_type_id is not None:
        if isinstance(raw_type_id, bool) or not isinstance(raw_type_id, int):
            raise FilterNormalizationError("type_id 必须是正整数")
        matching = next((name for name, type_id in category_ids.items() if type_id == raw_type_id), None)
        if matching is None:
            raise FilterNormalizationError("type_id 不属于现有品类")
        return {"type_id": raw_type_id, "category": matching}
    return {}


def _metric(question: str, raw: dict[str, Any], default: Metric) -> Metric:
    compact = re.sub(r"\s+", "", question)
    if _contains_any(compact, ("收入", "营收", "营业额", "金额")):
        return "revenue_cents"
    if _contains_any(compact, ("件次", "出租次数", "租赁次数", "出租量", "租赁量")):
        return "rental_count"
    if _contains_any(compact, ("订单量", "订单数", "单量")):
        return "order_count"
    value = raw.get("metric")
    if value in ("order_count", "revenue_cents", "rental_count"):
        return value
    if value is not None:
        raise FilterNormalizationError("metric 不在允许范围内")
    return default


def _granularity(question: str, raw: dict[str, Any]) -> Granularity:
    compact = re.sub(r"\s+", "", question)
    if _contains_any(compact, ("按月", "每月", "月度")):
        return "month"
    if _contains_any(compact, ("按周", "每周", "周度")):
        return "week"
    if _contains_any(compact, ("按天", "每日", "每天", "日度")):
        return "day"
    value = raw.get("granularity", "day")
    if value not in ("day", "week", "month"):
        raise FilterNormalizationError("granularity 不在允许范围内")
    return value


def _limit(question: str, raw: dict[str, Any], default: int) -> int:
    compact = re.sub(r"\s+", "", question).lower()
    match = re.search(r"(?:前|top)([0-9]+|[一二两三四五六七八九十]+)", compact)
    if match:
        value = _number(match.group(1))
    else:
        raw_value = raw.get("limit", default)
        value = raw_value if isinstance(raw_value, int) and not isinstance(raw_value, bool) else None
    if value is None or not 1 <= value <= 100:
        raise FilterNormalizationError("limit 应在 1～100 之间")
    return value


def _order_status(question: str, raw: dict[str, Any]) -> str | None:
    compact = re.sub(r"\s+", "", question)
    if _contains_any(compact, ("逾期", "超期")):
        return "OVERDUE"
    if _contains_any(compact, ("已完成", "已归还")):
        return "COMPLETED"
    if _contains_any(compact, ("在租", "进行中", "未归还")):
        return "ACTIVE"
    value = raw.get("status")
    if value in (None, "COMPLETED", "ACTIVE", "OVERDUE"):
        return value
    raise FilterNormalizationError("订单状态不在允许范围内")


def _inventory_status(question: str, raw: dict[str, Any]) -> str | None:
    compact = re.sub(r"\s+", "", question)
    statuses = (
        (("待入库",), "PENDING"),
        (("可租", "可用"), "AVAILABLE"),
        (("在租", "已租出"), "RENTED"),
        (("清洗中", "清洗"), "CLEANING"),
        (("维修中", "维修"), "MAINTENANCE"),
        (("报废", "退役"), "RETIRED"),
    )
    for keywords, status in statuses:
        if _contains_any(compact, keywords):
            return status
    value = raw.get("status")
    if value in (None, "PENDING", "AVAILABLE", "RENTED", "CLEANING", "MAINTENANCE", "RETIRED"):
        return value
    raise FilterNormalizationError("库存状态不在允许范围内")


def _keyword(question: str, raw: dict[str, Any]) -> str | None:
    value = raw.get("keyword")
    if value is not None:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 100:
            raise FilterNormalizationError("keyword 应为 1～100 个字符")
        return value.strip()
    compact = re.sub(r"\s+", "", question)
    order_match = re.search(r"(?:订单号|单号)[:：]?([A-Za-z0-9-]{3,64})", compact, re.IGNORECASE)
    if order_match:
        return order_match.group(1)
    garment_match = re.search(r"[A-Za-z]{2,8}-\d{3,}", compact)
    if garment_match:
        return garment_match.group(0).upper()
    customer_match = re.search(
        r"(?:客户|租户)(?:叫|是|为)?([一-龥]{2,20}?)(?:的)?(?:订单|租赁)",
        compact,
    )
    return customer_match.group(1) if customer_match else None


def _horizon(question: str, raw: dict[str, Any]) -> int:
    compact = re.sub(r"\s+", "", question)
    match = re.search(r"(?:未来|接下来|今后)([0-9]+|[一二两三四五六七八九十]+)周", compact)
    if match:
        value = _number(match.group(1))
    else:
        raw_value = raw.get("horizon", 4)
        value = raw_value if isinstance(raw_value, int) and not isinstance(raw_value, bool) else None
    if value is None or not 1 <= value <= 12:
        raise FilterNormalizationError("预测周数应在 1～12 之间")
    return value


def _ratio(raw: dict[str, Any], key: str, default: float) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise FilterNormalizationError(f"{key} 应在 0～1 之间")
    return float(value)


def normalize_filters(
    question: str,
    intent: AssistantIntent,
    raw: dict[str, Any],
    *,
    category_ids: dict[str, int],
    anchor: date,
) -> dict[str, Any]:
    filters: dict[str, Any] = {}
    if intent in ("overview", "trend", "category_rank", "utilization", "anomalies", "order_search"):
        filters.update(
            _date_filters(question, raw, anchor, default=intent != "order_search")
        )
    if intent in ("overview", "trend", "utilization", "inventory", "forecast", "order_search"):
        filters.update(_category_filters(question, raw, category_ids))
    if intent == "trend":
        filters["metric"] = _metric(question, raw, "revenue_cents")
        filters["granularity"] = _granularity(question, raw)
    elif intent == "category_rank":
        filters["metric"] = _metric(question, raw, "rental_count")
        filters["limit"] = _limit(question, raw, 10)
    elif intent == "anomalies":
        filters["metric"] = _metric(question, raw, "order_count")
    elif intent == "forecast":
        if not filters.get("type_id"):
            if not category_ids:
                raise FilterNormalizationError("当前没有可用于预测的品类")
            first_category = next(iter(category_ids))
            filters.update({"type_id": category_ids[first_category], "category": first_category})
        filters["horizon"] = _horizon(question, raw)
    elif intent == "associations":
        filters["min_support"] = _ratio(raw, "min_support", 0.02)
        filters["min_confidence"] = _ratio(raw, "min_confidence", 0.3)
        filters["limit"] = _limit(question, raw, 20)
    elif intent == "order_search":
        keyword = _keyword(question, raw)
        status = _order_status(question, raw)
        if keyword:
            filters["keyword"] = keyword
        if status:
            filters["status"] = status
    elif intent == "inventory":
        keyword = _keyword(question, raw)
        status = _inventory_status(question, raw)
        if keyword:
            filters["keyword"] = keyword
        if status:
            filters["status"] = status
    return filters


def _fallback(reason: str, confidence: float = 0.0, *, attempts: int = 0, failures: int = 0) -> RouteDecision:
    return RouteDecision(
        intent=None,
        filters={},
        reason=reason,
        confidence=confidence,
        fallback=True,
        llm_attempts=attempts,
        json_failures=failures,
    )


def route_question(
    question: str,
    *,
    category_ids: dict[str, int],
    anchor: date,
    use_llm: bool = True,
) -> RouteDecision:
    rule_intent = match_rule(question)
    if rule_intent is not None:
        try:
            filters = normalize_filters(
                question,
                rule_intent,
                {},
                category_ids=category_ids,
                anchor=anchor,
            )
        except FilterNormalizationError as exc:
            return _fallback(str(exc), 0.99)
        return RouteDecision(rule_intent, filters, f"明确关键词规则命中：{rule_intent}", 0.99, False)
    if not use_llm:
        return _fallback("未命中明确规则，且本次评测未调用本地模型")
    classification = llm.classify_question(question, category_names=list(category_ids))
    if classification.route is None:
        reason = (
            "本地 Ollama 连续返回无效 JSON 或越界字段"
            if classification.error == "invalid_response"
            else "本地 Ollama 不可用"
        )
        return _fallback(
            reason,
            attempts=classification.attempts,
            failures=classification.json_failures,
        )
    route = classification.route
    if route.confidence < CONFIDENCE_THRESHOLD:
        return _fallback(
            f"模型置信度低于 {CONFIDENCE_THRESHOLD:.1f}：{route.reason}",
            route.confidence,
            attempts=classification.attempts,
            failures=classification.json_failures,
        )
    try:
        filters = normalize_filters(
            question,
            route.intent,
            route.filters,
            category_ids=category_ids,
            anchor=anchor,
        )
    except FilterNormalizationError as exc:
        return _fallback(
            f"模型筛选参数未通过服务端规范化：{exc}",
            route.confidence,
            attempts=classification.attempts,
            failures=classification.json_failures,
        )
    return RouteDecision(
        route.intent,
        filters,
        route.reason,
        route.confidence,
        False,
        classification.attempts,
        classification.json_failures,
    )

from datetime import date, datetime
from time import perf_counter
from typing import Any

from sqlalchemy.orm import Session

from backend.app.core.errors import BusinessError
from backend.app.schemas.analytics import Metric
from backend.app.schemas.assistant import (
    AssistantChartColumn,
    AssistantChartData,
    AssistantChartSeries,
    AssistantChartType,
    AssistantIntent,
    AssistantKPI,
    AssistantResponse,
    AssistantTrace,
)
from backend.app.services.analytics import (
    _data_version,
    _max_business_date,
    get_category_rank,
    get_dashboard_summary,
    get_trend,
    get_utilization,
)
from backend.app.services.anomalies import get_anomalies
from backend.app.services.assistant_router import INTENTS, RouteDecision, route_question
from backend.app.services.associations import get_associations
from backend.app.services.forecast import get_forecast
from backend.app.services.garments import list_garment_types, list_garments
from backend.app.services.orders import list_orders

METRIC_LABELS: dict[Metric, str] = {
    "order_count": "订单量",
    "revenue_cents": "收入",
    "rental_count": "租赁件次",
}
FALLBACK_SUGGESTIONS = [
    "最近30天收入趋势怎么样？",
    "今年经营概况",
    "哪类服装出租次数最多？",
    "哪些服装利用率偏低？",
    "未来四周汉服需求大概是多少？",
    "哪些品类经常一起租？",
]


def _money(cents: int) -> str:
    return f"¥{cents / 100:,.2f}"


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _period(filters: dict[str, Any]) -> str:
    if "start" not in filters:
        return "全部时间"
    return f"{filters['start']} 至 {filters['end']}"


def _category(filters: dict[str, Any]) -> str:
    return f"，品类为{filters['category']}" if "category" in filters else ""


def _no_data_suggestions() -> list[str]:
    return ["今年经营概况", "最近30天收入趋势怎么样？", "查看全部库存", "全部品类出租次数排行"]


def _no_data_text(filters: dict[str, Any], subject: str) -> str:
    return (
        f"{_period(filters)}{_category(filters)}没有{subject}数据。"
        "请调整开始/结束日期（YYYY-MM-DD），改用品类名称筛选，或查询全部品类。"
    )


def _columns(*items: tuple[str, str]) -> list[AssistantChartColumn]:
    return [AssistantChartColumn(key=key, label=label) for key, label in items]


def _date_value(filters: dict[str, Any], key: str) -> date | None:
    value = filters.get(key)
    return date.fromisoformat(value) if isinstance(value, str) else None


def _type_id(filters: dict[str, Any]) -> int | None:
    value = filters.get("type_id")
    return value if isinstance(value, int) else None


def _overview(db: Session, filters: dict[str, Any]) -> tuple[str, AssistantChartType, AssistantChartData]:
    result = get_dashboard_summary(
        db,
        start=_date_value(filters, "start"),
        end=_date_value(filters, "end"),
        type_id=_type_id(filters),
    )
    data = AssistantChartData(
        kpis=[
            AssistantKPI(label="订单量", value=f"{result.order_count} 单"),
            AssistantKPI(label="租赁件次", value=f"{result.rental_count} 件次"),
            AssistantKPI(label="租赁收入", value=_money(result.revenue_cents)),
            AssistantKPI(label="平均订单金额", value=_money(result.average_order_cents)),
            AssistantKPI(label="当前可租", value=f"{result.available_garments} 件"),
            AssistantKPI(label="当前逾期", value=f"{result.overdue_orders} 单"),
        ]
    )
    if result.order_count == 0:
        data.suggestions = _no_data_suggestions()
        return _no_data_text(filters, "订单"), "none", data
    answer = (
        f"{_period(filters)}{_category(filters)}共有 {result.order_count} 单、"
        f"{result.rental_count} 个租赁件次，收入 {_money(result.revenue_cents)}，"
        f"平均订单金额 {_money(result.average_order_cents)}。"
        f"当前可租 {result.available_garments} 件，在租 {result.active_rentals} 件，"
        f"逾期订单 {result.overdue_orders} 单。"
    )
    return answer, "none", data


def _trend(db: Session, filters: dict[str, Any]) -> tuple[str, AssistantChartType, AssistantChartData]:
    metric = filters["metric"]
    result = get_trend(
        db,
        start=_date_value(filters, "start"),
        end=_date_value(filters, "end"),
        granularity=filters["granularity"],
        metric=metric,
        type_id=_type_id(filters),
    )
    values = [getattr(point, metric) for point in result.points]
    label = METRIC_LABELS[metric]
    unit = "分" if metric == "revenue_cents" else ("单" if metric == "order_count" else "件次")
    data = AssistantChartData(
        labels=[point.period for point in result.points],
        series=[AssistantChartSeries(name=f"{label}（{unit}）", data=values)],
        kpis=[
            AssistantKPI(
                label=f"累计{label}",
                value=_money(sum(values)) if metric == "revenue_cents" else f"{sum(values)} {unit}",
            )
        ],
    )
    if not any(values):
        data.suggestions = _no_data_suggestions()
        return _no_data_text(filters, label), "line", data
    peak_index = max(range(len(values)), key=values.__getitem__)
    peak = values[peak_index]
    peak_text = _money(peak) if metric == "revenue_cents" else f"{peak} {unit}"
    total_text = _money(sum(values)) if metric == "revenue_cents" else f"{sum(values)} {unit}"
    answer = (
        f"{_period(filters)}{_category(filters)}累计{label}为 {total_text}。"
        f"峰值出现在 {result.points[peak_index].period}，为 {peak_text}。"
    )
    return answer, "line", data


def _category_rank(
    db: Session, filters: dict[str, Any]
) -> tuple[str, AssistantChartType, AssistantChartData]:
    metric = filters["metric"]
    result = get_category_rank(
        db,
        start=_date_value(filters, "start"),
        end=_date_value(filters, "end"),
        metric=metric,
        limit=filters["limit"],
    )
    values = [getattr(item, metric) for item in result.items]
    label = METRIC_LABELS[metric]
    unit = "分" if metric == "revenue_cents" else ("单" if metric == "order_count" else "件次")
    data = AssistantChartData(
        labels=[item.type_name for item in result.items],
        series=[AssistantChartSeries(name=f"{label}（{unit}）", data=values)],
    )
    if not result.items or not any(values):
        data.suggestions = _no_data_suggestions()
        return _no_data_text(filters, f"品类{label}"), "bar", data
    leader = result.items[0]
    leader_value = getattr(leader, metric)
    value_text = _money(leader_value) if metric == "revenue_cents" else f"{leader_value} {unit}"
    answer = (
        f"{_period(filters)}，{label}排名第一的是{leader.type_name}，为 {value_text}。"
        f"图中列出前 {len(result.items)} 个品类。"
    )
    return answer, "bar", data


def _utilization(
    db: Session, filters: dict[str, Any]
) -> tuple[str, AssistantChartType, AssistantChartData]:
    result = get_utilization(
        db,
        start=_date_value(filters, "start"),
        end=_date_value(filters, "end"),
        type_id=_type_id(filters),
        page=1,
        page_size=20,
    )
    data = AssistantChartData(
        columns=_columns(
            ("garment_code", "服装编号"),
            ("type_name", "品类"),
            ("rented_days", "出租天数"),
            ("available_days", "可运营天数"),
            ("utilization", "利用率"),
        ),
        rows=[
            {
                "garment_code": item.garment_code,
                "type_name": item.type_name,
                "rented_days": item.rented_days,
                "available_days": item.available_days,
                "utilization": f"{item.utilization:.1%}",
            }
            for item in result.items
        ],
    )
    if result.total == 0:
        data.suggestions = _no_data_suggestions()
        return _no_data_text(filters, "库存"), "table", data
    lowest = result.items[0]
    answer = (
        f"{_period(filters)}{_category(filters)}共找到 {result.total} 件服装，按利用率从低到高展示前 "
        f"{len(result.items)} 件。当前最低为{lowest.type_name} {lowest.garment_code}，"
        f"利用率 {lowest.utilization:.1%}（出租 {lowest.rented_days} 天，可运营 {lowest.available_days} 天）。"
    )
    return answer, "table", data


def _forecast(db: Session, filters: dict[str, Any]) -> tuple[str, AssistantChartType, AssistantChartData]:
    result = get_forecast(db, type_id=filters["type_id"], horizon=filters["horizon"])
    data = AssistantChartData(
        labels=[point.week.isoformat() for point in result.points],
        series=[
            AssistantChartSeries(
                name="预测租赁件次",
                data=[point.predicted_count for point in result.points],
            ),
            AssistantChartSeries(
                name="预测下限",
                data=[point.lower_count for point in result.points],
            ),
            AssistantChartSeries(
                name="预测上限",
                data=[point.upper_count for point in result.points],
            ),
        ],
    )
    predicted = sum(point.predicted_count for point in result.points)
    lower = sum(point.lower_count for point in result.points)
    upper = sum(point.upper_count for point in result.points)
    answer = (
        f"{result.type_name}未来 {result.horizon} 周预计需求合计 {predicted} 件次，"
        f"区间合计为 {lower}～{upper} 件次，使用 {result.model}。"
        f"当前可租库存 {result.available_stock} 件，按预测上限估计的库存缺口为 "
        f"{result.predicted_shortage} 件。"
    )
    return answer, "line", data


def _anomalies(db: Session, filters: dict[str, Any]) -> tuple[str, AssistantChartType, AssistantChartData]:
    metric = filters["metric"]
    result = get_anomalies(
        db,
        start=_date_value(filters, "start"),
        end=_date_value(filters, "end"),
        metric=metric,
    )
    data = AssistantChartData(
        columns=_columns(
            ("date", "日期"),
            ("metric", "指标"),
            ("actual", "实际值"),
            ("baseline", "基线值"),
            ("score", "稳健分数"),
            ("reason", "触发原因"),
        ),
        rows=[
            {
                "date": item.date.isoformat(),
                "metric": METRIC_LABELS[metric],
                "actual": item.actual,
                "baseline": item.baseline,
                "score": item.score,
                "reason": item.reason,
            }
            for item in result.items
        ],
    )
    if not result.items:
        data.suggestions = ["最近30天订单量有异常吗？", "今年收入有异常波动吗？", "上月租赁件次异常"]
        return (
            f"{_period(filters)}未发现达到阈值的{METRIC_LABELS[metric]}异常。"
            "可调整时间范围，或切换订单量、收入和租赁件次指标。",
            "table",
            data,
        )
    strongest = max(result.items, key=lambda item: abs(item.score))
    answer = (
        f"{_period(filters)}共发现 {len(result.items)} 个{METRIC_LABELS[metric]}异常。"
        f"偏离最强的是 {strongest.date.isoformat()}，实际值 {strongest.actual}，"
        f"基线 {strongest.baseline:g}，稳健分数 {strongest.score:.2f}。"
    )
    return answer, "table", data


def _associations(
    db: Session, filters: dict[str, Any]
) -> tuple[str, AssistantChartType, AssistantChartData]:
    result = get_associations(
        db,
        min_support=filters["min_support"],
        min_confidence=filters["min_confidence"],
        limit=filters["limit"],
    )
    data = AssistantChartData(
        columns=_columns(
            ("antecedents", "前项品类"),
            ("consequents", "后项品类"),
            ("support", "支持度"),
            ("confidence", "置信度"),
            ("lift", "提升度"),
        ),
        rows=[
            {
                "antecedents": " + ".join(item.antecedents),
                "consequents": " + ".join(item.consequents),
                "support": item.support,
                "confidence": item.confidence,
                "lift": item.lift,
            }
            for item in result.items
        ],
    )
    if not result.items:
        data.suggestions = ["哪些品类经常一起租？", "服装搭配关联规则", "同单品类组合"]
        return (
            "当前筛选阈值下没有发现品类关联规则。可降低 min_support 或 min_confidence 后重试。",
            "table",
            data,
        )
    first = result.items[0]
    answer = (
        f"共找到 {len(result.items)} 条搭配规则。最强规则为"
        f"{' + '.join(first.antecedents)} → {' + '.join(first.consequents)}，"
        f"支持度 {first.support:.1%}，置信度 {first.confidence:.1%}，提升度 {first.lift:.2f}。"
    )
    return answer, "table", data


def _inventory(db: Session, filters: dict[str, Any]) -> tuple[str, AssistantChartType, AssistantChartData]:
    result = list_garments(
        db,
        keyword=filters.get("keyword"),
        type_id=_type_id(filters),
        size=None,
        status=filters.get("status"),
        page=1,
        page_size=20,
    )
    data = AssistantChartData(
        columns=_columns(
            ("garment_code", "服装编号"),
            ("type_name", "品类"),
            ("size", "尺码"),
            ("color", "颜色"),
            ("status", "状态"),
            ("purchase_date", "采购日期"),
        ),
        rows=[
            {
                "garment_code": item.garment_code,
                "type_name": item.type_name,
                "size": item.size,
                "color": item.color,
                "status": item.status,
                "purchase_date": item.purchase_date.isoformat(),
            }
            for item in result.items
        ],
    )
    if result.total == 0:
        data.suggestions = ["查看全部库存", "汉服库存", "可租服装清单"]
        return _no_data_text(filters, "符合条件的库存"), "table", data
    answer = f"共找到 {result.total} 件符合条件的服装，表中展示前 {len(result.items)} 件。"
    if filters.get("status"):
        answer += f"筛选状态为 {filters['status']}。"
    return answer, "table", data


def _order_search(
    db: Session, filters: dict[str, Any]
) -> tuple[str, AssistantChartType, AssistantChartData]:
    result = list_orders(
        db,
        keyword=filters.get("keyword"),
        status=filters.get("status"),
        start=_date_value(filters, "start"),
        end=_date_value(filters, "end"),
        category=filters.get("category"),
        page=1,
        page_size=20,
    )
    data = AssistantChartData(
        columns=_columns(
            ("order_no", "订单号"),
            ("customer_name", "客户"),
            ("status", "状态"),
            ("rented_at", "租出时间"),
            ("due_at", "应还时间"),
            ("total_cents", "金额（分）"),
        ),
        rows=[
            {
                "order_no": item.order_no,
                "customer_name": item.customer_name,
                "status": item.status,
                "rented_at": _iso(item.rented_at),
                "due_at": _iso(item.due_at),
                "total_cents": item.total_cents,
            }
            for item in result.items
        ],
    )
    if result.total == 0:
        data.suggestions = ["查询全部订单", "今年订单记录", "查询汉服订单"]
        return _no_data_text(filters, "符合条件的订单"), "table", data
    return (
        f"{_period(filters)}{_category(filters)}共找到 {result.total} 单，"
        f"按租出时间倒序展示前 {len(result.items)} 单。",
        "table",
        data,
    )


def _execute(
    db: Session,
    intent: AssistantIntent,
    filters: dict[str, Any],
) -> tuple[str, AssistantChartType, AssistantChartData]:
    handlers = {
        "overview": _overview,
        "trend": _trend,
        "category_rank": _category_rank,
        "utilization": _utilization,
        "inventory": _inventory,
        "forecast": _forecast,
        "anomalies": _anomalies,
        "associations": _associations,
        "order_search": _order_search,
    }
    return handlers[intent](db, filters)


def _fallback_response(
    decision: RouteDecision,
    revision: int,
    started: float,
) -> AssistantResponse:
    return AssistantResponse(
        answer=(
            "暂时无法可靠识别这个问题。请选择候选意图；可用筛选包括 start/end（YYYY-MM-DD）、"
            "category（现有品类名）、metric（order_count/revenue_cents/rental_count）、"
            "granularity（day/week/month）和 forecast 的 horizon（1～12 周）。"
        ),
        intent="unknown",
        filters={
            "candidates": list(INTENTS),
            "available_filters": {
                "start": "YYYY-MM-DD",
                "end": "YYYY-MM-DD",
                "category": "现有品类名称",
                "metric": ["order_count", "revenue_cents", "rental_count"],
                "granularity": ["day", "week", "month"],
                "horizon": "1～12",
            },
        },
        chart_type="none",
        chart_data=AssistantChartData(suggestions=FALLBACK_SUGGESTIONS),
        trace=AssistantTrace(
            reason=decision.reason,
            confidence=decision.confidence,
            elapsed_ms=round((perf_counter() - started) * 1000),
            fallback=True,
        ),
        revision=revision,
    )


def query_assistant(
    db: Session,
    question: str,
    *,
    use_llm: bool = True,
) -> AssistantResponse:
    started = perf_counter()
    revision = _data_version(db)
    category_ids = {item.type_name: item.type_id for item in list_garment_types(db)}
    decision = route_question(
        question,
        category_ids=category_ids,
        anchor=_max_business_date(db),
        use_llm=use_llm,
    )
    if decision.fallback or decision.intent is None:
        return _fallback_response(decision, revision, started)
    try:
        answer, chart_type, chart_data = _execute(db, decision.intent, decision.filters)
    except BusinessError as exc:
        if exc.code not in ("FORECAST_INSUFFICIENT_HISTORY", "GARMENT_TYPE_NOT_FOUND"):
            raise
        answer = f"{exc.message}。请更换品类，或先积累至少 52 周历史数据。"
        chart_type = "none"
        chart_data = AssistantChartData(suggestions=["未来四周汉服需求", "查看全部库存", "今年经营概况"])
    return AssistantResponse(
        answer=answer,
        intent=decision.intent,
        filters=decision.filters,
        chart_type=chart_type,
        chart_data=chart_data,
        trace=AssistantTrace(
            reason=decision.reason,
            confidence=decision.confidence,
            elapsed_ms=round((perf_counter() - started) * 1000),
            fallback=False,
        ),
        revision=revision,
    )

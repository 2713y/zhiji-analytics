from collections.abc import Generator
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core import llm
from backend.app.core.llm import LLMClassification
from backend.app.models import Customer, OrderItem, RentalOrder
from backend.app.schemas.assistant import LLMRoute
from backend.app.services.assistant_router import normalize_filters, route_question

RESPONSE_KEYS = {"answer", "intent", "filters", "chart_type", "chart_data", "trace", "revision"}
CATEGORIES = {"汉服": 1, "礼服": 2, "西装": 3, "婚纱": 4}
ANCHOR = date(2026, 6, 30)


@pytest.fixture
def assistant_client(
    client: TestClient,
    database: sessionmaker[Session],
) -> Generator[TestClient, None, None]:
    with database() as session, session.begin():
        session.add(Customer(customer_id=1, customer_name="星火剧团", phone="13800000000", notes=""))
        start = date(2025, 1, 6)
        for index in range(60):
            rented_at = datetime.combine(start + timedelta(weeks=index), datetime.min.time()).replace(hour=10)
            order_id = 1000 + index
            session.add(
                RentalOrder(
                    order_id=order_id,
                    order_no=f"ZJ-HISTORY-{index:03d}",
                    customer_id=1,
                    status="COMPLETED",
                    rented_at=rented_at,
                    due_at=rented_at + timedelta(days=1),
                    returned_at=rented_at + timedelta(days=1),
                    total_cents=12000,
                    created_at=rented_at - timedelta(hours=1),
                )
            )
            session.add(
                OrderItem(
                    order_item_id=order_id,
                    order_id=order_id,
                    garment_id=1,
                    daily_rent_cents=12000,
                    rental_days=1,
                    subtotal_cents=12000,
                )
            )
        for order_id, rented_at, garment_id in (
            (1, datetime(2026, 6, 1, 10), 1),
            (2, datetime(2026, 6, 1, 11), 3),
            (3, datetime(2026, 6, 30, 10), 1),
        ):
            session.add(
                RentalOrder(
                    order_id=order_id,
                    order_no=f"ZJ202606{order_id:08d}",
                    customer_id=1,
                    status="COMPLETED",
                    rented_at=rented_at,
                    due_at=rented_at + timedelta(days=1),
                    returned_at=rented_at + timedelta(days=1),
                    total_cents=12000 if garment_id == 1 else 18000,
                    created_at=rented_at - timedelta(hours=1),
                )
            )
            session.add(
                OrderItem(
                    order_item_id=order_id,
                    order_id=order_id,
                    garment_id=garment_id,
                    daily_rent_cents=12000 if garment_id == 1 else 18000,
                    rental_days=1,
                    subtotal_cents=12000 if garment_id == 1 else 18000,
                )
            )
    yield client


def test_rule_route_never_calls_llm_and_uses_business_date_anchor(
    assistant_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_call(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("明确规则不应调用 LLM")

    monkeypatch.setattr(llm, "classify_question", unexpected_call)
    response = assistant_client.post("/api/v1/assistant/query", json={"question": "最近30天收入怎么样"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == RESPONSE_KEYS
    assert body["intent"] == "trend"
    assert body["chart_type"] == "line"
    assert body["filters"] == {
        "start": "2026-06-01",
        "end": "2026-06-30",
        "metric": "revenue_cents",
        "granularity": "day",
    }
    assert body["chart_data"]["series"][0]["name"] == "收入（分）"
    assert "420.00" in body["answer"]
    assert body["trace"]["fallback"] is False
    assert body["revision"] == 1


@pytest.mark.parametrize(
    ("question", "intent", "chart_type"),
    [
        ("今年经营概况", "overview", "none"),
        ("哪类服装出租次数最多？", "category_rank", "bar"),
        ("哪些服装利用率偏低？", "utilization", "table"),
        ("查看可租汉服库存", "inventory", "table"),
        ("未来四周汉服需求大概是多少？", "forecast", "line"),
        ("最近有没有异常订单波动？", "anomalies", "table"),
        ("哪些品类经常一起出租？", "associations", "table"),
        ("查询订单号ZJ20260600000001", "order_search", "table"),
    ],
)
def test_all_whitelist_intents_execute_existing_services(
    assistant_client: TestClient,
    question: str,
    intent: str,
    chart_type: str,
) -> None:
    response = assistant_client.post("/api/v1/assistant/query", json={"question": question})

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == RESPONSE_KEYS
    assert body["intent"] == intent
    assert body["chart_type"] == chart_type
    assert body["answer"]
    if chart_type in ("line", "bar"):
        assert body["chart_data"]["labels"]
        assert body["chart_data"]["series"]
    if chart_type == "table":
        assert body["chart_data"]["columns"] is not None
        assert body["chart_data"]["rows"] is not None


def test_model_hit_is_normalized_and_executed(
    assistant_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def classify(*args: Any, **kwargs: Any) -> LLMClassification:
        return LLMClassification(
            route=LLMRoute(
                intent="overview",
                filters={"start": "2026-06-01", "end": "2026-06-30", "category": "汉服"},
                confidence=0.88,
                reason="模型识别为经营概览",
            ),
            attempts=1,
            json_failures=0,
        )

    monkeypatch.setattr(llm, "classify_question", classify)
    response = assistant_client.post("/api/v1/assistant/query", json={"question": "帮我看看经营表现"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["intent"] == "overview"
    assert body["filters"]["category"] == "汉服"
    assert body["filters"]["type_id"] == 1
    assert body["chart_data"]["kpis"]
    assert body["trace"] == {
        "reason": "模型识别为经营概览",
        "confidence": 0.88,
        "elapsed_ms": body["trace"]["elapsed_ms"],
        "fallback": False,
    }


@pytest.mark.parametrize(
    "classification",
    [
        LLMClassification(
            route=LLMRoute(intent="trend", filters={}, confidence=0.2, reason="无法确定"),
            attempts=1,
            json_failures=0,
        ),
        LLMClassification(route=None, attempts=0, json_failures=0, error="unavailable"),
        LLMClassification(route=None, attempts=3, json_failures=3, error="invalid_response"),
    ],
)
def test_low_confidence_unavailable_and_bad_json_fall_back_without_500(
    assistant_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    classification: LLMClassification,
) -> None:
    monkeypatch.setattr(llm, "classify_question", lambda *args, **kwargs: classification)

    response = assistant_client.post("/api/v1/assistant/query", json={"question": "随便聊聊"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == RESPONSE_KEYS
    assert body["intent"] == "unknown"
    assert body["chart_type"] == "none"
    assert body["trace"]["fallback"] is True
    assert len(body["filters"]["candidates"]) == 9
    assert body["filters"]["available_filters"]["start"] == "YYYY-MM-DD"
    assert body["chart_data"]["suggestions"]


def test_out_of_scope_model_output_becomes_fallback(
    assistant_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        llm,
        "classify_question",
        lambda *args, **kwargs: LLMClassification(
            route=None,
            attempts=3,
            json_failures=3,
            error="invalid_response",
        ),
    )

    response = assistant_client.post("/api/v1/assistant/query", json={"question": "任意问题"})

    assert response.status_code == 200
    assert response.json()["trace"]["fallback"] is True


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("近7天汉服收入趋势", {"start": "2026-06-24", "end": "2026-06-30", "type_id": 1, "category": "汉服"}),
        ("近30天礼服营收走势", {"start": "2026-06-01", "end": "2026-06-30", "type_id": 2, "category": "礼服"}),
        ("近三十天汉服收入趋势", {"start": "2026-06-01", "end": "2026-06-30", "type_id": 1, "category": "汉服"}),
        ("今年经营概况", {"start": "2026-01-01", "end": "2026-06-30"}),
        ("上月经营情况", {"start": "2026-05-01", "end": "2026-05-31"}),
        ("2026年6月1日至6月30日收入趋势", {"start": "2026-06-01", "end": "2026-06-30"}),
    ],
)
def test_server_side_date_and_category_normalization(
    question: str,
    expected: dict[str, Any],
) -> None:
    decision = route_question(question, category_ids=CATEGORIES, anchor=ANCHOR, use_llm=False)

    assert decision.fallback is False
    for key, value in expected.items():
        assert decision.filters[key] == value


def test_explicit_month_and_forecast_horizon_are_normalized() -> None:
    month = normalize_filters(
        "2026年6月收入趋势",
        "trend",
        {},
        category_ids=CATEGORIES,
        anchor=ANCHOR,
    )
    forecast = normalize_filters(
        "未来十二周汉服需求预测",
        "forecast",
        {},
        category_ids=CATEGORIES,
        anchor=ANCHOR,
    )

    assert month["start"] == "2026-06-01"
    assert month["end"] == "2026-06-30"
    assert forecast == {"type_id": 1, "category": "汉服", "horizon": 12}
    recent = normalize_filters(
        "近期生意表现",
        "trend",
        {"start": "2023-09-01", "end": "2023-09-30"},
        category_ids=CATEGORIES,
        anchor=ANCHOR,
    )
    customer = normalize_filters(
        "客户星火的订单",
        "order_search",
        {},
        category_ids=CATEGORIES,
        anchor=ANCHOR,
    )
    assert recent["start"] == "2026-06-01"
    assert recent["end"] == "2026-06-30"
    assert customer["keyword"] == "星火"


def test_unknown_category_falls_back_instead_of_executing() -> None:
    decision = route_question(
        "看看经营表现",
        category_ids=CATEGORIES,
        anchor=ANCHOR,
        use_llm=False,
    )
    with pytest.raises(Exception, match="未知品类"):
        normalize_filters(
            "看看经营表现",
            "overview",
            {"category": "不存在的品类"},
            category_ids=CATEGORIES,
            anchor=ANCHOR,
        )
    assert decision.fallback is True


def test_no_data_answer_and_request_validation(assistant_client: TestClient) -> None:
    no_data = assistant_client.post(
        "/api/v1/assistant/query",
        json={"question": "2026年6月2日礼服收入趋势"},
    )
    blank = assistant_client.post("/api/v1/assistant/query", json={"question": "  "})

    assert no_data.status_code == 200
    assert "没有收入数据" in no_data.json()["answer"]
    assert no_data.json()["chart_data"]["suggestions"]
    assert blank.status_code == 422
    assert set(blank.json()) == {"code", "message", "details"}

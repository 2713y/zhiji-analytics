import argparse
import csv
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from openpyxl import load_workbook
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.app.core.database import SessionLocal
from backend.app.models import Customer, Garment, GarmentType, InventoryEvent, OrderItem, RentalOrder
from backend.app.services.anomalies import get_anomalies
from backend.app.services.associations import get_associations
from backend.app.services.forecast import (
    BACKTEST_HORIZON,
    _weekly_history,
    forecast_series,
    get_forecast,
    rolling_origins,
)

BASELINE_COUNTS = {
    "garment_types": 10,
    "garments": 1200,
    "customers": 2500,
    "rental_orders": 10000,
    "order_items": 30000,
    "inventory_events": 120228,
}
GARMENT_STATUSES = {"PENDING", "AVAILABLE", "RENTED", "CLEANING", "MAINTENANCE", "RETIRED"}
ORDER_STATUSES = {"COMPLETED", "ACTIVE", "OVERDUE"}
GARMENT_SIZES = {"XS", "S", "M", "L", "XL", "XXL", "FREE"}
EVENT_TYPES = {"STOCK_IN", "CHECK_OUT", "RETURN", "CLEAN", "CLEAN_DONE", "MAINTENANCE", "MAINTENANCE_DONE", "RETIRE"}
METRICS = {"order_count", "revenue_cents", "rental_count"}
MONEY_FIELDS = {"daily_rent_cents", "deposit_cents", "subtotal_cents", "total_cents", "revenue_cents", "average_order_cents"}
DATETIME_FIELDS = {"created_at", "rented_at", "due_at", "returned_at", "generated_at", "occurred_at", "processed_at", "started_at", "finished_at"}
DATE_FIELDS = {"purchase_date", "week", "date", "start", "end"}


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def require_keys(value: dict[str, Any], keys: set[str], context: str) -> None:
    missing = sorted(keys - value.keys())
    assert not missing, f"{context} 缺少字段：{missing}"


def validate_value(key: str, value: Any, context: str) -> None:
    if value is None:
        assert key in {"returned_at", "finished_at", "order_id", "mae", "smape", "chart_data"}, f"{context}.{key} 不应为 null"
        return
    if key in MONEY_FIELDS:
        assert type(value) is int, f"{context}.{key} 金额必须为整数分"
    if key in DATETIME_FIELDS:
        assert isinstance(value, str), f"{context}.{key} 必须为 ISO 8601 字符串"
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        assert parsed.tzinfo is not None, f"{context}.{key} 必须带时区"
    if key in DATE_FIELDS:
        assert isinstance(value, str), f"{context}.{key} 必须为日期字符串"
        date.fromisoformat(value)
    if key == "status" and value in GARMENT_STATUSES | ORDER_STATUSES:
        return
    if key == "size":
        assert value in GARMENT_SIZES, f"{context}.size 枚举错误：{value}"
    if key == "event_type":
        assert value in EVENT_TYPES, f"{context}.event_type 枚举错误：{value}"
    if key == "metric":
        assert value in METRICS, f"{context}.metric 枚举错误：{value}"


def validate_object(value: dict[str, Any], keys: set[str], context: str) -> None:
    require_keys(value, keys, context)
    for key, item in value.items():
        validate_value(key, item, context)


def validate_page(value: dict[str, Any], item_keys: set[str], context: str) -> None:
    validate_object(value, {"items", "total", "page", "page_size"}, context)
    assert isinstance(value["items"], list)
    assert type(value["total"]) is int and type(value["page"]) is int and type(value["page_size"]) is int
    for index, item in enumerate(value["items"]):
        validate_object(item, item_keys, f"{context}.items[{index}]")


def run_api(base_url: str, output: Path) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    responses: dict[str, Any] = {}
    client = httpx.Client(base_url=base_url, timeout=90.0)

    def call(name: str, method: str, url: str, expected: int = 200, **kwargs: Any) -> Any:
        started = perf_counter()
        response = client.request(method, url, **kwargs)
        elapsed_ms = (perf_counter() - started) * 1000
        content_type = response.headers.get("content-type", "")
        body: Any
        if "json" in content_type:
            body = response.json()
        elif "spreadsheetml" in content_type:
            body = {"bytes": len(response.content), "content_disposition": response.headers.get("content-disposition")}
        else:
            body = response.text[:1000]
        records.append({
            "name": name,
            "method": method,
            "url": url,
            "expected_status": expected,
            "actual_status": response.status_code,
            "elapsed_ms": round(elapsed_ms, 3),
            "response": body,
        })
        assert response.status_code == expected, f"{name}：期望 {expected}，实际 {response.status_code}，{body}"
        responses[name] = body
        return body

    call("health", "GET", "/api/v1/health")
    types = call("garment_types", "GET", "/api/v1/garment-types")
    assert len(types) == 10
    for index, item in enumerate(types):
        validate_object(item, {"type_id", "type_code", "type_name", "style", "daily_rent_cents", "deposit_cents"}, f"garment_types[{index}]")

    summary = call("dashboard_summary", "GET", "/api/v1/dashboard/summary", params={"start": "2026-06-01", "end": "2026-06-30"})
    validate_object(summary, {"start", "end", "order_count", "rental_count", "revenue_cents", "average_order_cents", "available_garments", "active_rentals", "overdue_orders", "status_distribution", "revision", "generated_at"}, "DashboardSummary")
    assert set(summary["status_distribution"]) == GARMENT_STATUSES
    assert summary["order_count"] == 398 and summary["rental_count"] == 1128 and summary["revenue_cents"] == 34026800

    orders = call("orders", "GET", "/api/v1/orders", params={"start": "2026-06-01", "end": "2026-06-30", "page_size": 2})
    order_keys = {"order_id", "order_no", "customer_id", "customer_name", "status", "rented_at", "due_at", "returned_at", "total_cents", "created_at"}
    validate_page(orders, order_keys, "Page<Order>")
    assert all("items" not in item for item in orders["items"])
    order_detail = call("order_detail", "GET", f"/api/v1/orders/{orders['items'][0]['order_id']}")
    validate_object(order_detail, order_keys | {"items"}, "Order")
    for index, item in enumerate(order_detail["items"]):
        validate_object(item, {"order_item_id", "order_id", "garment_id", "garment_code", "type_name", "daily_rent_cents", "rental_days", "subtotal_cents"}, f"Order.items[{index}]")
        assert item["subtotal_cents"] == item["daily_rent_cents"] * item["rental_days"]

    garments = call("garments", "GET", "/api/v1/garments", params={"page_size": 2})
    garment_keys = {"garment_id", "garment_code", "public_id", "type_id", "type_name", "size", "color", "status", "purchase_date", "created_at"}
    validate_page(garments, garment_keys, "Page<Garment>")
    history = call("garment_history", "GET", "/api/v1/garments/1/history")
    assert isinstance(history, list) and history
    for index, item in enumerate(history):
        validate_object(item, {"event_id", "garment_id", "order_id", "event_type", "occurred_at", "detail_json"}, f"InventoryEvent[{index}]")
        assert isinstance(item["detail_json"], dict)
    labels = call("garment_labels", "POST", "/api/v1/garments/labels", json={"garment_ids": [1, 2]})
    require_keys(labels, {"items"}, "GarmentLabelResponse")
    assert len(labels["items"]) == 2
    for index, item in enumerate(labels["items"]):
        validate_object(item, {"garment_id", "garment_code", "qr_payload", "qr_data_url"}, f"GarmentLabel[{index}]")
        assert item["qr_payload"].startswith("ZJ1.") and item["qr_data_url"].startswith("data:image/png;base64,")

    trend = call("trend", "GET", "/api/v1/analytics/trend", params={"start": "2026-06-01", "end": "2026-06-30", "granularity": "day", "metric": "revenue_cents"})
    validate_object(trend, {"granularity", "metric", "points", "revision", "generated_at"}, "TrendResponse")
    assert trend["granularity"] == "day" and len(trend["points"]) == 30
    for index, point in enumerate(trend["points"]):
        validate_object(point, {"period", "order_count", "rental_count", "revenue_cents"}, f"TrendPoint[{index}]")

    rank = call("category_rank", "GET", "/api/v1/analytics/category-rank", params={"start": "2026-06-01", "end": "2026-06-30", "metric": "rental_count", "limit": 10})
    validate_object(rank, {"metric", "items", "revision", "generated_at"}, "CategoryRankResponse")
    for index, item in enumerate(rank["items"]):
        validate_object(item, {"type_id", "type_name", "order_count", "rental_count", "revenue_cents"}, f"CategoryRankItem[{index}]")

    terrain = call("terrain", "GET", "/api/v1/analytics/terrain", params={"days": 30, "metric": "rental_count"})
    validate_object(terrain, {"days", "depths", "metrics", "revision"}, "TerrainData")
    assert set(terrain["metrics"]) == {"rental_count", "revenue_cents", "utilization"}
    matrix_shapes = {}
    for metric, matrix in terrain["metrics"].items():
        assert len(matrix) == len(terrain["depths"]) == 10
        assert all(len(row) == len(terrain["days"]) == 30 for row in matrix)
        matrix_shapes[metric] = [len(matrix), len(matrix[0])]
        for row in matrix:
            for value in row:
                assert type(value) in {int, float} and math.isfinite(value)
        if metric == "revenue_cents":
            assert all(type(value) is int for row in matrix for value in row)

    utilization = call("utilization", "GET", "/api/v1/analytics/utilization", params={"start": "2026-06-01", "end": "2026-06-30", "page_size": 2})
    validate_page(utilization, {"garment_id", "garment_code", "type_name", "rented_days", "available_days", "utilization"}, "Page<UtilizationItem>")

    forecast = call("forecast", "GET", "/api/v1/analytics/forecast", params={"type_id": 1, "horizon": 4})
    validate_object(forecast, {"type_id", "type_name", "horizon", "model", "mae", "smape", "available_stock", "predicted_shortage", "points", "revision", "generated_at"}, "ForecastResponse")
    assert len(forecast["points"]) == 4 and len(forecast["history"]) == 158
    for index, point in enumerate(forecast["points"]):
        validate_object(point, {"week", "predicted_count", "lower_count", "upper_count"}, f"ForecastPoint[{index}]")
    for index, point in enumerate(forecast["history"]):
        validate_object(point, {"week", "actual_count"}, f"ForecastHistoryPoint[{index}]")

    associations = call("associations", "GET", "/api/v1/analytics/associations")
    validate_object(associations, {"min_support", "min_confidence", "items", "revision", "generated_at"}, "AssociationResponse")
    for index, rule in enumerate(associations["items"]):
        validate_object(rule, {"antecedents", "consequents", "support", "confidence", "lift"}, f"AssociationRule[{index}]")

    anomalies = call("anomalies", "GET", "/api/v1/analytics/anomalies", params={"start": "2023-07-01", "end": "2026-06-30", "metric": "order_count"})
    validate_object(anomalies, {"metric", "items", "revision", "generated_at"}, "AnomalyResponse")
    for index, item in enumerate(anomalies["items"]):
        validate_object(item, {"date", "metric", "actual", "baseline", "score", "reason"}, f"AnomalyItem[{index}]")
        assert math.isfinite(item["baseline"]) and math.isfinite(item["score"])

    for name, question, intent in [
        ("assistant_forecast", "未来四周哪些品类可能紧张", "forecast"),
        ("assistant_associations", "哪些品类经常一起出租", "associations"),
    ]:
        answer = call(name, "POST", "/api/v1/assistant/query", json={"question": question})
        validate_object(answer, {"answer", "intent", "filters", "chart_type", "chart_data", "trace", "revision"}, "AssistantResponse")
        assert answer["intent"] == intent and answer["chart_type"] in {"line", "bar", "table", "none"}
        require_keys(answer["trace"], {"reason"}, f"{name}.trace")

    with client.stream("GET", "/api/v1/events/stream") as stream:
        assert stream.status_code == 200
        assert stream.headers.get("cache-control") == "no-cache"
        records.append({"name": "events_stream", "method": "GET", "url": "/api/v1/events/stream", "expected_status": 200, "actual_status": stream.status_code, "elapsed_ms": 0, "response": {"cache_control": stream.headers.get("cache-control"), "x_accel_buffering": stream.headers.get("x-accel-buffering")}})

    exported = client.get("/api/v1/exports/orders.xlsx", params={"start": "2026-06-01", "end": "2026-06-30"})
    assert exported.status_code == 200
    export_path = output / "orders_2026-06-01_2026-06-30.xlsx"
    export_path.write_bytes(exported.content)
    workbook = load_workbook(export_path, data_only=True, read_only=True)
    assert workbook.sheetnames == ["订单", "订单明细"]
    assert workbook["订单"].max_row == 399 and workbook["订单明细"].max_row == 1129
    assert workbook["订单"]["I2"].data_type == "n" and workbook["订单"]["I2"].number_format == "0.00"
    records.append({"name": "orders_export", "method": "GET", "url": "/api/v1/exports/orders.xlsx?start=2026-06-01&end=2026-06-30", "expected_status": 200, "actual_status": exported.status_code, "elapsed_ms": 0, "response": {"bytes": len(exported.content), "order_rows": 398, "item_rows": 1128, "first_order_amount_yuan": workbook["订单"]["I2"].value, "money_number_format": workbook["订单"]["I2"].number_format}})
    workbook.close()

    error_cases = [
        ("error_400", "POST", "/api/v1/scan-events", 400, {"json": {"event_id": str(uuid4()), "code": "ZJ1.g00000001.invalid", "action": "RETURN", "occurred_at": datetime.now(timezone.utc).isoformat()}}),
        ("error_404", "GET", "/api/v1/orders/99999999", 404, {}),
        ("error_422", "GET", "/api/v1/garments?page_size=101", 422, {}),
    ]
    rented_id = next(item["garment_id"] for item in call("garments_rented_for_409", "GET", "/api/v1/garments?status=RENTED&page_size=1")["items"])
    now = datetime.now(timezone.utc)
    error_cases.append(("error_409", "POST", "/api/v1/orders", 409, {"json": {"customer_name": "P12冲突检测", "phone": "P12-NO-WRITE", "rented_at": now.isoformat(), "due_at": (now + timedelta(days=1)).isoformat(), "garment_ids": [rented_id]}}))
    for name, method, url, expected, kwargs in error_cases:
        error = call(name, method, url, expected, **kwargs)
        require_keys(error, {"code", "message", "details"}, name)
        assert isinstance(error["code"], str) and isinstance(error["message"], str) and isinstance(error["details"], dict)

    report = {
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "database": "MySQL 26.10.0, full teammate CSV import",
        "frontend_types_source": "frontend/src/types/api.ts",
        "matrix_shapes": matrix_shapes,
        "money_unit": "integer cents; XLSX numeric yuan with 0.00 format",
        "requests": records,
        "passed": True,
    }
    write_json(output / "api-smoke-and-contract.json", report)
    return report


def run_algorithms(output: Path) -> None:
    forecast_rows: list[dict[str, Any]] = []
    candidate_rows: list[dict[str, Any]] = []
    origins_evidence: dict[str, Any] | None = None
    with SessionLocal() as session:
        garment_types = list(session.scalars(select(GarmentType).order_by(GarmentType.type_id)))
        for garment_type in garment_types:
            started = perf_counter()
            response = get_forecast(session, type_id=garment_type.type_id, horizon=4)
            elapsed_ms = (perf_counter() - started) * 1000
            weeks, counts = _weekly_history(session, garment_type.type_id)
            result = forecast_series(counts, horizon=4)
            forecast_rows.append({
                "type_id": garment_type.type_id,
                "category": garment_type.type_name,
                "model": response.model,
                "mae": response.mae,
                "smape": response.smape,
                "elapsed_ms": round(elapsed_ms, 3),
                "available_stock": response.available_stock,
                "predicted_shortage": response.predicted_shortage,
            })
            for model, metrics in (result.backtest.metrics if result.backtest else {}).items():
                candidate_rows.append({"category": garment_type.type_name, "model": model, "mae": round(metrics.mae, 6), "smape": round(metrics.smape, 6)})
            origins = rolling_origins(len(counts))
            folds = []
            for train_end in origins:
                folds.append({
                    "training_first_week": weeks[0].isoformat(),
                    "training_last_week": weeks[train_end - 1].isoformat(),
                    "validation_first_week": weeks[train_end].isoformat(),
                    "validation_last_week": weeks[train_end + BACKTEST_HORIZON - 1].isoformat(),
                    "training_points": train_end,
                    "validation_points": BACKTEST_HORIZON,
                    "no_leakage": weeks[train_end - 1] < weeks[train_end],
                })
            if origins_evidence is None:
                origins_evidence = {"history_weeks": len(weeks), "rolling_origins": folds}
            assert all(fold["no_leakage"] for fold in folds)

        association_started = perf_counter()
        association_response = get_associations(session, min_support=0.02, min_confidence=0.3, limit=100)
        association_elapsed_ms = (perf_counter() - association_started) * 1000
        rules = [rule.model_dump(mode="json") for rule in association_response.items]
        targets = [("汉服", "配饰"), ("民族服装", "配饰"), ("礼服", "配饰"), ("儿童演出服", "道具")]
        target_rows = []
        for antecedent, consequent in targets:
            matched = next((rule for rule in rules if rule["antecedents"] == [antecedent] and rule["consequents"] == [consequent]), None)
            assert matched is not None, f"目标规则缺失：{antecedent}→{consequent}"
            target_rows.append(matched)

        ground_truth_path = Path(__file__).parents[2] / "zhiji-data-v1/generated_data/validation_ground_truth.json"
        ground_truth = json.loads(ground_truth_path.read_text(encoding="utf-8"))
        anomaly_results = {}
        anomaly_comparison = []
        for metric in ["order_count", "revenue_cents", "rental_count"]:
            started = perf_counter()
            response = get_anomalies(session, start=date(2023, 7, 1), end=date(2026, 6, 30), metric=metric)
            elapsed_ms = (perf_counter() - started) * 1000
            items = [item.model_dump(mode="json") for item in response.items]
            anomaly_results[metric] = {"elapsed_ms": round(elapsed_ms, 3), "count": len(items), "items": items}
            detected_dates = {item["date"] for item in items}
            for injected in ground_truth["injected_anomalies"]:
                anomaly_comparison.append({
                    "date": injected["date"],
                    "kind": injected["kind"],
                    "metric": metric,
                    "detected": injected["date"] in detected_dates,
                    "result": next((item for item in items if item["date"] == injected["date"]), None),
                })

    with (output / "forecast-backtest.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(forecast_rows[0]))
        writer.writeheader()
        writer.writerows(forecast_rows)
    write_json(output / "forecast-backtest.json", {"method": "最后四个滚动起点，每次仅用起点前训练并预测后续4周；以sMAPE选模", "origins": origins_evidence, "selected_models": forecast_rows, "all_candidate_metrics": candidate_rows})
    write_json(output / "association-rules.json", {"elapsed_ms": round(association_elapsed_ms, 3), "min_support": 0.02, "min_confidence": 0.3, "target_rules": target_rows, "all_rules": rules})
    summary = {}
    for metric in anomaly_results:
        rows = [row for row in anomaly_comparison if row["metric"] == metric]
        summary[metric] = {"detected": sum(row["detected"] for row in rows), "missed": sum(not row["detected"] for row in rows), "total": len(rows), "hit_dates": [row["date"] for row in rows if row["detected"]], "missed_dates": [row["date"] for row in rows if not row["detected"]]}
    write_json(output / "anomalies.json", {"results": anomaly_results, "injected_comparison": anomaly_comparison, "summary": summary})


def run_explain(output: Path) -> None:
    start_at = datetime(2026, 6, 1)
    end_at = datetime(2026, 7, 1)
    queries = {
        "dashboard_30d": (
            "SELECT COUNT(DISTINCT ro.order_id), COUNT(oi.order_item_id), COALESCE(SUM(oi.subtotal_cents),0) "
            "FROM rental_orders ro LEFT JOIN order_items oi ON oi.order_id=ro.order_id "
            "WHERE ro.rented_at >= :start_at AND ro.rented_at < :end_at",
            {"start_at": start_at, "end_at": end_at},
        ),
        "trend_daily_30d": (
            "SELECT DATE(ro.rented_at) day, COUNT(DISTINCT ro.order_id), COUNT(oi.order_item_id), COALESCE(SUM(oi.subtotal_cents),0) "
            "FROM rental_orders ro LEFT JOIN order_items oi ON oi.order_id=ro.order_id "
            "WHERE ro.rented_at >= :start_at AND ro.rented_at < :end_at GROUP BY DATE(ro.rented_at) ORDER BY day",
            {"start_at": start_at, "end_at": end_at},
        ),
        "category_rank_30d": (
            "SELECT gt.type_id, gt.type_name, COUNT(DISTINCT ro.order_id) order_count, COUNT(ro.order_id) rental_count, COALESCE(SUM(CASE WHEN ro.order_id IS NOT NULL THEN oi.subtotal_cents ELSE 0 END),0) revenue_cents "
            "FROM garment_types gt LEFT JOIN garments g ON g.type_id=gt.type_id LEFT JOIN order_items oi ON oi.garment_id=g.garment_id "
            "LEFT JOIN rental_orders ro ON oi.order_id=ro.order_id AND ro.rented_at >= :start_at AND ro.rented_at < :end_at "
            "GROUP BY gt.type_id,gt.type_name ORDER BY rental_count DESC,gt.type_id LIMIT 10",
            {"start_at": start_at, "end_at": end_at},
        ),
        "forecast_weekly_full_history": (
            "SELECT DATE(ro.rented_at) day, COUNT(oi.order_item_id) FROM rental_orders ro "
            "JOIN order_items oi ON oi.order_id=ro.order_id JOIN garments g ON g.garment_id=oi.garment_id "
            "WHERE g.type_id=:type_id GROUP BY DATE(ro.rented_at) ORDER BY day",
            {"type_id": 1},
        ),
        "association_transactions": (
            "SELECT DISTINCT ro.order_id,gt.type_name FROM rental_orders ro JOIN order_items oi ON oi.order_id=ro.order_id "
            "JOIN garments g ON g.garment_id=oi.garment_id JOIN garment_types gt ON gt.type_id=g.type_id ORDER BY ro.order_id,gt.type_name",
            {},
        ),
        "garment_history": (
            "SELECT event_id,garment_id,order_id,event_type,occurred_at,detail_json FROM inventory_events WHERE garment_id=:garment_id ORDER BY occurred_at,event_id",
            {"garment_id": 1},
        ),
    }
    evidence = {"database": "MySQL 26.10.0", "queries": []}
    with SessionLocal() as session:
        evidence["server_version"] = session.scalar(text("SELECT VERSION()"))
        for name, (query, params) in queries.items():
            timings = []
            for _ in range(3):
                started = perf_counter()
                rows = session.execute(text(query), params).all()
                timings.append((perf_counter() - started) * 1000)
            explain_rows = session.execute(text(f"EXPLAIN {query}"), params).mappings().all()
            evidence["queries"].append({
                "name": name,
                "sql": query,
                "params": {key: value.isoformat() if isinstance(value, datetime) else value for key, value in params.items()},
                "result_rows_last_run": len(rows),
                "response_ms_three_runs": [round(value, 3) for value in timings],
                "explain": [{key: value for key, value in row.items()} for row in explain_rows],
            })
    write_json(output / "explain-and-timing.json", evidence)


def run_counts(output: Path) -> None:
    models = {"garment_types": GarmentType, "garments": Garment, "customers": Customer, "rental_orders": RentalOrder, "order_items": OrderItem, "inventory_events": InventoryEvent}
    with SessionLocal() as session:
        counts = {name: int(session.scalar(select(func.count()).select_from(model)) or 0) for name, model in models.items()}
    write_json(output / "data-counts-baseline.json", {"expected": BASELINE_COUNTS, "actual": counts, "passed": counts == BASELINE_COUNTS})
    assert counts == BASELINE_COUNTS


def main() -> None:
    parser = argparse.ArgumentParser(description="P12 只读 API、算法和 MySQL EXPLAIN 实测")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=Path(".runtime/p12/evidence"))
    parser.add_argument("--suite", choices=["counts", "api", "algorithms", "explain", "all"], default="all")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.suite in {"counts", "all"}:
        run_counts(args.output)
    if args.suite in {"api", "all"}:
        run_api(args.base_url, args.output)
    if args.suite in {"algorithms", "all"}:
        run_algorithms(args.output)
    if args.suite in {"explain", "all"}:
        run_explain(args.output)
    print(f"P12 {args.suite} 验证通过，证据目录：{args.output}")


if __name__ == "__main__":
    main()

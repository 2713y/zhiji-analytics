from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import load_workbook


def test_orders_export_contains_chinese_headers_details_and_yuan(client: TestClient) -> None:
    created = client.post(
        "/api/v1/orders",
        json={
            "customer_name": "测试剧团",
            "phone": "13800000000",
            "rented_at": "2026-12-22T10:00:00+08:00",
            "due_at": "2026-12-24T11:00:00+08:00",
            "garment_ids": [1, 4],
        },
    )
    assert created.status_code == 201

    response = client.get("/api/v1/exports/orders.xlsx?start=2026-12-22&end=2026-12-22")
    assert response.status_code == 200
    workbook = load_workbook(BytesIO(response.content), data_only=True)
    assert workbook.sheetnames == ["订单", "订单明细"]
    orders = workbook["订单"]
    items = workbook["订单明细"]
    assert [cell.value for cell in orders[1]] == [
        "订单ID", "订单编号", "客户ID", "客户姓名", "订单状态", "租出时间",
        "应还时间", "实际归还时间", "订单金额（元）", "创建时间",
    ]
    assert orders.max_row == 2
    assert orders.cell(2, 4).value == "测试剧团"
    assert orders.cell(2, 9).value == 900
    assert orders.cell(2, 9).number_format == "0.00"
    assert items.max_row == 3
    assert items.cell(1, 8).value == "日租金（元）"
    assert items.cell(1, 10).value == "小计（元）"
    assert [items.cell(2, column).value for column in (6, 7, 8, 9, 10)] == [
        "HF-000001", "汉服", 120, 3, 360,
    ]
    assert items.cell(3, 10).value == 540


def test_orders_export_validates_dates(client: TestClient) -> None:
    missing = client.get("/api/v1/exports/orders.xlsx")
    invalid = client.get("/api/v1/exports/orders.xlsx?start=2026-12-23&end=2026-12-22")
    assert missing.status_code == 422
    assert missing.json()["code"] == "VALIDATION_ERROR"
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "INVALID_DATE_RANGE"

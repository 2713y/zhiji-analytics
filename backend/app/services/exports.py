from datetime import date, datetime, time, timedelta
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.errors import BusinessError
from backend.app.models import Customer, Garment, GarmentType, OrderItem, RentalOrder

ORDER_HEADERS = [
    "订单ID",
    "订单编号",
    "客户ID",
    "客户姓名",
    "订单状态",
    "租出时间",
    "应还时间",
    "实际归还时间",
    "订单金额（元）",
    "创建时间",
]
ITEM_HEADERS = [
    "明细ID",
    "订单ID",
    "订单编号",
    "客户姓名",
    "服装ID",
    "服装编码",
    "服装品类",
    "日租金（元）",
    "租赁天数",
    "小计（元）",
]


def _finish_sheet(sheet: Worksheet, widths: list[int], money_columns: list[int]) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for column in money_columns:
        for row in range(2, sheet.max_row + 1):
            sheet.cell(row=row, column=column).number_format = "0.00"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def build_orders_workbook(session: Session, start: date, end: date) -> BytesIO:
    if start > end:
        raise BusinessError(
            422,
            "INVALID_DATE_RANGE",
            "开始日期不能晚于结束日期",
            {"start": start.isoformat(), "end": end.isoformat()},
        )
    start_at = datetime.combine(start, time.min)
    end_at = datetime.combine(end + timedelta(days=1), time.min)
    conditions = (RentalOrder.rented_at >= start_at, RentalOrder.rented_at < end_at)

    workbook = Workbook()
    orders_sheet = workbook.active
    orders_sheet.title = "订单"
    orders_sheet.append(ORDER_HEADERS)
    orders = session.execute(
        select(RentalOrder, Customer.customer_name)
        .join(Customer, RentalOrder.customer_id == Customer.customer_id)
        .where(*conditions)
        .order_by(RentalOrder.rented_at, RentalOrder.order_id)
    ).all()
    for order, customer_name in orders:
        orders_sheet.append(
            [
                order.order_id,
                order.order_no,
                order.customer_id,
                customer_name,
                order.status,
                _iso(order.rented_at),
                _iso(order.due_at),
                _iso(order.returned_at),
                order.total_cents / 100,
                _iso(order.created_at),
            ]
        )
    _finish_sheet(orders_sheet, [12, 24, 12, 24, 14, 26, 26, 26, 18, 26], [9])

    items_sheet = workbook.create_sheet("订单明细")
    items_sheet.append(ITEM_HEADERS)
    items = session.execute(
        select(OrderItem, RentalOrder.order_no, Customer.customer_name, Garment.garment_code, GarmentType.type_name)
        .join(RentalOrder, OrderItem.order_id == RentalOrder.order_id)
        .join(Customer, RentalOrder.customer_id == Customer.customer_id)
        .join(Garment, OrderItem.garment_id == Garment.garment_id)
        .join(GarmentType, Garment.type_id == GarmentType.type_id)
        .where(*conditions)
        .order_by(OrderItem.order_id, OrderItem.order_item_id)
    ).all()
    for item, order_no, customer_name, garment_code, type_name in items:
        items_sheet.append(
            [
                item.order_item_id,
                item.order_id,
                order_no,
                customer_name,
                item.garment_id,
                garment_code,
                type_name,
                item.daily_rent_cents / 100,
                item.rental_days,
                item.subtotal_cents / 100,
            ]
        )
    _finish_sheet(items_sheet, [12, 12, 24, 24, 12, 20, 20, 16, 14, 16], [8, 10])

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output

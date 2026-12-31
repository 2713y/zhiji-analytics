from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from backend.app.schemas.garments import ApiDateTime

OrderStatus = Literal["COMPLETED", "ACTIVE", "OVERDUE"]


class OrderCreateRequest(BaseModel):
    customer_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    phone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    rented_at: ApiDateTime
    due_at: ApiDateTime
    garment_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_order(self) -> "OrderCreateRequest":
        if len(self.garment_ids) != len(set(self.garment_ids)):
            raise ValueError("服装不能重复选择")
        if self.due_at <= self.rented_at:
            raise ValueError("应还时间必须晚于租出时间")
        return self


class OrderItemResponse(BaseModel):
    order_item_id: int
    order_id: int
    garment_id: int
    garment_code: str
    type_name: str
    daily_rent_cents: int
    rental_days: int
    subtotal_cents: int


class OrderBaseResponse(BaseModel):
    order_id: int
    order_no: str
    customer_id: int
    customer_name: str
    status: OrderStatus
    rented_at: ApiDateTime
    due_at: ApiDateTime
    returned_at: ApiDateTime | None
    total_cents: int
    created_at: ApiDateTime


class OrderListResponse(OrderBaseResponse):
    pass


class OrderResponse(OrderBaseResponse):
    items: list[OrderItemResponse]

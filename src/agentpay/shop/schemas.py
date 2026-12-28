from pydantic import BaseModel, ConfigDict, Field


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Quantity(Body):
    quantity: int = Field(strict=True, ge=1, le=20)


class Paid(Body):
    payment_id: str = Field(min_length=1, max_length=64)
    total_cents: int = Field(strict=True, gt=0)
    currency: str = Field(min_length=3, max_length=3)


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    price_cents: int


class Line(BaseModel):
    product_id: str
    name: str
    unit_price_cents: int
    quantity: int


class CartOut(BaseModel):
    """Prices here are today's. They are fixed only when the cart is locked."""

    id: str
    locked: bool
    lines: list[Line]
    total_cents: int
    currency: str


class OrderOut(BaseModel):
    id: str
    cart_id: str
    lines: list[Line]
    total_cents: int
    currency: str
    content_hash: str
    status: str
    payment_id: str | None

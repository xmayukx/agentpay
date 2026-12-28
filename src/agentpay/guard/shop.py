"""Reads an order from the Shop, and believes nothing it can work out for itself."""

from typing import Annotated

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agentpay.cart_hash import content_hash

Count = Annotated[int, Field(ge=1, le=1000)]
Money = Annotated[int, Field(ge=0, le=10**10)]


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    product_id: str = Field(max_length=64)
    name: str = Field(max_length=200)
    unit_price_cents: Money
    quantity: Count


class Order(BaseModel):
    model_config = ConfigDict(strict=True)

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    cart_id: str
    lines: list[Line] = Field(min_length=1, max_length=100)
    total_cents: int = Field(gt=0, le=10**12)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    content_hash: str = Field(max_length=64)

    @model_validator(mode="after")
    def adds_up(self):
        lines = [line.model_dump() for line in self.lines]
        if self.total_cents != sum(x["unit_price_cents"] * x["quantity"] for x in lines):
            raise ValueError("the total is not the sum of the lines")
        if self.content_hash != content_hash(self.cart_id, lines, self.total_cents, self.currency):
            raise ValueError("the fingerprint does not match the contents")
        return self


class ShopUnavailable(Exception):
    pass


class CartRefused(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


async def lock_cart(client: httpx.AsyncClient, key: str, cart_id: str) -> Order:
    """Fix the cart's contents and price. `cart_id` must already be a well-formed id."""
    try:
        reply = await client.post(
            f"/carts/{cart_id}/lock", headers={"Authorization": f"Bearer {key}"}
        )
        if reply.status_code in (404, 409):
            raise CartRefused(reply.status_code, str(reply.json().get("detail", ""))[:300])
        if reply.status_code != 200:
            raise ShopUnavailable(f"The shop answered {reply.status_code}")
        order = Order.model_validate(reply.json())
    except httpx.HTTPError:
        raise ShopUnavailable("The shop did not answer") from None
    except (ValueError, AttributeError, ValidationError):
        raise ShopUnavailable("The shop's order does not add up") from None
    if order.cart_id != cart_id:
        raise ShopUnavailable("The shop answered about another cart")
    return order


async def mark_paid(
    client: httpx.AsyncClient, key: str, order_id: str, payment: dict
) -> str | None:
    """None once the Shop has it, else what went wrong. The Shop accepts a repeat."""
    try:
        reply = await client.post(
            f"/orders/{order_id}/paid",
            json=payment,
            headers={"Authorization": f"Bearer {key}"},
        )
    except httpx.HTTPError:
        return "the shop did not answer"
    return None if reply.status_code == 200 else f"the shop answered {reply.status_code}"

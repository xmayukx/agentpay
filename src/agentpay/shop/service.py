"""Shop rules. Every change to a cart or an order first locks its row, so that two requests
queue up instead of racing. The caller commits."""

import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.shop.models import CURRENCY, Cart, CartItem, Order, Product, utcnow

MAX_PRODUCTS_PER_CART = 20


async def get_cart(session: AsyncSession, cart_id: str, *, lock: bool = False) -> Cart:
    # populate_existing: another request may have locked a cart this session already holds.
    query = select(Cart).where(Cart.id == cart_id).execution_options(populate_existing=True)
    cart = (await session.execute(query.with_for_update() if lock else query)).scalar_one_or_none()
    if cart is None:
        raise HTTPException(404, "No such cart")
    return cart


async def cart_lines(session: AsyncSession, cart_id: str) -> tuple[list[dict], list[str]]:
    """The cart's lines at current prices, and the ids of any no longer on sale."""
    rows = (
        await session.execute(
            select(CartItem, Product)
            .join(Product, Product.id == CartItem.product_id)
            .where(CartItem.cart_id == cart_id)
            .order_by(Product.id)
        )
    ).all()
    lines = [
        {
            "product_id": product.id,
            "name": product.name,
            "unit_price_cents": product.price_cents,
            "quantity": item.quantity,
        }
        for item, product in rows
    ]
    return lines, [product.id for _, product in rows if not product.active]


def total_of(lines: list[dict]) -> int:
    return sum(line["unit_price_cents"] * line["quantity"] for line in lines)


async def _editable(session: AsyncSession, cart_id: str) -> Cart:
    cart = await get_cart(session, cart_id, lock=True)
    if cart.locked:
        raise HTTPException(409, "The cart is locked; start a new one")
    return cart


async def set_item(session: AsyncSession, cart_id: str, product_id: str, quantity: int) -> None:
    await _editable(session, cart_id)
    product = await session.get(Product, product_id)
    if product is None or not product.active:
        raise HTTPException(404, "No such product")
    item = await session.get(CartItem, (cart_id, product_id))
    if item is not None:
        item.quantity = quantity
        return
    lines, _ = await cart_lines(session, cart_id)
    if len(lines) >= MAX_PRODUCTS_PER_CART:
        raise HTTPException(409, "The cart is full")
    session.add(CartItem(cart_id=cart_id, product_id=product_id, quantity=quantity))


async def remove_item(session: AsyncSession, cart_id: str, product_id: str) -> None:
    await _editable(session, cart_id)
    await session.execute(
        delete(CartItem).where(CartItem.cart_id == cart_id, CartItem.product_id == product_id)
    )


def content_hash(cart_id: str, lines: list[dict], total: int, currency: str) -> str:
    """One fingerprint of exactly what is being bought. Approvals will sign it."""
    content = {"cart_id": cart_id, "currency": currency, "lines": lines, "total_cents": total}
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


async def order_for(session: AsyncSession, cart_id: str) -> Order:
    return (await session.execute(select(Order).where(Order.cart_id == cart_id))).scalar_one()


async def lock_cart(session: AsyncSession, cart_id: str) -> Order:
    """Fix the contents and price. Asking again returns the same order."""
    cart = await get_cart(session, cart_id, lock=True)
    if cart.locked:
        return await order_for(session, cart_id)
    lines, withdrawn = await cart_lines(session, cart_id)
    if not lines:
        raise HTTPException(409, "The cart is empty")
    if withdrawn:
        raise HTTPException(409, f"No longer on sale: {', '.join(withdrawn)}")
    total = total_of(lines)
    order = Order(
        cart_id=cart_id,
        lines=lines,
        total_cents=total,
        currency=CURRENCY,
        content_hash=content_hash(cart_id, lines, total, CURRENCY),
    )
    cart.locked = True
    session.add(order)
    await session.flush()
    return order


async def get_order(session: AsyncSession, order_id: str, *, lock: bool = False) -> Order:
    query = select(Order).where(Order.id == order_id)
    order = (await session.execute(query.with_for_update() if lock else query)).scalar_one_or_none()
    if order is None:
        raise HTTPException(404, "No such order")
    return order


async def mark_paid(
    session: AsyncSession, order_id: str, payment_id: str, total_cents: int, currency: str
) -> Order:
    order = await get_order(session, order_id, lock=True)
    if (total_cents, currency) != (order.total_cents, order.currency):
        raise HTTPException(409, "The amount paid is not the order's total")
    if order.payment_id == payment_id:
        return order  # told twice
    if order.payment_id is not None:
        raise HTTPException(409, "The order is already paid by another payment")
    order.payment_id, order.paid_at = payment_id, utcnow()
    try:
        await session.flush()
    except IntegrityError:
        raise HTTPException(409, "That payment already paid another order") from None
    return order

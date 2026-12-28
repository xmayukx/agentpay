from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.shop import service
from agentpay.shop.auth import require
from agentpay.shop.models import CURRENCY, Cart, Order, Product
from agentpay.shop.schemas import CartOut, OrderOut, Paid, ProductOut, Quantity


async def no_nul_characters(request: Request) -> None:
    """Postgres cannot store them, and would answer with a server error."""
    values = [*request.path_params.values(), *request.query_params.values()]
    if any("\x00" in value for value in values):
        raise HTTPException(422, "NUL characters are not allowed")


router = APIRouter(dependencies=[Depends(no_nul_characters)])
ANYONE = [Depends(require("agent", "guard"))]
AGENT = [Depends(require("agent"))]
GUARD = [Depends(require("guard"))]


async def session(request: Request):
    async with request.app.state.sessionmaker() as s:
        yield s


Db = Annotated[AsyncSession, Depends(session)]


async def cart_out(db: AsyncSession, cart: Cart) -> dict:
    if cart.locked:  # what was locked, never today's prices
        order = await service.order_for(db, cart.id)
        lines, total = order.lines, order.total_cents
    else:
        lines, _ = await service.cart_lines(db, cart.id)
        total = service.total_of(lines)
    return {
        "id": cart.id,
        "locked": cart.locked,
        "lines": lines,
        "total_cents": total,
        "currency": CURRENCY,
    }


def order_out(order: Order) -> dict:
    return {
        "id": order.id,
        "cart_id": order.cart_id,
        "lines": order.lines,
        "total_cents": order.total_cents,
        "currency": order.currency,
        "content_hash": order.content_hash,
        "status": "paid" if order.payment_id else "awaiting_payment",
        "payment_id": order.payment_id,
    }


# Open to anyone, like any shop window. Carts and orders still need a key.
@router.get("/products", response_model=list[ProductOut])
async def search_products(
    db: Db,
    q: Annotated[str | None, Query(max_length=100)] = None,
    max_price_cents: Annotated[int | None, Query(ge=1, le=10**12)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    query = select(Product).where(Product.active)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        query = query.where(
            or_(
                *(
                    column.ilike(like, escape="\\")
                    for column in (Product.name, Product.description, Product.category)
                )
            )
        )
    if max_price_cents:
        query = query.where(Product.price_cents <= max_price_cents)
    return (
        await db.execute(query.order_by(Product.price_cents, Product.id).limit(limit))
    ).scalars()


@router.post("/carts", status_code=201, response_model=CartOut, dependencies=AGENT)
async def create_cart(db: Db):
    cart = Cart()
    db.add(cart)
    await db.commit()
    return await cart_out(db, cart)


@router.get("/carts/{cart_id}", response_model=CartOut, dependencies=ANYONE)
async def read_cart(db: Db, cart_id: str):
    return await cart_out(db, await service.get_cart(db, cart_id))


@router.put("/carts/{cart_id}/items/{product_id}", response_model=CartOut, dependencies=AGENT)
async def put_item(db: Db, cart_id: str, product_id: str, body: Quantity):
    await service.set_item(db, cart_id, product_id, body.quantity)
    await db.commit()
    return await cart_out(db, await service.get_cart(db, cart_id))


@router.delete("/carts/{cart_id}/items/{product_id}", response_model=CartOut, dependencies=AGENT)
async def delete_item(db: Db, cart_id: str, product_id: str):
    await service.remove_item(db, cart_id, product_id)
    await db.commit()
    return await cart_out(db, await service.get_cart(db, cart_id))


@router.post("/carts/{cart_id}/lock", response_model=OrderOut, dependencies=GUARD)
async def lock(db: Db, cart_id: str):
    order = await service.lock_cart(db, cart_id)
    await db.commit()
    return order_out(order)


@router.get("/orders/{order_id}", response_model=OrderOut, dependencies=ANYONE)
async def read_order(db: Db, order_id: str):
    return order_out(await service.get_order(db, order_id))


@router.post("/orders/{order_id}/paid", response_model=OrderOut, dependencies=GUARD)
async def paid(db: Db, order_id: str, body: Paid):
    order = await service.mark_paid(db, order_id, body.payment_id, body.total_cents, body.currency)
    await db.commit()
    return order_out(order)

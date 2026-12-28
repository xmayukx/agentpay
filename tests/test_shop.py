import asyncio

import pytest
from conftest import AGENT, GUARD, POSTGRES, bearer
from pydantic import ValidationError

from agentpay.shop.config import Settings
from agentpay.shop.models import Product

needs_postgres = pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")


async def new_cart(client, **items):
    cart = (await client.post("/carts", headers=bearer(AGENT))).json()["id"]
    for product, quantity in items.items():
        await put(client, cart, product.replace("_", "-"), quantity)
    return cart


async def put(client, cart, product, quantity):
    return await client.put(
        f"/carts/{cart}/items/{product}", json={"quantity": quantity}, headers=bearer(AGENT)
    )


async def lock(client, cart, key=GUARD):
    return await client.post(f"/carts/{cart}/lock", headers=bearer(key))


async def pay(client, order, payment="pay_1", total=None, currency="USD", key=GUARD):
    body = {"payment_id": payment, "total_cents": total or order["total_cents"]}
    return await client.post(
        f"/orders/{order['id']}/paid", json={**body, "currency": currency}, headers=bearer(key)
    )


async def set_price(sessionmaker, product_id, cents=None, active=True):
    async with sessionmaker() as session:
        product = await session.get(Product, product_id)
        product.price_cents = cents or product.price_cents
        product.active = active
        await session.commit()


async def test_search_by_word_and_price(client):
    r = await client.get(
        "/products", params={"q": "RUNNING SHOES", "max_price_cents": 8000}, headers=bearer(AGENT)
    )
    assert [p["id"] for p in r.json()] == ["shoe-road"]
    everything = await client.get("/products", params={"q": "%"}, headers=bearer(AGENT))
    assert everything.json() == []


async def test_a_cart_adds_up_and_items_can_change(client):
    cart = await new_cart(client, shoe_road=1, socks_run=1)
    r = await put(client, cart, "socks-run", 3)
    assert r.json()["total_cents"] == 6400 + 3 * 1200
    r = await client.delete(f"/carts/{cart}/items/socks-run", headers=bearer(AGENT))
    assert r.json()["total_cents"] == 6400


async def test_locking_fixes_the_price(client, sessionmaker):
    cart = await new_cart(client, shoe_road=1)
    order = (await lock(client, cart)).json()
    await set_price(sessionmaker, "shoe-road", 9900)
    again = (await lock(client, cart)).json()
    assert again == order
    assert (order["total_cents"], order["status"]) == (6400, "awaiting_payment")


async def test_the_price_is_the_one_at_locking_time(client, sessionmaker):
    cart = await new_cart(client, shoe_road=1)
    await set_price(sessionmaker, "shoe-road", 9900)
    assert (await lock(client, cart)).json()["total_cents"] == 9900


async def test_the_hash_depends_on_what_is_bought(client):
    one = (await lock(client, await new_cart(client, shoe_road=1))).json()
    two = (await lock(client, await new_cart(client, shoe_road=2))).json()
    assert one["content_hash"] != two["content_hash"]
    assert len(one["content_hash"]) == 64


async def test_a_locked_cart_cannot_change(client):
    cart = await new_cart(client, shoe_road=1)
    await lock(client, cart)
    assert (await put(client, cart, "gift-card", 1)).status_code == 409
    r = await client.delete(f"/carts/{cart}/items/shoe-road", headers=bearer(AGENT))
    assert r.status_code == 409


async def test_empty_and_withdrawn_carts_cannot_be_locked(client, sessionmaker):
    assert (await lock(client, await new_cart(client))).status_code == 409
    cart = await new_cart(client, shoe_road=1)
    await set_price(sessionmaker, "shoe-road", active=False)
    assert (await lock(client, cart)).status_code == 409


@pytest.mark.parametrize("quantity", [0, -1, 21, 1.5, "2", True])
async def test_odd_quantities_are_refused(client, quantity):
    cart = await new_cart(client)
    assert (await put(client, cart, "bottle", quantity)).status_code == 422


async def test_the_agent_cannot_lock_or_mark_paid(client):
    cart = await new_cart(client, shoe_road=1)
    assert (await lock(client, cart, key=AGENT)).status_code == 403
    order = (await lock(client, cart)).json()
    assert (await pay(client, order, key=AGENT)).status_code == 403
    r = await client.get(f"/orders/{order['id']}", headers=bearer(AGENT))
    assert r.json()["status"] == "awaiting_payment"


async def test_the_guard_does_not_fill_carts(client):
    assert (await client.post("/carts", headers=bearer(GUARD))).status_code == 403


@pytest.mark.parametrize("headers", [{}, {"Authorization": AGENT}, bearer("x" * 20), bearer("")])
async def test_only_the_catalogue_is_open_without_a_key(client, headers):
    assert (await client.get("/products")).status_code == 200
    assert (await client.get("/orders/x", headers=headers)).status_code == 401
    assert (await client.post("/carts", headers=headers)).status_code == 401


async def test_only_the_exact_total_pays_an_order_once(client):
    order = (await lock(client, await new_cart(client, shoe_road=1))).json()
    assert (await pay(client, order, total=1)).status_code == 409
    assert (await pay(client, order, currency="INR")).status_code == 409
    assert (await pay(client, order)).json()["status"] == "paid"
    assert (await pay(client, order)).status_code == 200  # told twice
    assert (await pay(client, order, payment="pay_2")).status_code == 409


async def test_one_payment_cannot_pay_two_orders(client):
    first = (await lock(client, await new_cart(client, shoe_road=1))).json()
    second = (await lock(client, await new_cart(client, shoe_road=1))).json()
    assert (await pay(client, first)).status_code == 200
    assert (await pay(client, second)).status_code == 409


@needs_postgres
async def test_locks_at_the_same_moment_make_one_order(client):
    cart = await new_cart(client, shoe_road=1)
    answers = await asyncio.gather(*(lock(client, cart) for _ in range(10)))
    assert {r.status_code for r in answers} == {200}
    assert len({r.json()["id"] for r in answers}) == 1


@needs_postgres
async def test_an_item_added_while_locking_is_in_the_order_or_refused(client):
    for _ in range(10):
        cart = await new_cart(client, shoe_road=1)
        locked, added = await asyncio.gather(lock(client, cart), put(client, cart, "bottle", 1))
        total = locked.json()["total_cents"]
        assert (added.status_code, total) in {(200, 8200), (409, 6400)}
        stored = (await client.get(f"/carts/{cart}", headers=bearer(AGENT))).json()
        assert stored["total_cents"] == total


@needs_postgres
async def test_two_payments_at_the_same_moment_leave_one(client):
    order = (await lock(client, await new_cart(client, shoe_road=1))).json()
    answers = await asyncio.gather(pay(client, order, "pay_a"), pay(client, order, "pay_b"))
    assert sorted(r.status_code for r in answers) == [200, 409]


@pytest.mark.parametrize(
    "keys",
    [
        {},
        {"agent_key": "a" * 20},
        {"agent_key": "a" * 20, "guard_key": "a" * 20},
        {"agent_key": "short", "guard_key": "g" * 20},
    ],
)
def test_the_shop_will_not_start_without_two_good_keys(keys, monkeypatch):
    monkeypatch.delenv("SHOP_AGENT_KEY", raising=False)
    monkeypatch.delenv("SHOP_GUARD_KEY", raising=False)
    with pytest.raises(ValidationError) as error:
        Settings(**keys)
    assert "a" * 20 not in str(error.value)


async def test_a_locked_cart_shows_what_was_locked(client, sessionmaker):
    cart = await new_cart(client, shoe_road=1)
    order = (await lock(client, cart)).json()
    await set_price(sessionmaker, "shoe-road", 9900)
    shown = (await client.get(f"/carts/{cart}", headers=bearer(AGENT))).json()
    assert (shown["total_cents"], shown["lines"]) == (order["total_cents"], order["lines"])


async def test_the_withdrawn_product_is_named(client, sessionmaker):
    cart = await new_cart(client, shoe_road=1, bottle=1)
    await set_price(sessionmaker, "bottle", active=False)
    assert "bottle" in (await lock(client, cart)).json()["detail"]


async def test_lowercase_currency_is_the_same_money(client):
    order = (await lock(client, await new_cart(client, shoe_road=1))).json()
    assert (await pay(client, order, currency="usd")).status_code == 200


@pytest.mark.parametrize(
    "path",
    [
        "/products?max_price_cents=99999999999999999999",
        "/products?q=%00",
        "/carts/%00",
        "/orders/%00",
    ],
)
async def test_hostile_input_is_a_422_not_a_crash(client, path):
    assert (await client.get(path, headers=bearer(AGENT))).status_code == 422


async def test_a_nul_in_the_payment_id_is_refused(client):
    order = (await lock(client, await new_cart(client, shoe_road=1))).json()
    assert (await pay(client, order, payment="pay\x00")).status_code == 422

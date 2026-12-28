import asyncio
import json

import httpx
import pytest
from conftest import AGENT, POSTGRES, bearer
from sqlalchemy import select
from test_guard_accounts import guard, guard_db  # noqa: F401  (fixtures)
from test_guard_checkout import ask, mandate, world  # noqa: F401  (fixtures)

from agentpay.guard.models import Checkout


class FakeConduit(httpx.AsyncBaseTransport):
    """Behaves as Conduit does where the Guard depends on it: one payment per create key,
    a repeat answered with the first reply, and states that only move forward."""

    def __init__(self):
        self.payments, self.replies, self.captures = {}, {}, 0
        self.outcome = "authorized"  # what creating a payment leads to
        self.lose_reply_to = set()  # "create" or "capture": it happens, the answer is lost
        self.refuse = set()  # "create" or "capture": 502, nothing happens
        self.seen = []

    async def handle_async_request(self, request):
        assert request.headers["Authorization"] == "Bearer conduit-key-for-tests"
        path, key = request.url.path, request.headers.get("Idempotency-Key")
        operation = "get"
        if request.method == "POST":
            operation = "capture" if path.endswith("/capture") else "create"
            assert key, "every change carries an idempotency key"
        self.seen.append(operation)
        if operation in self.refuse:
            return httpx.Response(502, json={"detail": "not confirmed"})
        if key in self.replies:
            reply = self.replies[key]
        elif operation == "create":
            body = json.loads(request.content)
            payment_id = f"pay_{len(self.payments)}"
            self.payments[payment_id] = body | {"id": payment_id, "status": self.outcome}
            reply = self.replies[key] = dict(self.payments[payment_id])
        elif operation == "capture":
            payment = self.payments[path.split("/")[2]]
            assert payment["status"] == "authorized"
            payment["status"], self.captures = "captured", self.captures + 1
            reply = self.replies[key] = dict(payment)
        else:
            reply = dict(self.payments[path.split("/")[2]])
        if operation in self.lose_reply_to:
            raise httpx.ReadTimeout("the reply was lost")
        return httpx.Response(200, json=reply)


async def states(world):  # noqa: F811
    async with world.guard_db() as s:
        return [(r.state, r.shop_told) for r in (await s.execute(select(Checkout))).scalars()]


async def order_of(world, cart):  # noqa: F811
    order_id = (await world.shop.post(f"/carts/{cart}/lock", headers=GUARD_KEY)).json()["id"]
    return (await world.shop.get(f"/orders/{order_id}", headers=bearer(AGENT))).json()


GUARD_KEY = bearer("guard-key-for-tests")


async def test_a_purchase_within_the_limits_is_paid_and_the_shop_told(world, guard):  # noqa: F811
    who, m = await mandate(guard)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    r = await ask(world.agent(conduit=conduit), m, cart)
    assert (r.json()["state"], r.json()["reasons"]) == ("paid", [])
    order = await order_of(world, cart)
    assert (order["status"], order["payment_id"]) == ("paid", "pay_0")
    assert conduit.payments["pay_0"]["amount"] == 6400
    events = [e["event"] for e in (await guard.get("/audit", headers=who["headers"])).json()]
    assert events[:2] == ["payment.captured", "checkout.decided"]


async def test_asking_about_a_paid_cart_charges_nothing_more(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    agent = world.agent(conduit=conduit)
    for _ in range(3):
        assert (await ask(agent, m, cart)).json()["state"] == "paid"
    assert (conduit.captures, conduit.seen) == (1, ["create", "get", "capture"])


@pytest.mark.parametrize("lost", ["create", "get", "capture"])
async def test_a_lost_reply_never_charges_twice(world, guard, lost):  # noqa: F811
    _, m = await mandate(guard, total_cents=8000)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    agent = world.agent(conduit=conduit)
    conduit.lose_reply_to = {lost}
    assert (await ask(agent, m, cart)).json()["state"] == "reserved"
    other = await ask(agent, m, await world.cart(shoe_road=1))
    assert other.json()["state"] == "refused"  # the money stays set aside while unsure
    conduit.lose_reply_to = set()
    assert (await ask(agent, m, cart)).json()["state"] == "paid"
    assert (len(conduit.payments), conduit.captures) == (1, 1)


@pytest.mark.parametrize("refused", ["create", "capture"])
async def test_an_error_from_conduit_frees_nothing(world, guard, refused):  # noqa: F811
    _, m = await mandate(guard)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    conduit.refuse = {refused}
    r = await ask(world.agent(conduit=conduit), m, cart)
    assert r.json()["state"] == "reserved"
    assert await states(world) == [("reserved", False)]


@pytest.mark.parametrize("outcome", ["failed", "canceled"])
async def test_a_definite_failure_frees_the_budget(world, guard, outcome):  # noqa: F811
    _, m = await mandate(guard, total_cents=8000)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    conduit.outcome = outcome
    agent = world.agent(conduit=conduit)
    r = await ask(agent, m, cart)
    assert (r.json()["state"], r.json()["reasons"]) == (
        "failed",
        ["The payment did not go through"],
    )
    conduit.outcome = "authorized"
    assert (await ask(agent, m, cart)).json()["state"] == "failed"  # that cart is finished
    assert (await ask(agent, m, await world.cart(shoe_road=1))).json()["state"] == "paid"


@pytest.mark.parametrize("status", ["created", "something-new"])
async def test_an_unfinished_payment_is_neither_paid_nor_freed(world, guard, status):  # noqa: F811
    _, m = await mandate(guard)
    conduit = FakeConduit()
    conduit.outcome = status
    r = await ask(world.agent(conduit=conduit), m, await world.cart(shoe_road=1))
    assert (r.json()["state"], conduit.captures) == ("reserved", 0)


async def test_a_payment_for_the_wrong_amount_is_not_captured(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    conduit.lose_reply_to = {"create"}
    agent = world.agent(conduit=conduit)
    await ask(agent, m, cart)
    conduit.lose_reply_to = set()
    for reply in conduit.replies.values():
        reply["id"] = "pay_0"
    conduit.payments["pay_0"]["amount"] = 999999
    assert (await ask(agent, m, cart)).json()["state"] == "reserved"
    assert conduit.captures == 0


async def test_the_shop_is_told_later_if_it_was_down(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)

    class NoPaidCalls(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            if request.url.path.endswith("/paid"):
                raise httpx.ConnectError("down")
            return await httpx.ASGITransport(app=world.shop_app).handle_async_request(request)

    half_down = httpx.AsyncClient(transport=NoPaidCalls(), base_url="http://shop")
    r = await ask(world.agent(conduit=conduit, shop=half_down), m, cart)
    assert r.json()["state"] == "paid"
    assert await states(world) == [("paid", False)]
    assert (await ask(world.agent(conduit=conduit), m, cart)).json()["state"] == "paid"
    assert await states(world) == [("paid", True)]
    assert conduit.captures == 1


@pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")
async def test_one_cart_asked_many_times_at_once_is_charged_once(world, guard):  # noqa: F811
    who, m = await mandate(guard)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    agent = world.agent(conduit=conduit)
    replies = await asyncio.gather(*(ask(agent, m, cart) for _ in range(10)))
    assert {r.json()["state"] for r in replies} <= {"reserved", "paid"}
    assert (await ask(agent, m, cart)).json()["state"] == "paid"
    assert (len(conduit.payments), conduit.captures) == (1, 1)
    events = [e["event"] for e in (await guard.get("/audit", headers=who["headers"])).json()]
    assert events.count("payment.captured") == 1

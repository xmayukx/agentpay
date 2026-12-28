import asyncio
import json
import os
from types import SimpleNamespace

import httpx
import pytest
from conftest import AGENT, GUARD, POSTGRES, bearer
from sqlalchemy import select, update
from test_guard_accounts import guard, guard_db  # noqa: F401  (fixtures)
from test_guard_mandates import signed, signer, submit, terms

from agentpay.guard import checkout
from agentpay.guard.agent_main import create_app
from agentpay.guard.config import AgentSettings
from agentpay.guard.models import Checkout, Mandate
from agentpay.shop.models import Product

CHECKOUT_KEY = "checkout-key-for-tests"
OPA = os.environ.get("TEST_OPA_URL")


def no_house_rules(request):
    return httpx.Response(200, json={"result": {"deny": []}})


class World:
    """The real Shop and the real checkout app, wired together without a network."""

    def __init__(self, shop_app, db):
        self.shop_app, self.guard_db = shop_app, db
        transport = httpx.ASGITransport(app=shop_app)
        self.shop = httpx.AsyncClient(transport=transport, base_url="http://shop")

    def agent(self, *, shop=None, policy=None, shop_key=GUARD, conduit=None):
        if policy is None:
            policy = (
                httpx.AsyncClient(base_url=OPA)
                if OPA
                else httpx.AsyncClient(
                    transport=httpx.MockTransport(no_house_rules), base_url="http://opa"
                )
            )
        # Unless a test says otherwise Conduit is down, and a purchase stays reserved.
        conduit = conduit or httpx.MockTransport(lambda request: httpx.Response(503))
        app = create_app(
            AgentSettings(agent_key=CHECKOUT_KEY, shop_key=shop_key),
            sessionmaker=self.guard_db,
            shop=shop or self.shop,
            policy=policy,
            conduit=httpx.AsyncClient(transport=conduit, base_url="http://conduit"),
        )
        transport = httpx.ASGITransport(app=app)
        return httpx.AsyncClient(transport=transport, base_url="http://guard")

    async def cart(self, **items):
        cart = (await self.shop.post("/carts", headers=bearer(AGENT))).json()["id"]
        for name, quantity in items.items():
            r = await self.shop.put(
                f"/carts/{cart}/items/{name.replace('_', '-')}",
                json={"quantity": quantity},
                headers=bearer(AGENT),
            )
            assert r.status_code == 200, r.text
        return cart


@pytest.fixture
async def world(client, guard_db):  # noqa: F811
    yield World(client._transport.app, guard_db)


async def mandate(guard, **changes):  # noqa: F811
    who = await signer(guard, changes.pop("email", "a@example.com"))
    r = await submit(guard, who, **changes)
    assert r.status_code == 201, r.text
    return who, r.json()["id"]


async def ask(agent, mandate_id, cart_id, key=CHECKOUT_KEY):
    body = {"mandate_id": mandate_id, "cart_id": cart_id}
    return await agent.post("/checkouts", json=body, headers=bearer(key))


async def test_an_order_within_the_limits_is_reserved(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    r = await ask(world.agent(), m, await world.cart(shoe_road=1))
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["total_cents"], r.json()["reasons"]) == (
        "reserved",
        6400,
        [],
    )


async def test_asking_again_reserves_nothing_more(world, guard):  # noqa: F811
    _, m = await mandate(guard, total_cents=10000)
    cart = await world.cart(shoe_road=1)
    agent = world.agent()
    first, again = await ask(agent, m, cart), await ask(agent, m, cart)
    assert first.json() == again.json()
    other = await ask(agent, m, await world.cart(socks_run=1))
    assert other.json()["state"] == "reserved"  # 3600 of 10000 is left, not less


async def test_over_one_order_needs_approval_and_holds_nothing(world, guard, guard_db):  # noqa: F811
    _, m = await mandate(guard)
    r = await ask(world.agent(), m, await world.cart(shoe_trail=1))
    assert r.json()["state"] == "approval_needed"
    assert "$96.00 is over the $80.00" in r.json()["reasons"][0]


async def test_over_the_budget_is_refused_with_the_reason(world, guard):  # noqa: F811
    _, m = await mandate(guard, total_cents=10000)
    agent = world.agent()
    await ask(agent, m, await world.cart(shoe_road=1))
    r = await ask(agent, m, await world.cart(shoe_road=1))
    assert r.json()["state"] == "refused"
    assert r.json()["reasons"] == ["$64.00 is more than the $36.00 left in the budget"]


async def test_a_shop_not_on_the_mandate_is_refused(world, guard):  # noqa: F811
    _, m = await mandate(guard, shops=["other-shop"])
    cart = await world.cart(shoe_road=1)
    r = await ask(world.agent(), m, cart)
    assert r.json()["state"] == "refused"
    assert r.json()["reasons"] == ["This shop is not on the mandate"]
    shown = await world.shop.get(f"/carts/{cart}", headers=bearer(AGENT))
    assert shown.json()["locked"] is False


async def test_a_revoked_mandate_is_refused_and_the_cart_stays_open(world, guard):  # noqa: F811
    who, m = await mandate(guard)
    await guard.post(f"/mandates/{m}/revoke", headers=who["headers"])
    cart = await world.cart(shoe_road=1)
    r = await ask(world.agent(), m, cart)
    assert r.json()["reasons"] == ["The mandate has been revoked"]
    assert (await world.shop.get(f"/carts/{cart}", headers=bearer(AGENT))).json()["locked"] is False


async def test_revoked_while_the_shop_was_answering(world, guard):  # noqa: F811
    who, m = await mandate(guard)

    class RevokeFirst(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            await guard.post(f"/mandates/{m}/revoke", headers=who["headers"])
            return await httpx.ASGITransport(app=world.shop_app).handle_async_request(request)

    slow = httpx.AsyncClient(transport=RevokeFirst(), base_url="http://shop")
    r = await ask(world.agent(shop=slow), m, await world.cart(shoe_road=1))
    assert (r.json()["state"], r.json()["reasons"]) == ("refused", ["The mandate has been revoked"])


async def test_the_agent_needs_its_own_key_and_may_name_only_ids(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    agent, cart = world.agent(), await world.cart(shoe_road=1)
    for key in ("", AGENT, GUARD):
        assert (await ask(agent, m, cart, key=key)).status_code == 401
    body = {"mandate_id": m, "cart_id": cart, "total_cents": 1}
    assert (
        await agent.post("/checkouts", json=body, headers=bearer(CHECKOUT_KEY))
    ).status_code == 422
    for bad in ("../orders", "cart_x/lock", "cart_" + "0" * 23 + "?"):
        assert (await ask(agent, m, bad)).status_code == 422


async def test_unknown_things_are_404(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    agent = world.agent()
    assert (await ask(agent, "mnd_" + "0" * 32, await world.cart())).status_code == 404
    assert (await ask(agent, m, "cart_" + "0" * 24)).status_code == 404


async def test_an_empty_cart_is_refused_with_the_shops_reason(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    r = await ask(world.agent(), m, await world.cart())
    assert (r.json()["state"], r.json()["reasons"]) == ("refused", ["The cart is empty"])


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500),
        httpx.Response(200, json={}),  # the policy is not loaded
        httpx.Response(200, json={"result": {}}),
        httpx.Response(200, json={"result": {"deny": "no"}}),
        httpx.Response(200, text="<html>"),
    ],
)
async def test_without_a_clear_policy_answer_nothing_is_reserved(world, guard, answer):  # noqa: F811
    _, m = await mandate(guard)
    broken = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: answer), base_url="http://opa"
    )
    r = await ask(world.agent(policy=broken), m, await world.cart(shoe_road=1))
    assert r.status_code == 503
    async with world.guard_db() as s:
        assert (await s.execute(select(Checkout))).first() is None


@pytest.mark.parametrize("change", [{"total_cents": 1}, {"cart_id": "cart_" + "0" * 24}])
async def test_a_shop_order_that_does_not_add_up_is_not_believed(world, guard, change):  # noqa: F811
    _, m = await mandate(guard)
    cart = await world.cart(shoe_road=1)
    honest = (await world.shop.post(f"/carts/{cart}/lock", headers=bearer(GUARD))).json()
    lying = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=honest | change)),
        base_url="http://shop",
    )
    assert (await ask(world.agent(shop=lying), m, cart)).status_code == 503


async def test_a_wrong_shop_key_is_an_outage_not_a_purchase(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    r = await ask(world.agent(shop_key="not-the-shops-key!!"), m, await world.cart(shoe_road=1))
    assert r.status_code == 503


@pytest.mark.skipif(not OPA, reason="needs Open Policy Agent (TEST_OPA_URL)")
@pytest.mark.parametrize(
    "items, reason",
    [
        ({"gift_card": 1}, "Gift cards cannot be bought by an agent"),
        ({"socks_run": 11}, "No more than 10 of one product: socks-run"),
    ],
)
async def test_house_rules_refuse_what_the_limits_would_allow(world, guard, items, reason):  # noqa: F811
    _, m = await mandate(guard, per_order_cents=50000, total_cents=50000)
    r = await ask(world.agent(), m, await world.cart(**items))
    assert (r.json()["state"], r.json()["reasons"]) == ("refused", [reason])


async def test_the_signed_total_is_what_counts_not_the_database(world, guard):  # noqa: F811
    _, m = await mandate(guard, per_order_cents=7000, total_cents=7000)
    async with world.guard_db() as s:
        row = await s.get(Mandate, m)
        await s.execute(update(Mandate).values(payload=row.payload.replace("7000", "90000")))
        await s.commit()
    r = await ask(world.agent(), m, await world.cart(shoe_road=1))
    assert r.json()["state"] == "refused" and "signature" in r.json()["reasons"][0]


@pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")
async def test_fifty_checkouts_at_once_never_overspend(world, guard):  # noqa: F811
    _, m = await mandate(guard, total_cents=20000)
    carts = [await world.cart(shoe_road=1) for _ in range(50)]
    agent = world.agent()
    replies = await asyncio.gather(*(ask(agent, m, cart) for cart in carts))
    states = [r.json()["state"] for r in replies]
    assert (states.count("reserved"), states.count("refused")) == (3, 47)  # 3 x $64 of $200


@pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")
async def test_one_cart_asked_many_times_at_once_is_reserved_once(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    cart = await world.cart(shoe_road=1)
    agent = world.agent()
    replies = await asyncio.gather(*(ask(agent, m, cart) for _ in range(20)))
    assert {r.json()["state"] for r in replies} == {"reserved"}
    async with world.guard_db() as s:
        assert len((await s.execute(select(Checkout))).all()) == 1


@pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")
async def test_one_cart_under_two_mandates_at_once_is_held_by_one(world, guard):  # noqa: F811
    who, first = await mandate(guard)
    second = "mnd_" + "2" * 32
    body = signed(who, json.dumps(terms(who, id=second)))
    assert (await guard.post("/mandates", json=body, headers=who["headers"])).status_code == 201
    cart = await world.cart(shoe_road=1)
    agent = world.agent()
    replies = await asyncio.gather(ask(agent, first, cart), ask(agent, second, cart))
    assert sorted(r.status_code for r in replies) == [200, 409]


async def test_a_price_change_after_the_lock_changes_nothing(world, guard, sessionmaker):  # noqa: F811
    _, m = await mandate(guard)
    cart = await world.cart(shoe_road=1)
    await world.shop.post(f"/carts/{cart}/lock", headers=bearer(GUARD))
    async with sessionmaker() as s:
        await s.execute(update(Product).values(price_cents=99999))
        await s.commit()
    assert (await ask(world.agent(), m, cart)).json()["total_cents"] == 6400


async def test_a_cart_waiting_for_approval_stays_with_its_mandate(world, guard):  # noqa: F811
    _, mine = await mandate(guard)
    _, theirs = await mandate(guard, email="b@example.com", id="mnd_" + "3" * 32)
    cart = await world.cart(shoe_trail=1)
    agent = world.agent()
    assert (await ask(agent, mine, cart)).json()["state"] == "approval_needed"
    assert (await ask(agent, theirs, cart)).status_code == 409
    assert (await ask(agent, mine, cart)).json()["state"] == "approval_needed"


@pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")
async def test_no_revocation_lands_halfway_through_a_reservation(world, guard, monkeypatch):  # noqa: F811
    who, m = await mandate(guard)
    real, seen = checkout.held, []

    async def revoke_meanwhile(session, mandate_id):
        url = f"/keys/{who['key_id']}/revoke"
        task = asyncio.create_task(guard.post(url, headers=who["headers"]))
        done, _ = await asyncio.wait({task}, timeout=0.5)
        seen.extend([task, bool(done)])
        return await real(session, mandate_id)

    monkeypatch.setattr(checkout, "held", revoke_meanwhile)
    r = await ask(world.agent(), m, await world.cart(shoe_road=1))
    task, finished_early = seen
    assert finished_early is False
    assert (await task).status_code == 200  # it goes through once the reservation is in
    # The payment step may then see the revocation, and rightly take no money.
    decision = (r.json()["state"], r.json()["reasons"])
    assert decision in [("reserved", []), ("failed", ["The signing key has been revoked"])]


def test_the_agent_key_may_not_be_the_shops_guard_key():
    with pytest.raises(ValueError, match="must all be different") as error:
        AgentSettings(agent_key=CHECKOUT_KEY, shop_key=CHECKOUT_KEY)
    assert CHECKOUT_KEY not in str(error.value)


def test_an_order_too_large_to_charge_is_refused_whatever_was_signed():
    terms = SimpleNamespace(
        shops=["demo-shop"], currency="USD", total_cents=10**8, per_order_cents=10**8
    )
    order = SimpleNamespace(currency="USD", total_cents=10**8)
    assert checkout.against_the_signed_limits(terms, order, "demo-shop", 0) == (
        "refused",
        [checkout.TOO_LARGE],
    )
    order.total_cents -= 1
    assert checkout.against_the_signed_limits(terms, order, "demo-shop", 0) == ("reserved", [])

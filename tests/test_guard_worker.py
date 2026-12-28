from datetime import timedelta

import httpx
import pytest
from conftest import GUARD
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_guard_accounts import guard, guard_db  # noqa: F401  (fixtures)
from test_guard_checkout import ask, mandate, world  # noqa: F401  (fixtures)
from test_guard_pay import FakeConduit

from agentpay.guard import worker
from agentpay.guard.conduit import Conduit
from agentpay.guard.config import PaymentSettings
from agentpay.guard.models import Checkout, utcnow

COMMITS_IN_A_PURCHASE = 9


class Crash(BaseException):
    """The process dies: nothing catches it, nothing after it runs."""


async def sweep(world, conduit, *, later=60):  # noqa: F811
    client = httpx.AsyncClient(transport=conduit, base_url="http://conduit")
    return await worker.sweep(
        world.guard_db,
        conduit=Conduit(client, "conduit-key-for-tests"),
        shop_client=world.shop,
        settings=PaymentSettings(shop_key=GUARD),
        now=utcnow() + timedelta(seconds=later),
    )


async def only_row(world):  # noqa: F811
    async with world.guard_db() as s:
        return (await s.execute(select(Checkout))).scalar_one_or_none()


async def left_hanging(world, guard):  # noqa: F811
    """A cart reserved while Conduit was answering with errors."""
    who, m = await mandate(guard)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    conduit.refuse = {"create"}
    assert (await ask(world.agent(conduit=conduit), m, cart)).json()["state"] == "reserved"
    conduit.refuse = set()
    return who, m, cart, conduit


async def test_it_finishes_a_reservation_nobody_asks_about_again(world, guard):  # noqa: F811
    _, _, cart, conduit = await left_hanging(world, guard)
    assert await sweep(world, conduit) == 1
    row = await only_row(world)
    assert (row.state, row.shop_told, conduit.captures) == ("paid", True, 1)
    assert await sweep(world, conduit, later=3600) == 0


async def test_a_new_checkout_is_left_alone_for_a_while(world, guard):  # noqa: F811
    _, _, _, conduit = await left_hanging(world, guard)
    assert await sweep(world, conduit, later=5) == 0


async def test_it_waits_longer_after_each_failure(world, guard):  # noqa: F811
    _, _, _, conduit = await left_hanging(world, guard)
    conduit.refuse = {"create"}
    assert await sweep(world, conduit, later=60) == 1
    assert await sweep(world, conduit, later=65) == 0  # 10 seconds after the first try
    assert await sweep(world, conduit, later=75) == 1
    assert (await only_row(world)).tries == 2
    assert worker.delay_after(50) == timedelta(seconds=300)


async def test_it_does_not_charge_for_a_revoked_mandate(world, guard):  # noqa: F811
    who, m, _, conduit = await left_hanging(world, guard)
    await guard.post(f"/mandates/{m}/revoke", headers=who["headers"])
    await sweep(world, conduit)
    assert ((await only_row(world)).state, conduit.captures) == ("failed", 0)


async def test_one_broken_cart_does_not_stop_the_others(world, guard, monkeypatch):  # noqa: F811
    _, m, first, conduit = await left_hanging(world, guard)
    second = await world.cart(socks_run=1)
    conduit.refuse = {"create"}
    await ask(world.agent(conduit=conduit), m, second)
    conduit.refuse = set()
    real = worker.pay.pay

    async def breaks_on_first(session, cart_id, **kwargs):
        if cart_id == first:
            raise RuntimeError("boom")
        return await real(session, cart_id, **kwargs)

    monkeypatch.setattr(worker.pay, "pay", breaks_on_first)
    assert await sweep(world, conduit) == 2
    assert conduit.captures == 1


class CrashingConduit(FakeConduit):
    """Dies just before, or just after, Conduit does one operation."""

    def __init__(self, operation, when):
        super().__init__()
        self.point = (operation, when)

    async def handle_async_request(self, request):
        path = request.url.path
        operation = "get" if request.method == "GET" else "create"
        if path.endswith("/capture"):
            operation = "capture"
        if self.point == (operation, "before"):
            self.point = None
            raise Crash
        reply = await super().handle_async_request(request)
        if self.point == (operation, "after"):
            self.point = None
            raise Crash
        return reply


async def survive(world, conduit, m, cart):  # noqa: F811
    """Ask once, dying wherever the test arranged, then let the worker tidy up."""
    try:
        await ask(world.agent(conduit=conduit), m, cart)
    except Crash:
        pass
    for hour in range(1, 4):
        await sweep(world, conduit, later=hour * 3600)


async def assert_one_charge_or_none(world, conduit, who, guard):  # noqa: F811
    row = await only_row(world)
    assert conduit.captures <= 1 and len(conduit.payments) <= 1
    if row is None:
        assert conduit.captures == 0  # died before anything was reserved
    else:
        assert (row.state, row.shop_told, conduit.captures) == ("paid", True, 1)
        events = [e["event"] for e in (await guard.get("/audit", headers=who["headers"])).json()]
        assert events.count("payment.captured") == 1


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("operation", ["create", "get", "capture"])
async def test_dying_around_any_conduit_call_ends_in_one_charge(world, guard, operation, when):  # noqa: F811
    who, m = await mandate(guard)
    conduit, cart = CrashingConduit(operation, when), await world.cart(shoe_road=1)
    await survive(world, conduit, m, cart)
    assert conduit.point is None, "the crash never happened"
    await assert_one_charge_or_none(world, conduit, who, guard)


@pytest.mark.parametrize("side", ["before", "after"])
@pytest.mark.parametrize("number", range(1, COMMITS_IN_A_PURCHASE + 2))
async def test_dying_around_any_commit_ends_in_one_charge_or_none(
    world,  # noqa: F811
    guard,  # noqa: F811
    monkeypatch,
    number,
    side,
):
    who, m = await mandate(guard)
    conduit, cart = FakeConduit(), await world.cart(shoe_road=1)
    real, count = AsyncSession.commit, 0

    async def commit(session):
        nonlocal count
        # The Shop shares the class: only the Guard's commits are counted.
        ours = session.bind is world.guard_db.kw["bind"]
        count += ours
        if ours and count == number and side == "before":
            await session.rollback()
            raise Crash
        await real(session)
        if ours and count == number and side == "after":
            raise Crash

    monkeypatch.setattr(AsyncSession, "commit", commit)
    crashed = False
    try:
        await ask(world.agent(conduit=conduit), m, cart)
    except Crash:
        crashed = True
    assert crashed == (number <= COMMITS_IN_A_PURCHASE)  # else the test proves nothing
    monkeypatch.setattr(AsyncSession, "commit", real)
    for hour in range(1, 4):
        await sweep(world, conduit, later=hour * 3600)
    row = await only_row(world)
    assert conduit.captures <= 1 and len(conduit.payments) <= 1
    if row is None:
        assert conduit.captures == 0
    else:
        assert (row.state, row.shop_told, conduit.captures) == ("paid", True, 1)

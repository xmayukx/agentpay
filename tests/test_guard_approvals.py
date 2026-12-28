import asyncio
import base64
import json
import time
from datetime import timedelta

import httpx
import pytest
from conftest import POSTGRES, bearer
from sqlalchemy import update
from test_guard_accounts import enrol, guard, guard_db, new_key  # noqa: F401  (fixtures)
from test_guard_checkout import CHECKOUT_KEY, ask, mandate, world  # noqa: F401  (fixtures)
from test_guard_mandates import signer
from test_guard_pay import FakeConduit
from test_guard_worker import only_row, sweep

from agentpay.guard import approvals, audit
from agentpay.guard.config import AuditSettings, Settings
from agentpay.guard.main import create_app
from agentpay.guard.models import Checkout, utcnow


async def waiting_order(world, guard, items=None, **limits):  # noqa: F811
    """A $96 pair of shoes, over the $80 for one order."""
    who, m = await mandate(guard, **limits)
    conduit, cart = FakeConduit(), await world.cart(**(items or {"shoe_trail": 1}))
    r = await ask(world.agent(conduit=conduit), m, cart)
    assert r.json()["state"] == "approval_needed", r.text
    [order] = (await guard.get("/approvals", headers=who["headers"])).json()
    return who, m, cart, conduit, order


def approval(who, order, **changes) -> dict:
    content = {
        "user_id": who["user_id"],
        "key_id": who["key_id"],
        "mandate_id": order["mandate_id"],
        "cart_id": order["cart_id"],
        "content_hash": order["content_hash"],
        "total_cents": order["total_cents"],
        "currency": order["currency"],
        "expires_at": int(time.time()) + 300,
    } | changes
    payload = json.dumps(content)
    signature = who["private"].sign(approvals.signed_message(payload))
    return {"payload": payload, "signature": base64.b64encode(signature).decode()}


async def approve(guard, who, cart, body):  # noqa: F811
    return await guard.post(f"/approvals/{cart}", json=body, headers=who["headers"])


async def test_you_are_shown_the_guards_copy_of_the_order(world, guard):  # noqa: F811
    _, _, cart, _, order = await waiting_order(world, guard)
    assert (order["cart_id"], order["total_cents"]) == (cart, 9600)
    assert order["lines"][0]["product_id"] == "shoe-trail"


async def test_an_approved_order_is_paid_by_the_worker_at_once(world, guard):  # noqa: F811
    who, _, cart, conduit, order = await waiting_order(world, guard)
    r = await approve(guard, who, cart, approval(who, order))
    assert (r.status_code, r.json()["state"]) == (200, "reserved"), r.text
    assert await sweep(world, conduit, later=0) == 1  # no waiting period
    assert ((await only_row(world)).state, conduit.captures) == ("paid", 1)
    events = [e["event"] for e in (await guard.get("/audit", headers=who["headers"])).json()]
    assert events[:2] == ["payment.captured", "approval.given"]
    async with world.guard_db() as s:
        assert await audit.verify(s, AuditSettings()) == []


async def test_an_approval_counts_once(world, guard):  # noqa: F811
    who, m, cart, conduit, order = await waiting_order(world, guard)
    body = approval(who, order)
    await approve(guard, who, cart, body)
    assert (await approve(guard, who, cart, body)).status_code == 200
    await sweep(world, conduit, later=0)
    assert (await approve(guard, who, cart, body)).json()["state"] == "paid"
    assert (await approve(guard, who, cart, approval(who, order))).status_code in (200, 409)
    assert (await ask(world.agent(conduit=conduit), m, cart)).json()["state"] == "paid"
    assert conduit.captures == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"total_cents": 100},
        {"content_hash": "0" * 64},
        {"cart_id": "cart_" + "0" * 24},
        {"mandate_id": "mnd_" + "9" * 32},
        {"user_id": "usr_" + "0" * 24},
        {"key_id": "key_" + "0" * 24},
        {"currency": "INR"},
        {"expires_at": 1},
        {"expires_at": int(time.time()) + 7200},
        {"note": "and anything else"},
    ],
)
async def test_an_approval_must_be_for_exactly_this_order(world, guard, changes):  # noqa: F811
    who, _, cart, _, order = await waiting_order(world, guard)
    r = await approve(guard, who, cart, approval(who, order, **changes))
    assert r.status_code == 422, r.text
    assert (await only_row(world)).state == "approval_needed"


async def test_a_mandate_signature_is_not_an_approval(world, guard):  # noqa: F811
    who, _, cart, _, order = await waiting_order(world, guard)
    body = approval(who, order)
    wrong = who["private"].sign(f"agentpay:mandate:v1:{body['payload']}".encode())
    body["signature"] = base64.b64encode(wrong).decode()
    assert (await approve(guard, who, cart, body)).status_code == 422


async def test_an_altered_stored_order_cannot_be_approved(world, guard):  # noqa: F811
    who, _, cart, _, order = await waiting_order(world, guard)
    lines = [order["lines"][0] | {"name": "Something cheaper looking"}]
    async with world.guard_db() as s:
        await s.execute(update(Checkout).values(lines=lines))
        await s.commit()
    r = await approve(guard, who, cart, approval(who, order))
    assert r.status_code == 422 and "fingerprint" in r.json()["detail"]


async def test_the_total_budget_still_holds(world, guard):  # noqa: F811
    who, m, cart, conduit, order = await waiting_order(world, guard, total_cents=10000)
    await ask(world.agent(conduit=conduit), m, await world.cart(shoe_road=1))
    r = await approve(guard, who, cart, approval(who, order))
    assert r.status_code == 409 and "left in the budget" in r.json()["detail"]


async def test_rejecting_is_final(world, guard):  # noqa: F811
    who, m, cart, conduit, order = await waiting_order(world, guard)
    r = await guard.post(f"/approvals/{cart}/reject", headers=who["headers"])
    assert r.json()["state"] == "rejected"
    again = await ask(world.agent(conduit=conduit), m, cart)
    assert (again.json()["state"], again.json()["reasons"]) == (
        "rejected",
        ["You rejected this order"],
    )
    assert (await approve(guard, who, cart, approval(who, order))).status_code == 409
    assert await sweep(world, conduit, later=3600) == 0


async def test_others_and_the_agent_cannot_see_or_decide(world, guard):  # noqa: F811
    who, _, cart, conduit, order = await waiting_order(world, guard)
    other, _ = await mandate(guard, email="b@example.com", id="mnd_" + "5" * 32)
    assert (await guard.get("/approvals", headers=other["headers"])).json() == []
    body = approval(who, order)
    assert (await approve(guard, other, cart, body)).status_code == 404
    r = await guard.post(f"/approvals/{cart}/reject", headers=other["headers"])
    assert r.status_code == 404
    agent = world.agent(conduit=conduit)
    r = await agent.post(f"/approvals/{cart}", json=body, headers=bearer(CHECKOUT_KEY))
    assert r.status_code == 404  # the agent's app has no such route


async def test_revoking_the_approving_key_stops_the_payment(world, guard):  # noqa: F811
    who, _, cart, conduit, order = await waiting_order(world, guard)
    second = new_key()
    key_id = (await enrol(guard, who["headers"], who["user_id"], key=second)).json()["id"]
    signer = who | {"private": second[0], "key_id": key_id}
    assert (await approve(guard, who, cart, approval(signer, order))).status_code == 200
    await guard.post(f"/keys/{key_id}/revoke", headers=who["headers"])
    await sweep(world, conduit, later=0)
    row = await only_row(world)
    assert (row.state, conduit.captures) == ("failed", 0)
    assert "approved" in row.reasons[0]


@pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")
async def test_approving_two_orders_at_once_cannot_overspend(world, guard):  # noqa: F811
    who, m, first, conduit, order = await waiting_order(world, guard, total_cents=12000)
    second = await world.cart(shoe_trail=1)
    await ask(world.agent(conduit=conduit), m, second)
    orders = (await guard.get("/approvals", headers=who["headers"])).json()
    replies = await asyncio.gather(
        *(approve(guard, who, o["cart_id"], approval(who, o)) for o in orders)
    )
    assert sorted(r.status_code for r in replies) == [200, 409]


async def approve_under(world, who, cart, body, answer):  # noqa: F811
    """Approve while the policy engine answers like this."""
    rules = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: answer), base_url="http://opa"
    )
    app = create_app(Settings(), sessionmaker=world.guard_db, policy=rules)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://guard") as client:
        return await approve(client, who, cart, body)


@pytest.mark.parametrize(
    "answer, status",
    [
        (httpx.Response(200, json={"result": {"deny": ["Not these shoes any more"]}}), 409),
        (httpx.Response(500), 503),
        (httpx.Response(200, json={}), 503),
    ],
)
async def test_approving_asks_the_house_rules_again(world, guard, answer, status):  # noqa: F811
    who, _, cart, _, order = await waiting_order(world, guard)
    r = await approve_under(world, who, cart, approval(who, order), answer)
    assert r.status_code == status, r.text
    assert (await only_row(world)).state == "approval_needed"


async def test_an_approval_that_expired_before_payment_takes_nothing(
    world,  # noqa: F811
    guard,  # noqa: F811
    monkeypatch,
):
    who, _, cart, conduit, order = await waiting_order(world, guard)
    assert (await approve(guard, who, cart, approval(who, order))).status_code == 200
    later = utcnow() + timedelta(minutes=10)  # past the five minutes that were signed
    monkeypatch.setattr(approvals, "utcnow", lambda: later)
    await sweep(world, conduit, later=0)
    row = await only_row(world)
    assert (row.state, conduit.captures) == ("failed", 0)
    assert "expired" in row.reasons[0]


@pytest.mark.parametrize(
    "tamper",
    [{"total_cents": 99999}, {"approval_signature": "A" * 86 + "=="}, {"approval_payload": "{}"}],
)
async def test_an_approved_order_altered_afterwards_is_not_charged(world, guard, tamper):  # noqa: F811
    who, _, cart, conduit, order = await waiting_order(world, guard)
    await approve(guard, who, cart, approval(who, order))
    async with world.guard_db() as s:
        await s.execute(update(Checkout).values(**tamper))
        await s.commit()
    await sweep(world, conduit, later=0)
    assert ((await only_row(world)).state, conduit.captures) == ("failed", 0)


async def test_the_list_says_why_an_order_cannot_be_approved(world, guard):  # noqa: F811
    who, m, _, _, order = await waiting_order(world, guard)
    assert order["cannot_approve"] is None
    await guard.post(f"/mandates/{m}/revoke", headers=who["headers"])
    [shown] = (await guard.get("/approvals", headers=who["headers"])).json()
    assert shown["cannot_approve"] == "The mandate has been revoked"
    assert (await guard.get("/approvals?offset=1", headers=who["headers"])).json() == []
    assert (await guard.get("/approvals?limit=0", headers=who["headers"])).status_code == 422


async def test_you_can_list_your_orders_and_nobody_elses(world, guard):  # noqa: F811
    who, _, cart, conduit, _ = await waiting_order(world, guard)
    [order] = (await guard.get("/orders", headers=who["headers"])).json()
    assert (order["cart_id"], order["state"]) == (cart, "approval_needed")
    assert order["order_id"] and order["updated_at"]
    await approve(guard, who, cart, approval(who, order))
    await sweep(world, conduit, later=0)
    [order] = (await guard.get("/orders", headers=who["headers"])).json()
    assert order["state"] == "paid"
    stranger = await signer(guard, "someone.else@example.com")
    assert (await guard.get("/orders", headers=stranger["headers"])).json() == []
    assert (await guard.get("/orders")).status_code == 401

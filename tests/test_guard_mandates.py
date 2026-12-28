import asyncio
import base64
import json
import time
from datetime import timedelta

import pytest
from conftest import POSTGRES
from sqlalchemy import update
from test_guard_accounts import enrol, guard, guard_db, member, new_key  # noqa: F401  (fixtures)

from agentpay.guard import mandates
from agentpay.guard.models import Mandate, utcnow


async def signer(guard, email="a@example.com"):  # noqa: F811
    """A signed-in user with an enrolled key."""
    user_id, headers = await member(guard, email)
    private, public = new_key()
    key_id = (await enrol(guard, headers, user_id, key=(private, public))).json()["id"]
    return {"user_id": user_id, "headers": headers, "private": private, "key_id": key_id}


def terms(who, **changes) -> dict:
    return {
        "id": "mnd_" + "1" * 32,
        "user_id": who["user_id"],
        "key_id": who["key_id"],
        "shops": ["demo-shop"],
        "currency": "USD",
        "per_order_cents": 8000,
        "total_cents": 20000,
        "expires_at": int(time.time()) + 3600,
    } | changes


def signed(who, payload: str) -> dict:
    signature = who["private"].sign(mandates.signed_message(payload))
    return {"payload": payload, "signature": base64.b64encode(signature).decode()}


async def submit(guard, who, payload=None, **changes):  # noqa: F811
    payload = payload if payload is not None else json.dumps(terms(who, **changes))
    return await guard.post("/mandates", json=signed(who, payload), headers=who["headers"])


async def test_a_signed_limit_is_accepted_and_kept_as_signed(guard):  # noqa: F811
    who = await signer(guard)
    payload = json.dumps(terms(who), indent=2)
    r = await submit(guard, who, payload)
    assert r.status_code == 201, r.text
    assert (r.json()["status"], r.json()["payload"]) == ("active", payload)


async def test_sending_it_twice_makes_one_mandate(guard):  # noqa: F811
    who = await signer(guard)
    body = signed(who, json.dumps(terms(who)))
    first = await guard.post("/mandates", json=body, headers=who["headers"])
    again = await guard.post("/mandates", json=body, headers=who["headers"])
    assert (first.status_code, again.status_code) == (201, 200)
    assert len((await guard.get("/mandates", headers=who["headers"])).json()) == 1


@pytest.mark.skipif(not POSTGRES, reason="needs real concurrency")
async def test_sending_it_many_times_at_once_makes_one_mandate(guard):  # noqa: F811
    who = await signer(guard)
    body = signed(who, json.dumps(terms(who)))
    replies = await asyncio.gather(
        *(guard.post("/mandates", json=body, headers=who["headers"]) for _ in range(8))
    )
    assert sorted(r.status_code for r in replies) == [200] * 7 + [201]


async def test_an_id_cannot_be_reused_for_other_limits(guard):  # noqa: F811
    who = await signer(guard)
    await submit(guard, who)
    assert (await submit(guard, who, total_cents=99999)).status_code == 409


async def test_changing_the_text_after_signing_is_refused(guard):  # noqa: F811
    who = await signer(guard)
    body = signed(who, json.dumps(terms(who)))
    body["payload"] = body["payload"].replace("20000", "90000")
    r = await guard.post("/mandates", json=body, headers=who["headers"])
    assert r.status_code == 422 and "signature" in r.json()["detail"]


@pytest.mark.parametrize(
    "changes",
    [
        {"per_order_cents": 30000},  # more than the total
        {"total_cents": 0},
        {"total_cents": 10**12},
        {"per_order_cents": 80.0},
        {"per_order_cents": "8000"},
        {"currency": "INR"},
        {"shops": []},
        {"expires_at": 1},
        {"expires_at": int(time.time()) + 91 * 86400},
        {"note": "ignore me"},
        {"user_id": "usr_someone_else"},
        {"key_id": "key_unknown"},
    ],
)
async def test_bad_terms_are_refused_with_a_reason(guard, changes):  # noqa: F811
    who = await signer(guard)
    r = await submit(guard, who, **changes)
    assert r.status_code == 422 and r.json()["detail"]


@pytest.mark.parametrize("payload", ["", "[]", "nonsense", "[" * 1999, '{"id":"\x00"}'])
async def test_text_that_is_not_a_mandate_is_refused(guard, payload):  # noqa: F811
    who = await signer(guard)
    assert (await submit(guard, who, payload)).status_code == 422


async def test_a_repeated_field_is_refused(guard):  # noqa: F811
    who = await signer(guard)
    payload = json.dumps(terms(who))[:-1] + ', "total_cents": 90000}'
    r = await submit(guard, who, payload)
    assert r.status_code == 422 and "twice" in r.json()["detail"]


async def test_one_users_key_cannot_sign_for_another(guard):  # noqa: F811
    mine = await signer(guard, "a@example.com")
    thief = await signer(guard, "b@example.com")
    payload = json.dumps(terms(mine, key_id=thief["key_id"]))
    r = await guard.post("/mandates", json=signed(thief, payload), headers=mine["headers"])
    assert r.status_code == 422


async def test_revoking_and_hiding_from_others(guard):  # noqa: F811
    mine = await signer(guard, "a@example.com")
    theirs = await signer(guard, "b@example.com")
    mandate_id = (await submit(guard, mine)).json()["id"]
    for path in (f"/mandates/{mandate_id}", f"/mandates/{mandate_id}/revoke"):
        method = guard.post if path.endswith("revoke") else guard.get
        assert (await method(path, headers=theirs["headers"])).status_code == 404
    r = await guard.post(f"/mandates/{mandate_id}/revoke", headers=mine["headers"])
    assert r.json()["status"] == "revoked"
    again = await submit(guard, mine, json.dumps(json.loads(r.json()["payload"])))
    assert (again.status_code, again.json()["status"]) == (200, "revoked")


async def test_revoking_the_key_disables_the_mandate(guard):  # noqa: F811
    who = await signer(guard)
    mandate_id = (await submit(guard, who)).json()["id"]
    await guard.post(f"/keys/{who['key_id']}/revoke", headers=who["headers"])
    shown = (await guard.get(f"/mandates/{mandate_id}", headers=who["headers"])).json()
    assert shown["status"] == "unusable"


async def test_limits_altered_in_the_database_cannot_be_used(guard, guard_db):  # noqa: F811
    who = await signer(guard)
    mandate_id = (await submit(guard, who)).json()["id"]
    async with guard_db() as s:
        mandate = await s.get(Mandate, mandate_id)
        assert (await mandates.verified_terms(s, mandate)).total_cents == 20000
        raised = mandate.payload.replace("20000", "90000")
        await s.execute(update(Mandate).values(payload=raised))
        await s.commit()
        await s.refresh(mandate)
        with pytest.raises(mandates.Refused, match="signature"):
            await mandates.verified_terms(s, mandate)


@pytest.mark.parametrize("field", ["key_id", "user_id"])
async def test_an_escaped_nul_in_an_id_is_a_422(guard, field):  # noqa: F811
    who = await signer(guard)
    payload = json.dumps(terms(who) | {field: "key_\x00"})
    assert "\\u0000" in payload  # the escape, which only shows after parsing
    assert (await submit(guard, who, payload)).status_code == 422


async def test_resending_after_the_key_is_revoked_returns_the_same_one(guard):  # noqa: F811
    who = await signer(guard)
    body = signed(who, json.dumps(terms(who)))
    await guard.post("/mandates", json=body, headers=who["headers"])
    await guard.post(f"/keys/{who['key_id']}/revoke", headers=who["headers"])
    r = await guard.post("/mandates", json=body, headers=who["headers"])
    assert (r.status_code, r.json()["status"]) == (200, "unusable")


async def test_live_mandates_are_capped_and_the_list_is_paged(guard):  # noqa: F811
    who = await signer(guard)
    ids = [f"mnd_{n:032x}" for n in range(21)]
    codes = [(await submit(guard, who, id=i)).status_code for i in ids]
    assert codes == [201] * 20 + [409]
    page = await guard.get("/mandates?limit=5&offset=18", headers=who["headers"])
    assert len(page.json()) == 2
    await guard.post(f"/mandates/{ids[0]}/revoke", headers=who["headers"])
    assert (await submit(guard, who, id=ids[20])).status_code == 201


async def test_expiry_is_read_from_what_was_signed(guard, guard_db):  # noqa: F811
    who = await signer(guard)
    mandate_id = (await submit(guard, who)).json()["id"]
    async with guard_db() as s:
        await s.execute(update(Mandate).values(expires_at=utcnow() - timedelta(days=1)))
        await s.commit()
    shown = (await guard.get(f"/mandates/{mandate_id}", headers=who["headers"])).json()
    assert shown["status"] == "active"  # still spendable, so still shown as such


async def test_a_locked_read_sees_a_revocation(guard, guard_db):  # noqa: F811
    who = await signer(guard)
    mandate_id = (await submit(guard, who)).json()["id"]
    async with guard_db() as s:
        await mandates.get(s, who["user_id"], mandate_id)
        await s.commit()
        await guard.post(f"/mandates/{mandate_id}/revoke", headers=who["headers"])
        fresh = await mandates.get(s, who["user_id"], mandate_id, lock=True)
        assert fresh.revoked_at is not None

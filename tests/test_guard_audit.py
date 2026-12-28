import asyncio
import json

import pytest
from conftest import POSTGRES
from sqlalchemy import delete, select, update
from test_guard_accounts import guard, guard_db  # noqa: F401  (fixtures)
from test_guard_checkout import ask, mandate, world  # noqa: F401  (fixtures)

from agentpay.guard import audit
from agentpay.guard.config import AuditSettings
from agentpay.guard.models import AuditEntry, AuditHead


async def problems(guard_db, settings=None):  # noqa: F811
    async with guard_db() as s:
        return await audit.verify(s, settings or AuditSettings())


async def history(world, guard):  # noqa: F811
    """A key, a limit, and three decisions."""
    who, m = await mandate(guard)
    agent = world.agent()
    for items in ({"shoe_road": 1}, {"shoe_trail": 1}, {}):
        await ask(agent, m, await world.cart(**items))
    return who, m


async def test_everything_that_happened_is_recorded_in_order(world, guard, guard_db):  # noqa: F811
    who, m = await history(world, guard)
    await guard.post(f"/mandates/{m}/revoke", headers=who["headers"])
    await guard.post(f"/mandates/{m}/revoke", headers=who["headers"])  # nothing new to say
    await guard.post(f"/keys/{who['key_id']}/revoke", headers=who["headers"])
    entries = (await guard.get("/audit", headers=who["headers"])).json()[::-1]
    assert [e["event"] for e in entries] == [
        "key.enrolled",
        "mandate.added",
        "checkout.decided",
        "checkout.decided",
        "checkout.decided",
        "mandate.revoked",
        "key.revoked",
    ]
    states = [(e["data"]["state"], e["data"]["reasons"]) for e in entries[2:5]]
    assert [state for state, _ in states] == ["reserved", "approval_needed", "refused"]
    assert states[2][1] == ["The cart is empty"]
    assert await problems(guard_db) == []


async def test_you_see_only_your_own_entries(world, guard):  # noqa: F811
    await history(world, guard)
    other, _ = await mandate(guard, email="b@example.com", id="mnd_" + "4" * 32)
    mine = (await guard.get("/audit", headers=other["headers"])).json()
    assert {e["user_id"] for e in mine} == {other["user_id"]}


async def change(guard_db, statement):  # noqa: F811
    async with guard_db() as s:
        await s.execute(statement)
        await s.commit()


async def test_an_edited_entry_shows(world, guard, guard_db):  # noqa: F811
    await history(world, guard)
    async with guard_db() as s:
        body = (await s.get(AuditEntry, 3)).body
    edited = body.replace('"total_cents":6400', '"total_cents":1')
    await change(guard_db, update(AuditEntry).where(AuditEntry.seq == 3).values(body=edited))
    assert "entry 3 was altered" in await problems(guard_db)


async def test_a_removed_entry_shows(world, guard, guard_db):  # noqa: F811
    await history(world, guard)
    await change(guard_db, delete(AuditEntry).where(AuditEntry.seq == 3))
    found = await problems(guard_db)
    assert "entry 3 is missing" in found
    assert "entry 4 was altered" not in found  # nobody touched it


async def test_a_cut_off_tail_shows(world, guard, guard_db):  # noqa: F811
    await history(world, guard)
    await change(guard_db, delete(AuditEntry).where(AuditEntry.seq >= 4))
    assert "entry 5 was checkpointed and is gone" in await problems(guard_db)


async def test_a_rewrite_from_the_start_shows(world, guard, guard_db):  # noqa: F811
    await history(world, guard)
    async with guard_db() as s:
        rows = list((await s.execute(select(AuditEntry).order_by(AuditEntry.seq))).scalars())
        previous = "0" * 64
        for row in rows:  # a forger who keeps the chain consistent
            body = json.loads(row.body) | {"prev": previous}
            body["data"] = body["data"] | {"note": "forged"}
            row.body = json.dumps(body, sort_keys=True, separators=(",", ":"))
            row.hash = previous = audit._digest(row.body)
        await s.commit()
    assert "entry 1 was rewritten after it was checkpointed" in await problems(guard_db)


async def test_a_checkpoint_from_another_key_is_not_accepted(world, guard, guard_db):  # noqa: F811
    await history(world, guard)
    other = AuditSettings(audit_key="A" * 43 + "=")
    assert "a checkpoint is damaged or was not signed by this Guard" in await problems(
        guard_db, other
    )


async def test_losing_the_checkpoints_is_reported(world, guard, guard_db, audit_file):  # noqa: F811
    await history(world, guard)
    audit_file.unlink()
    assert await problems(guard_db) == ["there are no checkpoints to compare with"]


@pytest.mark.parametrize("key", ["", "short", "A" * 40])
def test_the_audit_key_must_be_32_bytes(key):
    with pytest.raises(ValueError, match="32 bytes"):
        AuditSettings(audit_key=key)


@pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")
async def test_many_at_once_still_make_one_chain(world, guard, guard_db):  # noqa: F811
    who, m = await mandate(guard, total_cents=20000)
    carts = [await world.cart(socks_run=1) for _ in range(20)]
    agent = world.agent()
    replies = await asyncio.gather(
        *(ask(agent, m, cart) for cart in carts),
        guard.post(f"/keys/{who['key_id']}/revoke", headers=who["headers"]),
        guard.post(f"/mandates/{m}/revoke", headers=who["headers"]),
    )
    assert {r.status_code for r in replies} == {200}
    async with guard_db() as s:
        head = await s.get(AuditHead, 1)
        entries = (await s.execute(select(AuditEntry))).all()
    assert head.seq == len(entries) >= 4  # identical late refusals are recorded once
    assert await problems(guard_db) == []


async def test_a_range_of_removed_entries_is_reported_whole(world, guard, guard_db):  # noqa: F811
    await history(world, guard)
    await change(guard_db, delete(AuditEntry).where(AuditEntry.seq.in_([2, 3])))
    assert "entries 2 to 3 are missing" in await problems(guard_db)


async def test_an_entry_added_behind_the_guards_back_shows(world, guard, guard_db):  # noqa: F811
    who, _ = await history(world, guard)
    async with guard_db() as s:  # a forger who keeps the chain and the head consistent
        await audit.append(s, who["user_id"], "mandate.added", {"mandate_id": "forged"})
        await s.commit()
    found = await problems(guard_db)
    assert len(found) == 1 and found[0].startswith("entry 6 has no signed checkpoint")


async def test_a_checkpoint_still_being_written_is_waited_for(
    world,  # noqa: F811
    guard,  # noqa: F811
    guard_db,  # noqa: F811
    audit_file,
    monkeypatch,
):
    await history(world, guard)
    lines = audit_file.read_text().splitlines(keepends=True)
    audit_file.write_text("".join(lines[:-1]))

    async def it_arrives(seconds):
        audit_file.write_text("".join(lines))

    monkeypatch.setattr(audit.asyncio, "sleep", it_arrives)
    assert await problems(guard_db) == []


async def test_a_half_written_line_spoils_only_itself(world, guard, guard_db, audit_file):  # noqa: F811
    who, _ = await history(world, guard)
    with audit_file.open("a") as file:
        file.write('{"seq": 99, "ha')
    await guard.post(f"/keys/{who['key_id']}/revoke", headers=who["headers"])
    assert await problems(guard_db) == ["a checkpoint is damaged or was not signed by this Guard"]


async def test_an_agent_repeating_itself_does_not_flood_the_log(world, guard, guard_db):  # noqa: F811
    who, m = await mandate(guard)
    agent = world.agent()
    gift = await world.cart(gift_card=1)
    for _ in range(3):  # the same cart, the same answer
        assert (await ask(agent, m, gift)).json()["state"] == "refused"
    await guard.post(f"/mandates/{m}/revoke", headers=who["headers"])
    for n in range(5):  # a dead mandate, any number of carts
        r = await ask(agent, m, f"cart_{n:024x}")
        assert r.json()["reasons"] == ["The mandate has been revoked"]
    events = [e["event"] for e in (await guard.get("/audit", headers=who["headers"])).json()]
    assert events.count("checkout.decided") == 2

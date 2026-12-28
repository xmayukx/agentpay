"""Turns a reservation into a payment.

Safe to run any number of times, at once or after a crash: a cart gets at most one payment.
No database connection is held while Conduit or the Shop is working.
"""

import logging

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.guard import audit, shop
from agentpay.guard.checkout import FAILED, PAID, RESERVED, Decision
from agentpay.guard.conduit import NOT_TAKEN, TAKEN, Conduit, Unknown
from agentpay.guard.config import AgentSettings
from agentpay.guard.models import Checkout, utcnow

log = logging.getLogger(__name__)
DID_NOT_GO_THROUGH = "The payment did not go through"


async def _load(session: AsyncSession, cart_id: str, *, lock: bool = False) -> Checkout:
    return await session.get(
        Checkout, cart_id, with_for_update=lock or None, populate_existing=True
    )


async def _settle(
    session: AsyncSession, cart_id: str, state: str, reasons: list[str], settings: AgentSettings
) -> None:
    """Move a reservation to paid or failed, once."""
    row = await _load(session, cart_id, lock=True)
    if row.state != RESERVED:
        await session.commit()
        return
    row.state, row.reasons, row.updated_at = state, reasons, utcnow()
    data = {
        "cart_id": cart_id,
        "mandate_id": row.mandate_id,
        "payment_id": row.payment_id,
        "total_cents": row.total_cents,
        "currency": row.currency,
    }
    event = "payment.captured" if state == PAID else "payment.failed"
    point = await audit.append(session, row.user_id, event, data)
    await session.commit()
    audit.publish(settings, point)


async def _charge(
    session: AsyncSession, cart_id: str, conduit: Conduit, settings: AgentSettings
) -> None:
    row = await _load(session, cart_id)
    amount, currency, payment_id = row.total_cents, row.currency, row.payment_id
    description = f"AgentPay order {row.order_id}"
    await session.commit()

    if payment_id is None:
        created = await conduit.create(
            cart_id, amount, currency, description, settings.conduit_provider
        )
        payment_id = created.id
        row = await _load(session, cart_id, lock=True)
        row.payment_id = payment_id  # kept before capturing, so it can always be followed up
        await session.commit()

    # A repeated create answers with how things stood then, so ask how they stand now.
    payment = await conduit.get(payment_id)
    if (payment.amount, payment.currency) != (amount, currency):
        log.error("payment %s is not for what cart %s reserved", payment_id, cart_id)
        raise Unknown("Conduit's payment does not match the reservation")
    if payment.status == "authorized":
        payment = await conduit.capture(cart_id, payment_id)
    if payment.status in TAKEN:
        await _settle(session, cart_id, PAID, [], settings)
    elif payment.status in NOT_TAKEN:
        await _settle(session, cart_id, FAILED, [DID_NOT_GO_THROUGH], settings)


async def _tell_the_shop(
    session: AsyncSession, cart_id: str, client: httpx.AsyncClient, settings: AgentSettings
) -> None:
    row = await _load(session, cart_id)
    if row.state != PAID or row.shop_told:
        return
    order_id, body = (
        row.order_id,
        {
            "payment_id": row.payment_id,
            "total_cents": row.total_cents,
            "currency": row.currency,
        },
    )
    await session.commit()
    if await shop.mark_paid(client, settings.shop_key.get_secret_value(), order_id, body):
        row = await _load(session, cart_id, lock=True)
        row.shop_told = True
        await session.commit()


async def pay(
    session: AsyncSession,
    cart_id: str,
    *,
    conduit: Conduit,
    shop_client: httpx.AsyncClient,
    settings: AgentSettings,
) -> Decision:
    """Take a reserved cart as far as it can go now, and say where it stands."""
    row = await _load(session, cart_id)
    if row.state == RESERVED:
        try:
            await _charge(session, cart_id, conduit, settings)
        except Unknown as problem:
            await session.rollback()
            log.warning("cart %s stays reserved: %s", cart_id, problem)
    await _tell_the_shop(session, cart_id, shop_client, settings)
    row = await _load(session, cart_id)
    decision = Decision(row.state, row.reasons, row.total_cents, row.currency, row.order_id)
    await session.commit()
    return decision

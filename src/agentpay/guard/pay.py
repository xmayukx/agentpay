"""Turns a reservation into a payment.

Safe to run any number of times, at once or after a crash: a cart gets at most one payment.
No database connection is held while Conduit or the Shop is working.
"""

import logging

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.guard import audit, mandates, shop
from agentpay.guard.checkout import FAILED, PAID, RESERVED, Decision
from agentpay.guard.conduit import NOT_TAKEN, TAKEN, Conduit, Unknown
from agentpay.guard.config import PaymentSettings
from agentpay.guard.models import Checkout, Mandate, SigningKey, utcnow

log = logging.getLogger(__name__)
DID_NOT_GO_THROUGH = "The payment did not go through"


async def _load(session: AsyncSession, cart_id: str, *, lock: bool = False) -> Checkout:
    return await session.get(
        Checkout, cart_id, with_for_update=lock or None, populate_existing=True
    )


async def _settle(
    session: AsyncSession, row: Checkout, state: str, reasons: list[str], settings: PaymentSettings
) -> None:
    """Move a locked reservation to paid or failed. Commits."""
    row.state, row.reasons, row.updated_at = state, reasons, utcnow()
    data = {
        "cart_id": row.cart_id,
        "mandate_id": row.mandate_id,
        "payment_id": row.payment_id,
        "total_cents": row.total_cents,
        "currency": row.currency,
        "reasons": reasons,
    }
    event = "payment.captured" if state == PAID else "payment.failed"
    point = await audit.append(session, row.user_id, event, data)
    await session.commit()
    audit.publish(settings, point)


async def _why_not(
    session: AsyncSession, mandate_id: str, approval_key_id: str | None
) -> str | None:
    """Why this money may no longer be taken, if it may not."""
    mandate = await session.get(Mandate, mandate_id, populate_existing=True)
    try:
        await mandates.verified_terms(session, mandate)
    except mandates.Refused as refused:
        return str(refused)
    if approval_key_id:
        key = await session.get(SigningKey, approval_key_id, populate_existing=True)
        if key is None or key.revoked_at is not None:
            return "The key that approved this order has been revoked"
    return None


async def _charge(
    session: AsyncSession, cart_id: str, conduit: Conduit, settings: PaymentSettings
) -> None:
    """A reservation may be old by now. Money is only taken if the mandate still holds."""
    row = await _load(session, cart_id, lock=True)
    if row.state != RESERVED:
        await session.commit()
        return
    if not row.create_sent:
        if why := await _why_not(session, row.mandate_id, row.approval_key_id):
            await _settle(session, row, FAILED, [why], settings)  # Conduit never heard of it
            return
        row.create_sent, row.provider = True, settings.conduit_provider or None
    amount, currency, payment_id = row.total_cents, row.currency, row.payment_id
    mandate_id, provider, approval_key_id = row.mandate_id, row.provider, row.approval_key_id
    description = f"AgentPay order {row.order_id}"
    await session.commit()

    if payment_id is None:
        # Even for a dead mandate: an earlier create may have left money held, and repeating
        # it is how to find that payment. Nothing is captured without the check below.
        created = await conduit.create(cart_id, amount, currency, description, provider)
        payment_id = created.id
        row = await _load(session, cart_id, lock=True)
        row.payment_id = payment_id  # kept before capturing, so it can always be followed up
        await session.commit()

    # A repeated create answers with how things stood then, so ask how they stand now.
    payment = await conduit.get(payment_id)
    if (payment.amount, payment.currency) != (amount, currency):
        log.error("payment %s is not for what cart %s reserved", payment_id, cart_id)
        raise Unknown("Conduit's payment does not match the reservation")
    why = None
    if payment.status == "authorized":
        why = await _why_not(session, mandate_id, approval_key_id)
        await session.commit()
        if why:
            payment = await conduit.cancel(cart_id, payment_id)
        else:
            payment = await conduit.capture(cart_id, payment_id)
    if payment.status not in TAKEN + NOT_TAKEN:
        return
    row = await _load(session, cart_id, lock=True)
    if row.state != RESERVED:  # someone else got there first
        await session.commit()
    elif payment.status in TAKEN:
        await _settle(session, row, PAID, [], settings)
    else:
        await _settle(session, row, FAILED, [why or DID_NOT_GO_THROUGH], settings)


async def _tell_the_shop(
    session: AsyncSession, cart_id: str, client: httpx.AsyncClient, settings: PaymentSettings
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
    key = settings.shop_key.get_secret_value()
    if problem := await shop.mark_paid(client, key, order_id, body):
        log.warning("order %s is paid but not marked so: %s", order_id, problem)
        return
    row = await _load(session, cart_id, lock=True)
    row.shop_told = True
    await session.commit()


async def pay(
    session: AsyncSession,
    cart_id: str,
    *,
    conduit: Conduit,
    shop_client: httpx.AsyncClient,
    settings: PaymentSettings,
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

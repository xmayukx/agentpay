"""The decision: may this cart be bought under this mandate?

Slow work (the Shop, the policy engine) happens first, with no database connection held.
The budget is then counted and reserved while the mandate row is locked, so two checkouts
cannot both spend the same money.
"""

from dataclasses import dataclass
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.guard import accounts, audit, mandates, policy, shop
from agentpay.guard.config import AuditSettings
from agentpay.guard.models import Checkout, Mandate, Throttle, as_utc, utcnow

RESERVED, APPROVAL_NEEDED, REFUSED, PAID = "reserved", "approval_needed", "refused", "paid"
FAILED = "failed"  # the payment did not go through; the cart is finished
REJECTED = "rejected"  # the user said no; the cart is finished
HOLDS_BUDGET = (RESERVED, PAID)


@dataclass
class Decision:
    state: str
    reasons: list[str]
    total_cents: int | None = None
    currency: str | None = None
    order_id: str | None = None


def dollars(cents: int) -> str:
    return f"${cents // 100:,}.{cents % 100:02d}"


NOT_ON_MANDATE = "This shop is not on the mandate"
LARGEST_PAYMENT = 99_999_999  # cents: Stripe takes no more than this in one charge
TOO_LARGE = "One payment cannot be more than $999,999.99"


def against_the_signed_limits(
    terms: mandates.Terms, order: shop.Order, shop_id: str, held_cents: int
) -> tuple[str, list[str]]:
    """(state, reasons) from what the user signed. Nothing else can loosen this."""
    refusals = []
    if shop_id not in terms.shops:
        refusals.append(NOT_ON_MANDATE)
    if order.currency != terms.currency:
        refusals.append(f"The mandate is for {terms.currency}, not {order.currency}")
    if order.total_cents > LARGEST_PAYMENT:
        refusals.append(TOO_LARGE)
    remaining = terms.total_cents - held_cents
    if order.total_cents > remaining:
        refusals.append(
            f"{dollars(order.total_cents)} is more than the {dollars(max(remaining, 0))} "
            "left in the budget"
        )
    if refusals:
        return REFUSED, refusals
    if order.total_cents > terms.per_order_cents:
        return APPROVAL_NEEDED, [
            f"{dollars(order.total_cents)} is over the {dollars(terms.per_order_cents)} "
            "allowed for one order"
        ]
    return RESERVED, []


async def held(session: AsyncSession, mandate_id: str) -> int:
    total = await session.scalar(
        select(func.coalesce(func.sum(Checkout.total_cents), 0)).where(
            Checkout.mandate_id == mandate_id, Checkout.state.in_(HOLDS_BUDGET)
        )
    )
    return int(total)  # Postgres sums big integers into a Decimal


def _settled(row: Checkout | None, mandate_id: str) -> Decision | None:
    """The stored answer for a cart that has gone to payment. Such a cart, or one waiting for
    approval, stays with its mandate."""
    if row is None or row.state == REFUSED:
        return None
    if row.mandate_id != mandate_id:
        raise HTTPException(409, "This cart was already checked out under another mandate")
    if row.state == APPROVAL_NEEDED:
        return None
    return Decision(row.state, row.reasons, row.total_cents, row.currency, row.order_id)


def _record(
    cart_id: str, mandate_id: str, state: str, reasons: list[str], order: shop.Order | None = None
) -> dict:
    record = {"cart_id": cart_id, "mandate_id": mandate_id, "state": state, "reasons": reasons}
    if order:
        record |= {
            "order_id": order.id,
            "total_cents": order.total_cents,
            "currency": order.currency,
            "content_hash": order.content_hash,
        }
    return record


async def _first_lately(session: AsyncSession, mandate_id: str, reason: str) -> bool:
    """Mark this refusal as seen, unless it was within the last minute."""
    key, now = accounts.throttle_key("refusal", mandate_id, reason), utcnow()
    seen = await session.get(Throttle, key, with_for_update=True, populate_existing=True)
    if seen and as_utc(seen.updated_at) > now - timedelta(minutes=1):
        await session.commit()
        return False
    if seen is None:
        session.add(Throttle(key=key, updated_at=now))
        try:
            await session.flush()
        except IntegrityError:  # the same refusal at the same moment records it
            await session.rollback()
            return False
    else:
        seen.updated_at = now
    return True


async def checkout(
    session: AsyncSession,
    *,
    mandate_id: str,
    cart_id: str,
    shop_id: str,
    shop_key: str,
    shop_client: httpx.AsyncClient,
    policy_client: httpx.AsyncClient,
    audit_settings: AuditSettings,
) -> Decision:
    if done := _settled(await session.get(Checkout, cart_id), mandate_id):
        return done
    mandate = await session.get(Mandate, mandate_id)
    if mandate is None:
        raise HTTPException(404, "No such mandate")
    user_id = mandate.user_id

    async def refused_outright(reason: str) -> Decision:
        """A refusal with no order to store. An agent repeating itself is recorded once a
        minute at most, so it cannot flood the log."""
        if not await _first_lately(session, mandate_id, reason):
            return Decision(REFUSED, [reason])
        data = _record(cart_id, mandate_id, REFUSED, [reason])
        point = await audit.append(session, user_id, "checkout.decided", data)
        await session.commit()
        audit.publish(audit_settings, point)
        return Decision(REFUSED, [reason])

    try:  # before the Shop: a certain refusal should not lock the cart for good
        early = await mandates.verified_terms(session, mandate)
    except mandates.Refused as refused:
        return await refused_outright(str(refused))
    if shop_id not in early.shops:
        return await refused_outright(NOT_ON_MANDATE)
    await session.commit()  # hold no connection while waiting on others

    try:
        order = await shop.lock_cart(shop_client, shop_key, cart_id)
        denied = await policy.house_rules(policy_client, order)
    except shop.CartRefused as refused:
        if refused.status == 404:
            raise HTTPException(404, "No such cart") from None
        return await refused_outright(refused.reason)
    except shop.ShopUnavailable as problem:
        raise HTTPException(503, f"{problem}; nothing was reserved") from None
    except policy.PolicyUnavailable:
        raise HTTPException(503, "The policy engine did not answer; nothing was reserved") from None

    for _ in range(2):
        mandate = await session.get(
            Mandate, mandate_id, with_for_update=True, populate_existing=True
        )
        row = await session.get(Checkout, cart_id, with_for_update=True, populate_existing=True)
        if done := _settled(row, mandate_id):
            await session.commit()
            return done
        try:  # again: it may have been revoked while we were away
            terms = await mandates.verified_terms(session, mandate, hold_key=True)
        except mandates.Refused as refused:
            state, reasons = REFUSED, [str(refused)]
        else:
            state, reasons = against_the_signed_limits(
                terms, order, shop_id, await held(session, mandate_id)
            )
        if denied:
            state, reasons = REFUSED, reasons + denied if state == REFUSED else denied
        # The same answer about the same cart is not news.
        repeat = row is not None and (row.mandate_id, row.state, row.reasons) == (
            mandate_id,
            state,
            reasons,
        )
        if row is None:
            row = Checkout(cart_id=cart_id)
            session.add(row)
        row.mandate_id, row.user_id = mandate.id, mandate.user_id
        row.state, row.reasons = state, reasons
        row.order_id, row.content_hash = order.id, order.content_hash
        row.total_cents, row.currency = order.total_cents, order.currency
        row.lines = [line.model_dump() for line in order.lines]
        row.updated_at = utcnow()
        try:
            data = _record(cart_id, mandate_id, state, reasons, order)
            point = None
            if not repeat:
                point = await audit.append(session, user_id, "checkout.decided", data)
            await session.commit()
        except IntegrityError:  # the same cart, under another mandate, at the same moment
            await session.rollback()
            continue
        if point:
            audit.publish(audit_settings, point)
        return Decision(state, reasons, order.total_cents, order.currency, order.id)
    raise HTTPException(409, "This cart is being checked out; try again")

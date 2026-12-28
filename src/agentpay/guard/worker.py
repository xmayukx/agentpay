"""Finishes what was left unfinished: a payment whose outcome was not known, or a Shop that
has not heard it was paid. It goes through the same `pay` as a checkout, so running it, or
several of it, at any moment cannot charge twice.

    python -m agentpay.guard.worker          # keep running
    python -m agentpay.guard.worker --once   # one pass
"""

import asyncio
import logging
import sys
from datetime import datetime, timedelta

import httpx
from sqlalchemy import and_, or_, select

from agentpay.db import make_engine, make_sessionmaker
from agentpay.guard import pay
from agentpay.guard.checkout import PAID, RESERVED
from agentpay.guard.conduit import Conduit
from agentpay.guard.config import PaymentSettings
from agentpay.guard.models import Checkout, utcnow

log = logging.getLogger(__name__)
BATCH = 50
FIRST_DELAY, LONGEST_DELAY = 10, 300  # seconds between tries on one cart

UNFINISHED = or_(
    Checkout.state == RESERVED, and_(Checkout.state == PAID, Checkout.shop_told.is_(False))
)


def delay_after(tries: int) -> timedelta:
    return timedelta(seconds=min(FIRST_DELAY * 2 ** min(tries, 10), LONGEST_DELAY))


async def due(session, settings: PaymentSettings, now: datetime) -> list[str]:
    query = (
        select(Checkout.cart_id)
        .where(
            UNFINISHED,
            # A checkout that has only just begun is probably still being worked on.
            Checkout.updated_at <= now - timedelta(seconds=settings.worker_grace_seconds),
            or_(Checkout.next_try_at.is_(None), Checkout.next_try_at <= now),
        )
        # Never tried first, then whoever has waited longest: one stuck cart starves nobody.
        .order_by(Checkout.next_try_at.asc().nulls_first(), Checkout.updated_at)
        .limit(BATCH)
    )
    return list((await session.execute(query)).scalars())


async def sweep(
    sessionmaker,
    *,
    conduit: Conduit,
    shop_client: httpx.AsyncClient,
    settings: PaymentSettings,
    now: datetime | None = None,
) -> int:
    """One pass. Returns how many carts were tried."""
    now = now or utcnow()
    async with sessionmaker() as session:
        carts = await due(session, settings, now)
    for cart_id in carts:
        try:
            # Scheduled first, so a cart that crashes the worker is not the first one retried.
            async with sessionmaker() as session:
                row = await session.get(Checkout, cart_id, with_for_update=True)
                row.next_try_at = now + delay_after(row.tries)
                row.tries += 1
                await session.commit()
            async with sessionmaker() as session:
                await pay.pay(
                    session,
                    cart_id,
                    conduit=conduit,
                    shop_client=shop_client,
                    settings=settings,
                )
        except Exception:
            log.exception("could not finish cart %s", cart_id)
    return len(carts)


async def run(once: bool = False) -> None:
    settings = PaymentSettings()
    engine = make_engine(settings.database_url)
    sessionmaker = make_sessionmaker(engine)
    async with (
        httpx.AsyncClient(base_url=settings.conduit_url, timeout=30) as conduit_client,
        httpx.AsyncClient(base_url=settings.shop_url, timeout=5) as shop_client,
    ):
        conduit = Conduit(conduit_client, settings.conduit_key.get_secret_value())
        while True:
            try:
                await sweep(
                    sessionmaker, conduit=conduit, shop_client=shop_client, settings=settings
                )
            except Exception:  # the database may be restarting: try again next time
                log.exception("sweep failed")
            if once:
                break
            await asyncio.sleep(settings.worker_seconds)
    await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run(once="--once" in sys.argv[1:]))

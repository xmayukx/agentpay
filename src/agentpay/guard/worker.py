"""Finishes what was left unfinished: a payment whose outcome was not known, or a Shop that
has not heard it was paid. It goes through the same `pay` as a checkout, so running it, or
several of it, at any moment cannot charge twice.

    python -m agentpay.guard.worker          # keep running
    python -m agentpay.guard.worker --once   # one pass
"""

import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta

import httpx
from opentelemetry.instrumentation.utils import suppress_instrumentation
from prometheus_client import start_http_server
from sqlalchemy import and_, func, or_, select

from agentpay.db import make_engine, make_sessionmaker
from agentpay.guard import pay
from agentpay.guard.checkout import PAID, RESERVED
from agentpay.guard.conduit import Conduit
from agentpay.guard.config import PaymentSettings
from agentpay.guard.models import Checkout, utcnow
from agentpay.telemetry import UNFINISHED as WAITING
from agentpay.telemetry import setup_tracing, tracer

log = logging.getLogger(__name__)
BATCH = 50
AT_ONCE = 5  # so one slow call does not hold up the rest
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
            or_(
                Checkout.next_try_at <= now,  # scheduled, by an approval or an earlier try
                # A checkout that has only just begun is probably still being worked on.
                and_(
                    Checkout.next_try_at.is_(None),
                    Checkout.updated_at <= now - timedelta(seconds=settings.worker_grace_seconds),
                ),
            ),
        )
        # Telling the Shop is quick and needs no Conduit, so it goes first. Then whoever has
        # been due longest, tried before or not: neither kind can crowd out the other.
        .order_by(
            Checkout.state == RESERVED, func.coalesce(Checkout.next_try_at, Checkout.updated_at)
        )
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
) -> tuple[int, int]:
    """One pass. Returns (carts tried, carts that raised)."""
    ahead = now - utcnow() if now else timedelta()  # tests look from the future
    with suppress_instrumentation():  # an idle look for work is not worth a trace
        async with sessionmaker() as session:
            carts = await due(session, settings, utcnow() + ahead)
    room = asyncio.Semaphore(AT_ONCE)

    async def finish(cart_id: str) -> bool:
        async with room:
            with tracer.start_as_current_span("finish a payment"):
                try:
                    # Scheduled first, so a cart that crashes the worker is not the next retried.
                    async with sessionmaker() as session:
                        row = await session.get(Checkout, cart_id, with_for_update=True)
                        # From this moment, not the start of the pass: a pass can be slow.
                        row.next_try_at = utcnow() + ahead + delay_after(row.tries)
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
                    return False
                return True

    done = await asyncio.gather(*(finish(cart_id) for cart_id in carts))
    return len(carts), done.count(False)


async def count_unfinished(sessionmaker) -> None:
    """How many reservations are still open: a number that stays up means payments are stuck."""
    async with sessionmaker() as session:
        query = select(Checkout.state, func.count()).where(UNFINISHED).group_by(Checkout.state)
        found = dict((await session.execute(query)).all())
    for state in (RESERVED, PAID):
        WAITING.labels(state).set(found.get(state, 0))


def serve_metrics() -> None:
    """For Prometheus. Finishing payments matters more, so a busy port only loses the numbers."""
    address = os.environ.get("WORKER_METRICS_ADDR", "127.0.0.1")
    try:
        start_http_server(int(os.environ.get("WORKER_METRICS_PORT", "9100")), address)
    except (OSError, ValueError):
        log.exception("no metrics from this worker")


async def run(once: bool = False) -> int:
    """With `once`, the exit code says whether the pass worked."""
    settings = PaymentSettings()
    engine = make_engine(settings.database_url)
    sessionmaker = make_sessionmaker(engine)
    tracing = setup_tracing("agentpay-worker", engine=engine)
    if not once:
        serve_metrics()
    async with (
        httpx.AsyncClient(base_url=settings.conduit_url, timeout=30) as conduit_client,
        httpx.AsyncClient(base_url=settings.shop_url, timeout=5) as shop_client,
    ):
        conduit = Conduit(conduit_client, settings.conduit_key.get_secret_value())
        while True:
            try:
                _, failed = await sweep(
                    sessionmaker, conduit=conduit, shop_client=shop_client, settings=settings
                )
                if not once:  # only the running worker has anyone to tell
                    with suppress_instrumentation():
                        await count_unfinished(sessionmaker)
            except Exception:  # the database may be restarting: try again next time
                log.exception("sweep failed")
                failed = 1
            if once:
                break
            await asyncio.sleep(settings.worker_seconds)
    await engine.dispose()
    if tracing:
        tracing.shutdown()  # send what is still waiting
    return 1 if failed else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    sys.exit(asyncio.run(run(once="--once" in sys.argv[1:])))

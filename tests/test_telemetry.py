import socket

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from test_guard_accounts import guard, guard_db  # noqa: F401  (fixtures)
from test_guard_checkout import ask, mandate, world  # noqa: F401  (fixtures)

from agentpay.db import make_engine
from agentpay.guard import worker
from agentpay.telemetry import setup_tracing


def test_no_traces_are_sent_unless_a_collector_is_set(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert setup_tracing("x") is None


async def test_decisions_and_requests_are_counted_without_ids(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    cart = await world.cart(shoe_road=1)
    assert (await ask(world.agent(), m, cart)).json()["state"] == "reserved"
    text = (await guard.get("/metrics")).text
    assert 'agentpay_record_total{event="checkout.decided",state="reserved"}' in text
    assert 'route="/mandates",service="agentpay-guard",status="2xx"' in text
    assert m not in text and cart not in text and "example.com" not in text


async def test_a_database_error_shows_no_values():
    engine = make_engine("sqlite+aiosqlite:///:memory:")
    with pytest.raises(OperationalError) as raised:
        async with engine.connect() as connection:
            await connection.execute(text("select * from nowhere where x = :x"), {"x": "secret"})
    assert "secret" not in str(raised.value)
    await engine.dispose()


def test_a_busy_metrics_port_does_not_stop_the_worker(monkeypatch):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        monkeypatch.setenv("WORKER_METRICS_PORT", str(taken.getsockname()[1]))
        worker.serve_metrics()  # logs, and returns

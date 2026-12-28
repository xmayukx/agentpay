"""The only part of the Guard the agent can reach: asking to check out.

It is a separate app from the user's API (main.py) so that the agent's network has no route
to sign-in, key enrolment or mandates.
"""

import hmac
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from agentpay.db import make_engine, make_sessionmaker
from agentpay.guard import checkout, pay
from agentpay.guard.conduit import Conduit
from agentpay.guard.config import AgentSettings
from agentpay.telemetry import instrument

router = APIRouter()


def only_the_agent(request: Request) -> None:
    scheme, _, offered = request.headers.get("Authorization", "").partition(" ")
    key = request.app.state.settings.agent_key.get_secret_value()
    if scheme.lower() != "bearer" or not hmac.compare_digest(offered.encode(), key.encode()):
        raise HTTPException(401, "Missing or wrong key", {"WWW-Authenticate": "Bearer"})


class CheckoutRequest(BaseModel):
    """Only two names. The agent cannot state a price, a total or a limit."""

    model_config = ConfigDict(extra="forbid")

    mandate_id: str = Field(pattern=r"^mnd_[0-9a-f]{32}$")
    cart_id: str = Field(pattern=r"^cart_[0-9a-f]{24}$")


@router.post("/checkouts", dependencies=[Depends(only_the_agent)])
async def request_checkout(request: Request, body: CheckoutRequest):
    state = request.app.state
    async with state.sessionmaker() as session:
        decision = await checkout.checkout(
            session,
            mandate_id=body.mandate_id,
            cart_id=body.cart_id,
            shop_id=state.settings.shop_id,
            shop_key=state.settings.shop_key.get_secret_value(),
            shop_client=state.shop,
            policy_client=state.policy,
            audit_settings=state.settings,
        )
        if decision.state not in (checkout.RESERVED, checkout.PAID):
            return decision
        return await pay.pay(
            session,
            body.cart_id,
            conduit=state.conduit,
            shop_client=state.shop,
            settings=state.settings,
        )


def create_app(
    settings: AgentSettings | None = None,
    *,
    sessionmaker=None,
    shop=None,
    policy=None,
    conduit=None,
) -> FastAPI:
    settings = settings or AgentSettings()
    engine = None
    if sessionmaker is None:
        engine = make_engine(settings.database_url)
        sessionmaker = make_sessionmaker(engine)
    ours = []
    if shop is None:
        shop = httpx.AsyncClient(base_url=settings.shop_url, timeout=5)
        ours.append(shop)
    if policy is None:
        policy = httpx.AsyncClient(base_url=settings.opa_url, timeout=2)
        ours.append(policy)
    if conduit is None:
        # A create can try more than one provider, so give it longer.
        conduit = httpx.AsyncClient(base_url=settings.conduit_url, timeout=30)
        ours.append(conduit)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        for client in ours:
            await client.aclose()
        if engine is not None:
            await engine.dispose()

    app = FastAPI(
        title="AgentPay checkout",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings, app.state.sessionmaker = settings, sessionmaker
    app.state.shop, app.state.policy = shop, policy
    app.state.conduit = Conduit(conduit, settings.conduit_key.get_secret_value())

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    app.include_router(router)
    instrument(app, "agentpay-checkout", engine)
    return app

from contextlib import asynccontextmanager

from fastapi import FastAPI

from agentpay.db import make_engine, make_sessionmaker
from agentpay.shop.api import router
from agentpay.shop.config import Settings
from agentpay.telemetry import instrument


def create_app(settings: Settings | None = None, *, sessionmaker=None) -> FastAPI:
    settings = settings or Settings()
    engine = None
    if sessionmaker is None:
        engine = make_engine(settings.database_url)
        sessionmaker = make_sessionmaker(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if engine is not None:
            await engine.dispose()

    # No interactive docs: they would show the whole API to anyone.
    app = FastAPI(
        title="AgentPay shop", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    app.state.sessionmaker = sessionmaker

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    app.include_router(router)
    instrument(app, "agentpay-shop", engine)
    return app

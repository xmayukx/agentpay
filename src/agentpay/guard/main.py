from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from agentpay.db import make_engine, make_sessionmaker
from agentpay.guard.api import router
from agentpay.guard.config import Settings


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

    app = FastAPI(
        title="AgentPay guard", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    app.state.sessionmaker = sessionmaker

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError):
        # FastAPI's default echoes the input back, which here can hold a password.
        errors = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    app.include_router(router)
    return app

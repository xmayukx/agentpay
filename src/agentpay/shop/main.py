from fastapi import FastAPI


def create_app() -> FastAPI:
    app = FastAPI(title="AgentPay shop")

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    return app

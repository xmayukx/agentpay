import base64
import os

import httpx
import pytest

from agentpay.db import make_engine, make_sessionmaker
from agentpay.guard.config import AgentSettings, PaymentSettings
from agentpay.guard.config import DatabaseSettings as GuardDatabaseSettings
from agentpay.guard.config import Settings as GuardSettings
from agentpay.shop.config import DatabaseSettings, Settings
from agentpay.shop.main import create_app
from agentpay.shop.models import Base
from agentpay.shop.seed import seed

# Tests never read a developer's .env.
Settings.model_config["env_file"] = None
DatabaseSettings.model_config["env_file"] = None
for _guard in (GuardSettings, GuardDatabaseSettings):
    _guard.model_config["env_file"] = None

AGENT, GUARD = "agent-key-for-tests", "guard-key-for-tests"
POSTGRES = os.environ.get("TEST_DATABASE_URL", "")


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def settings() -> Settings:
    return Settings(agent_key=AGENT, guard_key=GUARD)


@pytest.fixture
async def sessionmaker(tmp_path):
    # SQLite by default so tests need nothing running; CI sets TEST_DATABASE_URL to Postgres.
    engine = make_engine(POSTGRES or f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    maker = make_sessionmaker(engine)
    await seed(maker)
    yield maker
    await engine.dispose()


@pytest.fixture
async def client(sessionmaker):
    app = create_app(settings(), sessionmaker=sessionmaker)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


for _checkout in (AgentSettings, PaymentSettings):
    _checkout.model_config["env_file"] = None
os.environ["GUARD_AUDIT_KEY"] = base64.b64encode(b"audit-key-for-tests-0123456789ab").decode()


@pytest.fixture(autouse=True)
def audit_file(tmp_path, monkeypatch):
    path = tmp_path / "checkpoints.jsonl"
    monkeypatch.setenv("GUARD_AUDIT_FILE", str(path))
    return path


os.environ["GUARD_CONDUIT_KEY"] = "conduit-key-for-tests"

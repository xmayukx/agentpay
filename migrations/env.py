import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from agentpay.shop import models  # noqa: F401  (registers the tables)
from agentpay.shop.db import Base

fileConfig(context.config.config_file_name)
# Read directly: running migrations should not need the API keys.
URL = os.environ.get(
    "SHOP_DATABASE_URL", "postgresql+asyncpg://agentpay:agentpay@localhost:5435/shop"
)


def run(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    engine = create_async_engine(URL)
    async with engine.connect() as connection:
        await connection.run_sync(run)
    await engine.dispose()


asyncio.run(main())

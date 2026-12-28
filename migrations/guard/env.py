import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from agentpay.guard import models
from agentpay.guard.config import DatabaseSettings

fileConfig(context.config.config_file_name)
# The same place the app looks, .env included.
URL = DatabaseSettings().database_url


def run(connection) -> None:
    context.configure(connection=connection, target_metadata=models.Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    engine = create_async_engine(URL)
    async with engine.connect() as connection:
        await connection.run_sync(run)
    await engine.dispose()


asyncio.run(main())

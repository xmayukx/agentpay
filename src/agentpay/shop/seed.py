"""Add the sample products. Safe to run again: existing ones are left alone.

python -m agentpay.shop.seed
"""

import asyncio

from agentpay.shop.config import Settings
from agentpay.shop.db import make_engine, make_sessionmaker
from agentpay.shop.models import Product

PRODUCTS = [
    ("shoe-road", "Road running shoes", "Light running shoes for tarmac.", 6400),
    ("shoe-trail", "Trail running shoes", "Running shoes with a deep tread.", 9600),
    ("socks-run", "Running socks", "Two pairs.", 1200),
    ("bottle", "Water bottle", "750 ml.", 1800),
    ("gift-card", "Gift card", "Store credit.", 24000),
]


async def seed(sessionmaker) -> None:
    async with sessionmaker() as session:
        for product_id, name, description, price in PRODUCTS:
            if await session.get(Product, product_id) is None:
                session.add(
                    Product(id=product_id, name=name, description=description, price_cents=price)
                )
        await session.commit()


async def main() -> None:
    engine = make_engine(Settings().database_url)
    await seed(make_sessionmaker(engine))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

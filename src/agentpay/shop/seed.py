"""Add the Caliburn catalogue. Safe to run again: existing ones are left alone.

python -m agentpay.shop.seed
"""

import asyncio

from agentpay.db import make_engine, make_sessionmaker
from agentpay.shop.config import Settings
from agentpay.shop.models import Product

# Caliburn is a made-up company and nothing here exists. Prices are in cents, and each stays
# under the $999,999.99 that Stripe takes in one charge.
PRODUCTS = [
    ("talon-f1", "Talon F1", "Twin-engine stealth fighter.", 98_500_000, "Fighter jets"),
    ("talon-c", "Talon C", "Carrier-ready single-engine fighter.", 96_000_000, "Fighter jets"),
    ("specter", "Specter", "Low-observable strike fighter.", 94_000_000, "Fighter jets"),
    ("tempest", "Tempest", "High-agility air superiority fighter.", 89_000_000, "Fighter jets"),
    (
        "wraith",
        "Wraith",
        "Tailless autonomous combat aircraft drone.",
        72_000_000,
        "Autonomous aircraft",
    ),
    (
        "wraith-n",
        "Wraith N",
        "Wraith for carrier decks, folding wings.",
        76_000_000,
        "Autonomous aircraft",
    ),
    (
        "raylight",
        "Raylight",
        "Long-range flying wing drone for survey.",
        54_000_000,
        "Autonomous aircraft",
    ),
    (
        "vigil",
        "Vigil",
        "High-altitude drone that watches wide areas.",
        68_000_000,
        "Autonomous aircraft",
    ),
    ("sentry", "Sentry", "Long-endurance patrol drone.", 42_000_000, "Autonomous aircraft"),
    (
        "sentry-l",
        "Sentry L",
        "Lighter Sentry drone for short runways.",
        31_000_000,
        "Autonomous aircraft",
    ),
    ("kestrel", "Kestrel", "Unmanned helicopter for supply runs.", 26_500_000, "Rotorcraft"),
    ("kestrel-m", "Kestrel M", "Kestrel for operating from ships.", 29_500_000, "Rotorcraft"),
    ("wasp", "Wasp", "Backpack quadcopter drone for scouting.", 480_000, "Rotorcraft"),
    ("badger", "Badger", "Tracked robot with a camera mast.", 6_800_000, "Ground"),
    ("mole", "Mole", "Small tracked robot for tight spaces.", 3_900_000, "Ground"),
    ("otter", "Otter", "Two-person portable underwater vehicle.", 8_600_000, "Maritime"),
    ("eel", "Eel", "Underwater vehicle for seabed mapping.", 14_500_000, "Maritime"),
    ("leviathan", "Leviathan", "Long-range autonomous submersible.", 61_000_000, "Maritime"),
    ("lance", "Lance", "Ship-launched interceptor.", 38_000_000, "Missiles"),
    ("longbolt", "Longbolt", "Long-range ship-launched missile.", 45_000_000, "Missiles"),
]


async def seed(sessionmaker, products=PRODUCTS) -> None:
    async with sessionmaker() as session:
        for product_id, name, description, price, category in products:
            if await session.get(Product, product_id) is None:
                session.add(
                    Product(
                        id=product_id,
                        name=name,
                        description=description,
                        price_cents=price,
                        category=category,
                    )
                )
        await session.commit()


async def main() -> None:
    engine = make_engine(Settings().database_url)
    await seed(make_sessionmaker(engine))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

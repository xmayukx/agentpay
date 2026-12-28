"""python -m agentpay.guard.audit_verify : check the log against its signed checkpoints."""

import asyncio
import sys

from agentpay.db import make_engine, make_sessionmaker
from agentpay.guard import audit
from agentpay.guard.config import AuditSettings


async def main() -> int:
    settings = AuditSettings()
    engine = make_engine(settings.database_url)
    async with make_sessionmaker(engine)() as session:
        problems = await audit.verify(session, settings)
    await engine.dispose()
    print("\n".join(problems) or "The audit log is intact.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

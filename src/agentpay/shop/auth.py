import hmac

from fastapi import HTTPException, Request


def require(*roles: str):
    """A dependency that lets only these callers in: "agent", "guard"."""

    async def check(request: Request) -> None:
        settings = request.app.state.settings
        scheme, _, offered = request.headers.get("Authorization", "").partition(" ")
        keys = {"agent": settings.agent_key, "guard": settings.guard_key}
        role = next(
            (
                name
                for name, key in keys.items()
                if hmac.compare_digest(offered.encode(), key.get_secret_value().encode())
            ),
            None,
        )
        if scheme.lower() != "bearer" or role is None:
            raise HTTPException(401, "Missing or wrong key", {"WWW-Authenticate": "Bearer"})
        if role not in roles:
            raise HTTPException(403, "This key may not do that")

    return check

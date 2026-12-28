"""The chat, for the web app: `uvicorn --factory agentpay.agent.web:create_app --port 8300`.

`POST /chat` streams the agent's steps as server-sent events. It holds the agent's keys and
nothing of the user's: a ticket from the Guard says who is asking.
"""

import asyncio
import json
import logging
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anthropic
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from mcp import Client
from pydantic import BaseModel, ConfigDict, Field

from agentpay import ticket
from agentpay.agent.config import WebSettings
from agentpay.agent.loop import Agent
from agentpay.agent.mcp_server import build_server, clients
from agentpay.telemetry import CHAT_TURNS, instrument

log = logging.getLogger(__name__)
CONVERSATIONS = 200  # kept in memory; the least recently used is forgotten first
HISTORY = 60  # messages in one conversation before it starts over
NO_SIGN_IN = "The chat server has no sign-in for Claude"
NO_ANSWER = "Claude did not answer. Try again."


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    ticket: str = Field(max_length=500)
    message: str = Field(min_length=1, max_length=2000)


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    ticket: str = Field(max_length=500)


def event(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


def explain(exc: Exception) -> str:
    """What to tell the user about a turn that broke."""
    no_sign_in = (
        anthropic.AuthenticationError,
        anthropic.CredentialsError,
        anthropic.WorkloadIdentityError,
    )
    # A TypeError is how the SDK says it found no credentials at all.
    if isinstance(exc, no_sign_in) or (isinstance(exc, TypeError) and "authentication" in str(exc)):
        return NO_SIGN_IN
    return NO_ANSWER


def create_app(settings: WebSettings | None = None, *, claude=None, shop=None, guard=None):
    settings = settings or WebSettings()
    ours = []
    if claude is None:
        key = settings.api_key.get_secret_value() if settings.api_key else None
        claude = anthropic.AsyncAnthropic(api_key=key)
        ours.append(claude.close)
    if shop is None or guard is None:
        shop, guard = clients(settings)
        ours += [shop.aclose, guard.aclose]

    histories: OrderedDict[tuple[str, str], list] = OrderedDict()  # by user and mandate
    busy: set[str] = set()  # users with a turn under way: one at a time each
    asked: dict[str, deque[float]] = {}  # when each user sent their recent messages
    turns: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        for task in turns:
            task.cancel()
        await asyncio.gather(*turns, return_exceptions=True)
        for close in ours:
            await close()

    app = FastAPI(
        title="AgentPay chat", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    def who(token: str) -> tuple[str, str]:
        found = ticket.read(settings.ticket_key.get_secret_value(), token)
        if found is None:
            raise HTTPException(401, "The chat ticket is not valid or has expired")
        return found

    def history_of(owner: tuple[str, str]) -> list:
        found = histories.setdefault(owner, [])
        histories.move_to_end(owner)
        idle = [k for k in histories if k[0] not in busy and k != owner]
        for old in idle[: max(len(histories) - CONVERSATIONS, 0)]:
            del histories[old]
        return found

    def count_message(user_id: str) -> None:
        """Each message costs the server money, so there are only so many an hour."""
        times, now = asked.setdefault(user_id, deque()), time.monotonic()
        while times and times[0] <= now - 3600:
            times.popleft()
        if len(times) >= settings.messages_per_hour:
            raise HTTPException(429, "Too many messages this hour")
        times.append(now)

    async def turn(owner: tuple[str, str], history: list, text: str, out: asyncio.Queue) -> None:
        """Runs to its end even if nobody is listening, so nothing is left half done."""
        user_id, mandate_id = owner
        outcome = "failed"
        try:
            # A long history costs more with every message, so it does not grow for ever.
            if len(history) > HISTORY:
                history.clear()
                out.put_nowait({"type": "restarted"})
            server = build_server(shop=shop, guard=guard, mandate_id=mandate_id)
            async with Client(server) as tools:
                agent = Agent(claude, tools, settings.model)
                agent.messages = history
                # Caught inside: leaving the client would wrap the error in a group.
                try:
                    async for step in agent.say(text):
                        out.put_nowait(step)
                        if step["type"] == "done":
                            outcome = step["reason"]
                        if step.get("reason") == "model_context_window_exceeded":
                            history.clear()
                except Exception as exc:
                    log.warning("a chat turn failed: %s: %s", type(exc).__name__, exc)
                    out.put_nowait({"type": "error", "message": explain(exc)})
        except Exception:
            log.exception("the chat could not run a turn")
            out.put_nowait({"type": "error", "message": NO_ANSWER})
        finally:
            busy.discard(user_id)
            CHAT_TURNS.labels(outcome).inc()
            out.put_nowait(None)

    async def steps(out: asyncio.Queue) -> AsyncIterator[str]:
        while (step := await out.get()) is not None:
            yield event(step)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError):
        errors = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/chat")
    async def chat(body: Message):
        owner = who(body.ticket)
        if owner[0] in busy:
            raise HTTPException(409, "Still answering your last message")
        count_message(owner[0])
        history, out = history_of(owner), asyncio.Queue()
        busy.add(owner[0])
        task = asyncio.create_task(turn(owner, history, body.message, out))
        turns.add(task)
        task.add_done_callback(turns.discard)
        return StreamingResponse(
            steps(out),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/chat/reset", status_code=204)
    async def reset(body: Ticket):
        owner = who(body.ticket)
        if owner[0] in busy:
            raise HTTPException(409, "Still answering your last message")
        histories.pop(owner, None)

    instrument(app, "agentpay-chat")
    return app

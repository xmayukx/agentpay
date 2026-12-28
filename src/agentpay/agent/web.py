"""The chat, for the web app: `uvicorn --factory agentpay.agent.web:create_app --port 8300`.

`POST /chat` streams the agent's steps as server-sent events. It holds the agent's keys and
nothing of the user's: a ticket from the Guard says who is asking.
"""

import asyncio
import json
import logging
from collections import OrderedDict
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

log = logging.getLogger(__name__)
CONVERSATIONS = 200  # kept in memory; the least recently used is forgotten first
NO_SIGN_IN = "The chat server has no sign-in for Claude"
NO_ANSWER = "Claude did not answer. Try again."


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    ticket: str = Field(max_length=500)
    message: str = Field(min_length=1, max_length=2000)


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    ticket: str = Field(max_length=500)


class Conversation:
    def __init__(self):
        self.history: list = []
        self.busy = asyncio.Lock()  # one message at a time: the history is one list


def event(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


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

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        for close in ours:
            await close()

    app = FastAPI(
        title="AgentPay chat", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    conversations: OrderedDict[tuple[str, str], Conversation] = OrderedDict()

    def who(token: str) -> tuple[str, str]:
        found = ticket.read(settings.ticket_key.get_secret_value(), token)
        if found is None:
            raise HTTPException(401, "The chat ticket is not valid or has expired")
        return found

    def conversation(owner: tuple[str, str]) -> Conversation:
        found = conversations.setdefault(owner, Conversation())
        conversations.move_to_end(owner)
        idle = [k for k, c in conversations.items() if not c.busy.locked() and k != owner]
        for old in idle[: max(len(conversations) - CONVERSATIONS, 0)]:
            del conversations[old]
        return found

    async def steps(chat: Conversation, mandate_id: str, text: str) -> AsyncIterator[str]:
        try:
            server = build_server(shop=shop, guard=guard, mandate_id=mandate_id)
            async with Client(server) as tools:
                agent = Agent(claude, tools, settings.model)
                agent.messages = chat.history
                said = agent.say(text)
                try:
                    async for step in said:
                        yield event(step)
                finally:
                    await said.aclose()  # so an abandoned turn is tidied up now
        except (anthropic.AuthenticationError, anthropic.CredentialsError):
            yield event({"type": "error", "message": NO_SIGN_IN})
        except anthropic.APIError as exc:
            log.warning("Claude did not answer: %s", exc.message)
            yield event({"type": "error", "message": NO_ANSWER})
        except TypeError as exc:  # how the SDK says it found no credentials at all
            if "authentication" not in str(exc):
                raise
            yield event({"type": "error", "message": NO_SIGN_IN})
        except anthropic.WorkloadIdentityError:
            yield event({"type": "error", "message": NO_SIGN_IN})
        finally:
            chat.busy.release()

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
        found = conversation(owner)
        if found.busy.locked():
            raise HTTPException(409, "Still answering your last message")
        await found.busy.acquire()
        return StreamingResponse(
            steps(found, owner[1], body.message),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/chat/reset", status_code=204)
    async def reset(body: Ticket):
        owner = who(body.ticket)
        if (found := conversations.get(owner)) and found.busy.locked():
            raise HTTPException(409, "Still answering your last message")
        conversations.pop(owner, None)

    return app

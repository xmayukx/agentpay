"""Talk to the shopping agent in a terminal: `python -m agentpay.agent.chat`."""

import asyncio
import json
import sys
import unicodedata

import anthropic
from mcp import Client

from agentpay.agent.config import ChatSettings
from agentpay.agent.loop import Agent
from agentpay.agent.mcp_server import build_server, clients

SIGN_IN = "Claude did not accept a sign-in. Run `ant auth login`, or set ANTHROPIC_API_KEY."
ENDINGS = {
    "refusal": "Claude declined that request.",
    "step_limit": "Stopped after too many steps.",
    "max_tokens": "The answer was cut off.",
}


def printable(text: str) -> str:
    """Sellers and models write this text: keep their control codes off your terminal."""
    return "".join(c for c in text if c in "\n\t" or not unicodedata.category(c).startswith("C"))


def show(event: dict) -> None:
    if event["type"] == "text":
        print(printable(event["text"]), end="", flush=True)
    elif event["type"] == "tool_call":
        print(printable(f"\n  -> {event['name']} {json.dumps(event['input'])}"))
    elif event["type"] == "tool_result":
        mark = "<-" if event["ok"] else "<- failed:"
        print(printable(f"  {mark} {event['output'][:300]}"))
    else:
        print(printable(f"\n{ENDINGS.get(event['reason'], '')}"))


async def chat(settings: ChatSettings) -> str | None:
    """Returns why it had to stop, if anything: exiting inside the tools would bury it."""
    key = settings.api_key.get_secret_value() if settings.api_key else None
    shop, guard = clients(settings)
    server = build_server(shop=shop, guard=guard, mandate_id=settings.mandate_id)
    async with (
        shop,
        guard,
        Client(server) as tools,
        anthropic.AsyncAnthropic(api_key=key) as claude,
    ):
        agent = Agent(claude, tools, settings.model)
        while True:
            try:
                text = (await asyncio.to_thread(input, "\nyou> ")).strip()
            except EOFError:
                return None
            if not text:
                continue
            try:
                async for event in agent.say(text):
                    show(event)
            except anthropic.AuthenticationError:
                return SIGN_IN
            except anthropic.APIError as exc:
                print(printable(f"\nClaude did not answer: {exc.message}"))
            except TypeError as exc:  # how the SDK says it found no credentials at all
                if "authentication" not in str(exc):
                    raise
                return SIGN_IN


def main() -> None:
    try:
        sys.exit(asyncio.run(chat(ChatSettings())))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

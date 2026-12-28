"""Talk to the shopping agent in a terminal: `python -m agentpay.agent.chat`."""

import asyncio
import json
import logging
import os
import sys
import threading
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
    "empty": "Claude gave no answer.",
    "unreadable": "Claude's answer could not be read.",
    "model_context_window_exceeded": "This conversation is too long. Restart the chat.",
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
        reason = event["reason"]
        ending = "" if reason == "end_turn" else ENDINGS.get(reason, f"Stopped: {reason}")
        print(printable(f"\n{ending}"))


def read_line(fd: int, unread: bytearray) -> str | None:
    """The next line from the file descriptor, or None when there is no more.

    Not `input`: on Linux a thread blocked in it holds a lock that stops Python from exiting.
    """
    while b"\n" not in unread:
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        unread.extend(chunk)
    if not unread:
        return None
    line, _, rest = bytes(unread).partition(b"\n")
    unread[:] = rest
    return line.decode(errors="replace")


async def ask(prompt: str, unread: bytearray) -> str | None:
    """A line from the user. Read on a daemon thread, so that Ctrl+C need not wait for it."""
    loop = asyncio.get_running_loop()
    line: asyncio.Future[str | None] = loop.create_future()

    def read() -> None:
        text = read_line(sys.stdin.fileno(), unread)
        loop.call_soon_threadsafe(lambda: line.done() or line.set_result(text))

    print(prompt, end="", flush=True)
    threading.Thread(target=read, daemon=True).start()
    return await line


async def chat(settings: ChatSettings) -> str | None:
    """Returns why it had to stop, if anything: exiting inside the tools would bury it."""
    key = settings.api_key.get_secret_value() if settings.api_key else None
    shop, guard = clients(settings)
    server = build_server(shop=shop, guard=guard, mandate_id=settings.mandate_id)
    # Building the server turns on a log line for every request. Leave them if you asked.
    if not os.environ.get("ANTHROPIC_LOG"):
        for noisy in ("httpx", "httpx2"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
    async with (
        shop,
        guard,
        Client(server) as tools,
        anthropic.AsyncAnthropic(api_key=key) as claude,
    ):
        agent = Agent(claude, tools, settings.model)
        unread = bytearray()  # input read but not yet used
        while True:
            text = await ask("\nyou> ", unread)
            if text is None:
                return None
            if not (text := text.strip()):
                continue
            try:
                async for event in agent.say(text):
                    show(event)
            except anthropic.AuthenticationError:
                return SIGN_IN
            except anthropic.APIError as exc:
                print(printable(f"\nClaude did not answer: {exc.message}"))
            except (anthropic.WorkloadIdentityError, anthropic.CredentialsError):
                return SIGN_IN  # a sign-in that has run out or been revoked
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

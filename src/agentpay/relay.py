"""Passes connections one way, to the chat server: `python -m agentpay.relay agent 8300`.

The web app must reach the chat server, but the chat server must not reach the web app, which
leads to the user's API. A shared network would open both directions, so they share none.
"""

import asyncio
import sys


async def copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        writer.write_eof()
    except OSError:
        writer.close()


async def serve(host: str, port: int, *, listen: str = "0.0.0.0", on: int | None = None):
    async def passed_on(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            onward_reader, onward_writer = await asyncio.open_connection(host, port)
        except OSError:
            writer.close()
            return
        try:
            await asyncio.gather(copy(reader, onward_writer), copy(onward_reader, writer))
        finally:
            writer.close()
            onward_writer.close()

    return await asyncio.start_server(passed_on, listen, port if on is None else on)


async def main() -> None:
    server = await serve(sys.argv[1], int(sys.argv[2]))
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())

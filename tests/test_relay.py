import asyncio

from agentpay.relay import serve


async def test_it_passes_both_directions_to_one_place_only():
    async def echo(reader, writer):
        writer.write(b"got " + await reader.read())
        writer.close()

    behind = await asyncio.start_server(echo, "127.0.0.1", 0)
    port = behind.sockets[0].getsockname()[1]
    relay = await serve("127.0.0.1", port, listen="127.0.0.1", on=0)
    reader, writer = await asyncio.open_connection(*relay.sockets[0].getsockname()[:2])
    writer.write(b"hello")
    writer.write_eof()
    assert await asyncio.wait_for(reader.read(), 5) == b"got hello"
    writer.close()
    relay.close()
    behind.close()

#!/usr/bin/env python3
"""Forward TCP :11434 to Ollama on the Windows host.

The WSL gateway (= the Windows host) changes across reboots, so it is looked up
for every connection instead of being written into containers or credentials.
Containers reach this proxy at their Docker network gateway, 172.18.0.1:11434.
It listens there only, not on localhost: multi-agents' tests take localhost:11434 to mean
"no Ollama", and with this proxy on localhost its real router reordered their routes
(2026-12-06). Programs in WSL itself find the gateway on their own.
Check: `ollama_proxy.py --check` prints the gateway it would use.
"""

import asyncio
import socket
import struct
import sys

LISTEN = "172.18.0.1"  # the compose network's gateway; until Docker has created it, binding fails and systemd retries
PORT = 11434
CONNECT_TIMEOUT = 5


def windows_host():
    with open("/proc/net/route") as routes:
        for line in routes.readlines()[1:]:
            _, destination, gateway, flags = line.split()[:4]
            if destination == "00000000" and int(flags, 16) & 2:  # default route via a gateway
                return socket.inet_ntoa(struct.pack("<L", int(gateway, 16)))
    raise OSError("no default route")


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()  # half-close: the other direction may still be streaming
    except OSError:
        pass


async def handle(client_reader, client_writer):
    try:
        host = windows_host()
        upstream_reader, upstream_writer = await asyncio.wait_for(
            asyncio.open_connection(host, PORT), CONNECT_TIMEOUT
        )
    except (OSError, asyncio.TimeoutError) as error:
        print(f"cannot reach Ollama on the Windows host: {error!r}", file=sys.stderr, flush=True)
        client_writer.close()
        return
    await asyncio.gather(
        pipe(client_reader, upstream_writer), pipe(upstream_reader, client_writer)
    )
    upstream_writer.close()
    client_writer.close()


async def main():
    server = await asyncio.start_server(handle, LISTEN, PORT)
    print(f"forwarding {LISTEN}:{PORT} to the WSL gateway ({windows_host()} now)", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        print(windows_host())
    else:
        asyncio.run(main())

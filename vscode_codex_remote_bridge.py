#!/usr/bin/env -S python3 -ISB
"""Relay Codex JSONL to the existing local daemon. Linux, Python stdlib only."""
import asyncio
import base64
import hashlib
import json
import os
import socket
import stat
import struct
import sys
from pathlib import Path

PROJECT_NAME = "vscode-codex-remote-bridge"
LIMIT = 32 * 1024 * 1024
GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
VSCODE_ARGS = [
    "-c", "features.code_mode_host=true",
    "-c", "features.windows_sandbox_service=true",
    "app-server", "--analytics-default-enabled",
]


def require(ok):
    if not ok:
        raise ValueError("invalid local endpoint or frame")


def endpoint(home=None):
    # No host, port, URL, shell command or alternate executable supplied by callers.
    root = Path(home or os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    require(root.is_absolute())
    path = root / "app-server-control" / "app-server-control.sock"
    info = path.parent.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
    target = path.resolve(strict=True)
    info = target.stat()
    require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid())
    return str(target)


async def handshake(reader, writer):
    peer = writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    require(struct.unpack("iII", peer)[1] == os.getuid())
    key = base64.b64encode(os.urandom(16))
    writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                 b"Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: "
                 + key + b"\r\n\r\n")
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    lines = head[:-4].split(b"\r\n")
    require(lines[0].split()[:2] == [b"HTTP/1.1", b"101"])
    fields = {}
    for line in lines[1:]:
        k, v = line.split(b":", 1)
        fields[k.lower()] = v.strip()
    require(fields.get(b"upgrade", b"").lower() == b"websocket")
    require(b"upgrade" in [t.strip().lower() for t in fields.get(b"connection", b"").split(b",")])
    require(b"sec-websocket-extensions" not in fields and b"sec-websocket-protocol" not in fields)
    require(fields.get(b"sec-websocket-accept") == base64.b64encode(hashlib.sha1(key + GUID).digest()))


async def send(writer, op, data):
    n = len(data)
    require(n <= LIMIT)
    if n < 126:
        header = bytes([128 | op, 128 | n])
    elif n <= 65535:
        header = struct.pack("!BBH", 128 | op, 254, n)
    else:
        header = struct.pack("!BBQ", 128 | op, 255, n)
    key = os.urandom(4)
    payload = bytearray(data)
    # Apply the four WebSocket mask bytes in four slices.
    for i, byte in enumerate(key):
        payload[i::4] = payload[i::4].translate(bytes(j ^ byte for j in range(256)))
    writer.write(header + key + payload)
    await writer.drain()


async def from_editor(source, writer):
    while line := await source.readline():
        line = line.rstrip(b"\r\n")
        if line.strip():
            await send(writer, 1, line)
    await send(writer, 8, b"\x03\xe8")


async def messages(reader, writer):
    buf = bytearray()
    fragmented = False
    while True:
        a, b = await reader.readexactly(2)
        op, fin, length = a & 15, bool(a & 128), b & 127
        require(not a & 0x70 and not b & 128)
        if op >= 8:
            require(fin and length <= 125 and op in (8, 9, 10))
            data = await reader.readexactly(length)
            if op == 8:
                await send(writer, 8, b"")
                return
            if op == 9:
                await send(writer, 10, data)
            continue
        require(op == (0 if fragmented else 1))
        if length == 126:
            length = int.from_bytes(await reader.readexactly(2), "big")
        elif length == 127:
            length = int.from_bytes(await reader.readexactly(8), "big")
        require(len(buf) + length <= LIMIT)
        buf.extend(await reader.readexactly(length))
        fragmented = not fin
        if fin:
            buf.decode("utf-8")
            yield bytes(buf)
            buf.clear()


async def from_daemon(reader, writer, output):
    async for message in messages(reader, writer):
        output.write(message.replace(b"\r", b" ").replace(b"\n", b" ") + b"\n")
        await output.drain()


async def connect(home=None):
    async with asyncio.timeout(8):
        reader, writer = await asyncio.open_unix_connection(endpoint(home), limit=65536)
        try:
            await handshake(reader, writer)
        except BaseException:
            writer.close()
            raise
        return reader, writer


async def check(home=None):
    """Probe the local control service without opening a thread or reading history."""
    reader, writer = await connect(home)
    frames = messages(reader, writer)

    async def request(seq, method, params):
        data = {"id": seq, "method": method, "params": params}
        await send(writer, 1, json.dumps(data).encode())
        async for message in frames:
            reply = json.loads(message)
            if reply.get("id") == seq and "method" not in reply:
                require("result" in reply)
                return reply["result"]
        raise ConnectionError("Codex disconnected")

    try:
        async with asyncio.timeout(8):
            await request(1, "initialize", {
                "clientInfo": {"name": "vscode_codex_remote_bridge_check", "version": "1.0"},
                "capabilities": {"experimentalApi": True},
            })
            await send(writer, 1, b'{"method":"initialized"}')
            info = await request(2, "remoteControl/status/read", None)
            await send(writer, 8, b"\x03\xe8")
            return info["status"]
    finally:
        writer.close()


async def main():
    # The running daemon owns feature flags and permissions. No CLI passthrough.
    require(sys.argv[1:] == VSCODE_ARGS)
    reader, writer = await connect()
    loop = asyncio.get_running_loop()
    source = asyncio.StreamReader(limit=LIMIT)
    inp, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(source), sys.stdin.buffer)
    tx, protocol = await loop.connect_write_pipe(asyncio.streams.FlowControlMixin, sys.stdout.buffer)
    output = asyncio.StreamWriter(tx, protocol, None, loop)
    jobs = [
        asyncio.create_task(from_editor(source, writer)),
        asyncio.create_task(from_daemon(reader, writer, output)),
    ]
    try:
        done, pending = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            task.result()
    finally:
        inp.close()
        writer.close()
        output.close()


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("The bridge requires Python 3.11 or later. Check python3 on the VS Code host's PATH.")
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    except Exception:
        sys.exit("Codex local connection failed. Check the shared daemon, socket and extension arguments.")

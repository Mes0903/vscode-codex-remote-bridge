"""Exercise the real bridge with a temporary local stand-in for Codex."""

import asyncio
import base64
import hashlib
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path


BRIDGE = Path(__file__).resolve().parents[1] / "vscode_codex_remote_bridge.py"
VSCODE_ARGS = (
    "-c", "features.code_mode_host=true",
    "-c", "features.windows_sandbox_service=true",
    "app-server", "--analytics-default-enabled",
)
GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def frame(first, data):
    n = len(data)
    size = bytes([n]) if n < 126 else (
        b"\x7e" + n.to_bytes(2, "big") if n <= 65535 else b"\x7f" + n.to_bytes(8, "big")
    )
    return bytes([first]) + size + data


@unittest.skipUnless(sys.platform == "linux", "the bridge requires Linux peer credentials")
class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Keep the socket name short enough for Linux even in deep checkouts.
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.control = self.home / "app-server-control"
        self.control.mkdir(mode=0o700)
        self.listener = self.enterContext(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        self.listener.setblocking(False)
        self.listener.bind(str(self.home / "daemon.sock"))
        self.listener.listen()
        (self.control / "app-server-control.sock").symlink_to(self.home / "daemon.sock")

    async def start(self, args=VSCODE_ARGS):
        pipe = asyncio.subprocess.PIPE
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable, "-ISB", str(BRIDGE), *args,
            cwd=self.home, env={"CODEX_HOME": str(self.home), "HOME": str(self.home)},
            stdin=pipe, stdout=pipe, stderr=pipe, limit=1024 * 1024,
        )
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        if self.proc.returncode is None:
            self.proc.kill()
        await asyncio.wait_for(self.proc.communicate(), 3)

    async def connect(self, valid=True):
        await self.start()
        conn, _ = await asyncio.get_running_loop().sock_accept(self.listener)
        self.reader, self.writer = await asyncio.open_unix_connection(sock=conn)
        self.addCleanup(self.writer.close)
        request = await self.reader.readuntil(b"\r\n\r\n")
        self.assertTrue(request.startswith(b"GET / HTTP/1.1\r\n"))
        key = request.split(b"Sec-WebSocket-Key: ", 1)[1].split(b"\r\n", 1)[0]
        accept = base64.b64encode(hashlib.sha1(key + GUID).digest()) if valid else b"wrong"
        self.writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                          b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        await self.writer.drain()

    async def receive(self, first):
        read = self.reader.readexactly
        header, size = await read(2)
        self.assertEqual(header, first)
        self.assertTrue(size & 128, "client frames must be masked")
        n = size & 127
        if n >= 126:
            n = int.from_bytes(await read(2 if n == 126 else 8), "big")
        mask = await read(4)
        return bytes(b ^ mask[i % 4] for i, b in enumerate(await read(n)))

    async def test_jsonl_both_directions_and_frame_sizes(self):
        async with asyncio.timeout(8):
            await self.connect()
            for size in (0, 256, 70000):
                msg = {"id": "extension-request:1", "result": "one\ntwo \N{CHECK MARK}" + "a" * size}
                line = json.dumps(msg, ensure_ascii=False).encode()
                self.proc.stdin.write(b"\n" + line + b"\r\n")
                await self.proc.stdin.drain()
                self.assertEqual(await self.receive(0x81), line)
                self.writer.write(frame(0x81, line))
                self.assertEqual(json.loads(await self.proc.stdout.readline()), msg)
            self.writer.write(frame(0x88, b""))
            await self.receive(0x88)
            self.assertEqual(await self.proc.wait(), 0)

    async def test_fragmented_utf8_with_ping(self):
        async with asyncio.timeout(8):
            await self.connect()
            msg = '{"id":"1",\n"result":"done \N{CHECK MARK}"}'.encode()
            split = msg.index("\N{CHECK MARK}".encode()) + 1
            self.writer.write(frame(0x01, msg[:split]) + frame(0x89, b"ping"))
            self.assertEqual(await self.receive(0x8A), b"ping")
            self.writer.write(frame(0x80, msg[split:]))
            self.assertEqual(json.loads(await self.proc.stdout.readline()), json.loads(msg))
            self.proc.stdin.close()
            await self.receive(0x88)
            self.assertEqual(await self.proc.wait(), 0)

    async def assert_rejected(self):
        self.assertNotEqual(await asyncio.wait_for(self.proc.wait(), 4), 0)
        self.assertEqual(await self.proc.stdout.read(), b"")

    async def test_wrong_accept(self):
        async with asyncio.timeout(8):
            await self.connect(valid=False)
            await self.assert_rejected()

    async def test_unexpected_continuation(self):
        async with asyncio.timeout(8):
            await self.connect()
            self.writer.write(frame(0x80, b"{}"))
            await self.assert_rejected()

    async def test_nonprivate_control_directory(self):
        self.control.chmod(0o755)
        await self.start()
        await self.assert_rejected()

    async def test_unknown_arguments(self):
        await self.start((*VSCODE_ARGS, "--listen=stdio://"))
        await self.assert_rejected()


if __name__ == "__main__":
    unittest.main()

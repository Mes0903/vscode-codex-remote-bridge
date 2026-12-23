"""Opt-in integration test against an isolated local Codex app-server."""
import asyncio
import itertools
import json
import os
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path


CODEX = os.environ.get("CODEX_TEST_BIN", "")
BRIDGE = Path(__file__).resolve().parents[1] / "vscode_codex_remote_bridge.py"
FLAGS = ["-c", "features.code_mode_host=true", "-c", "features.windows_sandbox_service=true",
         "app-server", "--analytics-default-enabled"]


@unittest.skipUnless(os.path.isabs(CODEX), "set CODEX_TEST_BIN to an absolute Codex binary path")
class CodexIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = self.enterContext(tempfile.TemporaryDirectory(dir="/tmp", prefix="cb-"))
        root = Path(self.home) / ".codex"
        control = root / "app-server-control"
        control.mkdir(mode=0o700, parents=True)
        sock = control / "app-server-control.sock"
        (root / "config.toml").write_text(
            'cli_auth_credentials_store = "file"\ncheck_for_update_on_startup = false\n'
            'model_provider = "offline"\n'
            '[analytics]\nenabled = false\n'
            '[model_providers.offline]\nname = "offline"\nwire_api = "responses"\n'
            'base_url = "http://127.0.0.1:0/v1"\nrequest_max_retries = 0\nstream_max_retries = 0\n'
        )
        # Pass an allowlist so even API keys in the test runner's environment stay out.
        self.env = {"HOME": self.home, "CODEX_HOME": str(root), "PATH": os.defpath}
        server = await self.enterAsyncContext(
            self.process(CODEX, "app-server", "--listen", f"unix://{sock}")
        )
        async with asyncio.timeout(15):
            while not sock.is_socket():
                self.assertIsNone(server.returncode, "app-server exited before listening")
                await asyncio.sleep(0.05)

    @asynccontextmanager
    async def process(self, *args, editor=False):
        pipe = asyncio.subprocess.PIPE
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=self.home, env=self.env, stdin=pipe if editor else asyncio.subprocess.DEVNULL,
            stdout=pipe if editor else asyncio.subprocess.DEVNULL, limit=32 * 1024 * 1024,
        )
        try:
            yield proc
        finally:
            if editor:
                proc.stdin.close()
            elif proc.returncode is None:
                proc.terminate()
            try:
                await asyncio.wait_for(proc.communicate(), 5)
            except TimeoutError:
                proc.kill()
                await proc.communicate()
                raise

    @asynccontextmanager
    async def client(self):
        async with self.process(sys.executable, "-ISB", BRIDGE, *FLAGS, editor=True) as proc:
            ids = itertools.count(1)

            async def rpc(method, **params):
                request = {"id": next(ids), "method": method, "params": params}
                async with asyncio.timeout(15):
                    proc.stdin.write((json.dumps(request) + "\n").encode())
                    await proc.stdin.drain()
                    while True:
                        line = await proc.stdout.readline()
                        self.assertTrue(line, f"bridge closed during {method}")
                        reply = json.loads(line)
                        if reply.get("id") == request["id"] and "method" not in reply:
                            self.assertNotIn("error", reply, f"{method}: {reply.get('error')}")
                            return reply["result"]

            await rpc("initialize", clientInfo={"name": "bridge_test", "version": "1.0"},
                      capabilities={"experimentalApi": True})
            proc.stdin.write(b'{"method":"initialized"}\n')
            await proc.stdin.drain()
            yield rpc
        self.assertEqual(proc.returncode, 0)

    async def test_shared_thread_survives_reconnect(self):
        async with self.client() as first:
            started = await first("thread/start", ephemeral=False, historyMode="paginated",
                                  cwd=self.home, sandbox="read-only", approvalPolicy="never")
            tid = started["thread"]["id"]
            await first("thread/inject_items", threadId=tid, items=[{
                "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": "offline test data"}],
            }])
            async with self.client() as second:
                resumed = await second("thread/resume", threadId=tid, excludeTurns=True)
                self.assertEqual(resumed["thread"]["id"], tid)
                await second("thread/name/set", threadId=tid, name="Shared test")
                read = await first("thread/read", threadId=tid)
                self.assertEqual(read["thread"]["name"], "Shared test")

            await first("thread/name/set", threadId=tid, name="After disconnect")
            async with self.client() as reconnected:
                resumed = await reconnected("thread/resume", threadId=tid, excludeTurns=True)
                self.assertEqual(resumed["thread"]["name"], "After disconnect")


if __name__ == "__main__":
    unittest.main()

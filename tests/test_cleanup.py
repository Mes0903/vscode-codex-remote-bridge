"""Exercise cleanup against isolated processes holding real Linux file locks."""
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from uuid import uuid4

import cleanup
import installer
import manage
from test_installer import SOURCE


HOLDER = """
import fcntl, pathlib, sys
streams = []
for line in sys.stdin:
    stream = pathlib.Path(line.strip()).open("a")
    fcntl.flock(stream, fcntl.LOCK_EX)
    streams.append(stream)
    print("locked", flush=True)
"""


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "PATH": os.defpath}, clear=True))
        self.log = self.enterContext(redirect_stdout(io.StringIO()))
        self.extension = self.home / ".vscode-server/extensions/openai.chatgpt-1"
        self.binary = self.extension / "bin/linux-x86_64/codex"
        self.binary.parent.mkdir(parents=True)
        shutil.copy(sys.executable, self.binary)
        self.locks = self.home / ".codex/thread-writer-locks"
        self.locks.mkdir(parents=True)
        self.enterContext(patch.object(cleanup, "VSCODE_ARGS", ["-ISB", "-c", HOLDER]))

    def holder(self, *extra, binary=None):
        child = subprocess.Popen([binary or self.binary, "-ISB", "-c", HOLDER, *extra],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.communicate, timeout=5)
        return child

    def lock(self, child):
        thread = str(uuid4())
        child.stdin.write(str(self.locks / (thread + ".lock")) + "\n")
        child.stdin.flush()
        self.assertEqual(child.stdout.readline(), "locked\n")
        return thread

    def cli(self, *args, answers=(), tty=True):
        with patch.object(sys, "argv", ["manage.py", *args]), patch.object(sys.stdin, "isatty", return_value=tty), \
                patch("builtins.input", side_effect=answers):
            manage.main()
        return self.log.getvalue()

    def test_preview_only_lists_real_extension_writers(self):
        child = self.holder()
        thread = self.lock(child)
        daemon = self.lock(self.holder("--listen", "unix://"))
        unrelated = self.lock(self.holder(binary=sys.executable))
        stale = str(uuid4())
        (self.locks / (stale + ".lock")).touch()
        output = self.cli("cleanup", "--dry-run")
        self.assertIn(thread, output)
        self.assertIn(str(child.pid), output)
        for ignored in (daemon, unrelated, stale):
            self.assertNotIn(ignored, output)
        self.assertIsNone(child.poll())

    def test_status_and_install_warn_without_stopping(self):
        child = self.holder()
        self.lock(child)
        (self.extension / "out").mkdir()
        (self.extension / "out/extension.js").write_bytes(SOURCE)
        (self.extension / "package.json").write_text(json.dumps({
            "name": "chatgpt", "publisher": "openai", "main": "out/extension.js", "version": "1",
        }))
        with patch.object(installer, "syntax_check"):
            for action in (["install", "--node", sys.executable], ["status"]):
                self.log.truncate(0)
                self.log.seek(0)
                output = self.cli(*action, "--non-interactive")
                self.assertIn(str(child.pid), output)
                self.assertIn("manage.py cleanup", output)
                self.assertIsNone(child.poll())

    def test_requires_interactive_selection_and_confirmation(self):
        child = self.holder()
        self.lock(child)
        with patch("signal.pidfd_send_signal") as send:
            self.cli("cleanup", tty=False)
            self.cli("cleanup", "--non-interactive")
            for answers in ([""], ["1", ""], ["1", "n"]):
                with self.assertRaises(KeyboardInterrupt):
                    self.cli("cleanup", answers=answers)
            send.assert_not_called()

    def test_custom_extension_warning_includes_cleanup_scope(self):
        custom = self.home / "custom extension"
        self.extension.rename(custom)
        self.binary = custom / "bin/linux-x86_64/codex"
        (custom / "package.json").write_text(json.dumps({
            "name": "chatgpt", "publisher": "openai", "main": "out/extension.js", "version": "1",
        }))
        (custom / "out").mkdir()
        (custom / "out/extension.js").write_bytes(SOURCE)
        thread = self.lock(self.holder())
        self.assertNotIn(thread, self.cli("cleanup", "--dry-run"))
        warning = self.cli("status", "--extension-dir", str(custom))
        self.assertIn("manage.py cleanup --extension-dir", warning)
        self.assertIn(thread, self.cli("cleanup", "--extension-dir", str(custom), "--dry-run"))

    def test_protects_caller_and_ancestors(self):
        child = self.holder()
        thread = self.lock(child)
        with patch.dict(os.environ, CODEX_THREAD_ID=thread):
            self.assertIn("protected", self.cli("cleanup"))
        with patch.object(cleanup, "ancestors", return_value={child.pid}):
            self.log.truncate(0)
            self.log.seek(0)
            self.assertIn("protected", self.cli("cleanup"))
        self.assertIsNone(child.poll())

    def test_only_selected_process_terminates_and_files_remain(self):
        first, second = sorted([self.holder(), self.holder()], key=lambda child: child.pid)
        threads = [self.lock(first), self.lock(first)]
        other = self.lock(second)
        index = self.locks.parent / "session_index.jsonl"
        index.write_text("bad line\n" + json.dumps({"id": threads[0], "thread_name": "Title\n\u001b[31m"}) + "\n")
        output = self.cli("cleanup", answers=["1", "y"])
        self.assertIn("Title", output)
        self.assertNotIn("\u001b", output)
        for thread in threads:
            self.assertIn(thread, output)
            self.assertTrue((self.locks / (thread + ".lock")).exists())
        self.assertIn("released", output)
        self.assertEqual(first.wait(timeout=2), -signal.SIGTERM)
        self.assertIsNone(second.poll())
        self.log.truncate(0)
        self.log.seek(0)
        preview = self.cli("cleanup", "--dry-run")
        self.assertIn(other, preview)
        self.assertNotIn(threads[0], preview)

    def test_changed_locks_cancel_confirmation(self):
        child = self.holder()
        self.lock(child)

        def answer(prompt):
            if "Continue?" in prompt:
                self.lock(child)
                return "y"
            return "1"

        with self.assertRaisesRegex(installer.Error, "changed"):
            self.cli("cleanup", answers=answer)
        self.assertIsNone(child.poll())

    def test_process_identity_rechecked_after_confirmation(self):
        child = self.holder()
        self.lock(child)
        original = cleanup.process_stat
        confirmed = False

        def stat(pid):
            parent, start = original(pid)
            return parent, start + int(confirmed and pid == child.pid)

        def answer(prompt):
            nonlocal confirmed
            confirmed = "Continue?" in prompt
            return "y" if confirmed else "1"

        with patch.object(cleanup, "process_stat", side_effect=stat), \
                self.assertRaisesRegex(installer.Error, "changed"):
            self.cli("cleanup", answers=answer)
        self.assertIsNone(child.poll())

    def test_timeout_never_escalates(self):
        child = self.holder()
        self.lock(child)
        with patch("signal.pidfd_send_signal") as send, patch.object(cleanup, "EXIT_TIMEOUT", 0):
            with self.assertRaisesRegex(installer.Error, "still running"):
                self.cli("cleanup", answers=["1", "yes"])
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1], signal.SIGTERM)
        self.assertIsNone(child.poll())

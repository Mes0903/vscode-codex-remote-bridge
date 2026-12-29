"""Exercise extension updates without touching a user's VS Code or systemd instance."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import call, patch

import auto_patch
import installer
import manage
from test_installer import SOURCE


class AutoPatchTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.desktop = self.home / ".vscode/extensions"
        self.server = self.home / ".vscode-server/extensions"
        self.units = self.home / ".config/systemd/user"
        self.data = self.home / "private backups"
        env = {"HOME": str(self.home), "PATH": os.defpath}
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.log = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(installer, "syntax_check"))
        self.systemctl = self.enterContext(patch("auto_patch.systemctl"))
        self.original = self.extension(self.desktop, "1")

    def extension(self, root, version):
        directory = root / f"openai.chatgpt-{version}"
        (directory / "out").mkdir(parents=True)
        (directory / "package.json").write_text(json.dumps({
            "name": "chatgpt", "publisher": "openai", "main": "out/extension.js", "version": version,
        }))
        (directory / "out/extension.js").write_bytes(SOURCE)
        (root / "extensions.json").write_text(json.dumps([{
            "identifier": {"id": "openai.chatgpt"}, "relativeLocation": directory.name, "version": version,
        }]))
        return directory

    def cli(self, *args, answers=None):
        argv = ["manage.py", *map(str, args)]
        with patch.object(sys, "argv", argv), patch.object(sys.stdin, "isatty", return_value=answers is not None), \
                patch("builtins.input", side_effect=answers or []):
            manage.main()

    def install(self, directory):
        self.cli("install", "--node", sys.executable, "--data-dir", self.data, "--extension-dir", directory)

    def enable(self, directory):
        self.install(directory)
        self.cli("enable", "--node", sys.executable, "--extension-dir", directory)

    def service(self):
        return (self.units / (auto_patch.UNIT + ".service")).read_text()

    def test_default_delay_and_start_limit(self):
        self.enable(self.original)
        service = self.service()
        self.assertIn("ExecStartPre=/usr/bin/sleep 2\n", service)
        self.assertIn("StartLimitIntervalSec=10s\n", service)
        self.assertIn("StartLimitBurst=6\n", service)

    def test_delay_is_shared_and_survives_changes_to_monitored_roots(self):
        self.install(self.original)
        self.cli("enable", "--node", sys.executable, "--delay", "5")
        self.enable(self.extension(self.server, "1"))
        self.assertIn("ExecStartPre=/usr/bin/sleep 5\n", self.service())
        self.cli("restore", "--extension-dir", self.original)
        self.assertIn("ExecStartPre=/usr/bin/sleep 5\n", self.service())
        self.cli("status", "--extension-dir", self.server / "openai.chatgpt-1")
        self.assertIn("Auto-patch delay: 5 s", self.log.getvalue())
        self.cli("disable")
        self.cli("enable", "--node", sys.executable, "--extension-dir", self.server / "openai.chatgpt-1")
        self.assertIn("ExecStartPre=/usr/bin/sleep 2\n", self.service())

    def test_shorter_delay_allows_more_starts_without_reinstalling(self):
        self.enable(self.original)
        launcher = installer.Extension(self.original).path
        self.cli("enable", "--node", sys.executable, "--delay", "1")
        service = self.service()
        self.assertIn("ExecStartPre=/usr/bin/sleep 1\n", service)
        self.assertIn("StartLimitBurst=11\n", service)
        self.assertEqual(installer.Extension(self.original).path, launcher)

    def test_invalid_delay_does_not_change_monitoring(self):
        self.enable(self.original)
        previous = self.service()
        self.systemctl.reset_mock()
        with redirect_stderr(io.StringIO()):
            for value in ("0", "-1", "1.5", "abc", "61"):
                with self.subTest(value=value), self.assertRaises(SystemExit):
                    self.cli("enable", "--delay", value, "--node", sys.executable)
            for action in ("install", "sync", "status", "restore", "disable", "check"):
                with self.subTest(action=action), self.assertRaises(SystemExit):
                    self.cli(action, "--delay", "3")
        self.systemctl.assert_not_called()
        self.assertEqual(self.service(), previous)

    def test_interactive_install_can_set_delay(self):
        self.cli("install", "--node", sys.executable, "--delay", "3", answers=["", "y", "y"])
        self.assertIn("ExecStartPre=/usr/bin/sleep 3\n", self.service())

    def test_only_enrolled_root_survives_version_change(self):
        with patch.dict(os.environ, CODEX_HOME=str(self.home / "custom home")), \
                patch.object(manage.bridge, "endpoint"):
            self.enable(self.original)
        launcher = installer.Extension(self.original).path.read_bytes()
        server = self.extension(self.server, "1")
        update = self.extension(self.desktop, "2")
        self.cli("sync", "--dry-run")
        self.assertIsNone(installer.Extension(update).path)
        self.cli("sync")
        patched = installer.Extension(update)
        patched.verify()
        self.assertEqual(patched.path.parent.parent, self.data)
        self.assertEqual(patched.path.read_bytes(), launcher)
        self.assertIsNone(installer.Extension(server).path)
        self.cli("sync")
        self.assertEqual(len(list(self.data.iterdir())), 2)
        self.cli("restore", "--extension-dir", update)
        self.cli("sync")
        self.assertEqual(installer.Extension(update).data, SOURCE)
        self.assertFalse(list(self.units.glob("*.path")))

    def test_restore_keeps_other_root_enabled(self):
        self.enable(self.original)
        server = self.extension(self.server, "1")
        self.enable(server)
        self.cli("restore", "--extension-dir", self.original)
        unit = next(self.units.glob("*.path")).read_text()
        self.assertNotIn(str(self.desktop), unit)
        self.assertIn(str(self.server / "extensions.json"), unit)
        updated = self.extension(self.server, "2")
        self.cli("sync")
        installer.Extension(updated).verify()
        self.assertIsNone(installer.Extension(self.original).path)
        self.cli("disable")
        untouched = self.extension(self.server, "3")
        self.cli("sync")
        self.assertIsNone(installer.Extension(untouched).path)
        installer.Extension(updated).verify()

    def test_bad_index_never_patches_an_unregistered_version(self):
        self.enable(self.original)
        update = self.extension(self.desktop, "2")
        index = self.desktop / "extensions.json"
        entry = json.loads(index.read_bytes())[0]
        for body in ("{", json.dumps([entry, dict(entry, relativeLocation=self.original.name)]),
                     json.dumps([dict(entry, version="1"), entry]), json.dumps([dict(entry, version="1")]),
                     json.dumps([dict(entry, relativeLocation="../openai.chatgpt-2")])):
            index.write_text(body)
            with self.assertRaises(installer.Error):
                self.cli("sync")
            self.assertIsNone(installer.Extension(update).path)
        index.write_text("[]")
        self.cli("sync")
        self.assertIsNone(installer.Extension(update).path)

    def test_installed_worker_handles_concurrent_events_without_old_extension(self):
        self.install(self.original)
        self.cli("enable", "--node", "/bin/true")
        self.original.rename(self.home / "removed")
        updated = self.extension(self.desktop, "2")
        worker = auto_patch.AutoPatch().directory / "auto_patch.py"
        command = [sys.executable, "-ESB", str(worker)]
        processes = [self.enterContext(subprocess.Popen(command, cwd=self.home, stdout=subprocess.PIPE,
                                                        stderr=subprocess.STDOUT)) for _ in range(2)]
        for proc in processes:
            output, _ = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, output)
        installer.Extension(updated).verify()
        self.assertEqual(len(list(self.data.iterdir())), 2)

    def test_modified_template_is_not_propagated(self):
        self.enable(self.original)
        installer.Extension(self.original).path.write_bytes(b"changed")
        update = self.extension(self.desktop, "2")
        with self.assertRaisesRegex(installer.Error, "template changed"):
            self.cli("sync")
        self.assertEqual(installer.Extension(update).data, SOURCE)

    def test_restore_can_cancel_a_pending_update(self):
        self.enable(self.original)
        update = self.extension(self.desktop, "2")
        self.cli("restore")
        self.cli("sync")
        self.assertIsNone(installer.Extension(update).path)
        self.assertFalse(list(self.units.glob("*.path")))

    def test_restore_does_not_report_success_if_worker_finished_during_prompt(self):
        self.enable(self.original)
        update = self.extension(self.desktop, "2")
        with patch.object(manage, "confirm", side_effect=lambda args: self.cli("sync")):
            with self.assertRaisesRegex(installer.Error, "changed"):
                self.cli("restore")
        installer.Extension(update).verify()
        self.cli("restore")
        self.assertEqual(installer.Extension(update).data, SOURCE)

    def test_registration_change_during_checks_leaves_old_version_untouched(self):
        self.enable(self.original)
        update = self.extension(self.desktop, "2")
        index = self.desktop / "extensions.json"
        with patch.object(installer, "syntax_check", side_effect=lambda *args: index.write_text("[]")):
            with self.assertRaisesRegex(installer.Error, "registration"):
                self.cli("sync")
        self.assertEqual(installer.Extension(update).data, SOURCE)

    def test_incompatible_update_does_not_block_other_root(self):
        self.enable(self.original)
        self.enable(self.extension(self.server, "1"))
        broken = self.extension(self.desktop, "2") / "out/extension.js"
        edited = SOURCE.replace(b"--analytics-default-enabled", b"--unknown")
        broken.write_bytes(edited)
        valid = self.extension(self.server, "2")
        with self.assertRaisesRegex(installer.Error, "unsupported launch"):
            self.cli("sync")
        self.assertEqual(broken.read_bytes(), edited)
        installer.Extension(valid).verify()

    def test_failed_activation_keeps_manual_installation(self):
        self.install(self.original)
        self.systemctl.side_effect = installer.Error("No user systemd")
        with self.assertRaises(installer.Error):
            self.cli("enable", "--node", sys.executable)
        installer.Extension(self.original).verify()
        self.assertFalse(list(self.units.glob("*.path")))
        self.cli("sync")

    def test_failed_restart_removes_new_units_and_worker(self):
        self.install(self.original)
        self.systemctl.side_effect = [None, None, installer.Error("cannot start"), None, None]
        with self.assertRaisesRegex(installer.Error, "cannot start"):
            self.cli("enable", "--node", sys.executable)
        unit = auto_patch.UNIT
        self.assertIn(call("disable", "--now", unit + ".path", unit + ".service"), self.systemctl.mock_calls)
        self.assertFalse(list(self.units.iterdir()))
        self.assertFalse(list(auto_patch.AutoPatch().directory.iterdir()))
        installer.Extension(self.original).verify()

    def test_install_does_not_enable_by_default(self):
        self.cli("install", "--node", sys.executable, answers=["", "y", ""])
        self.systemctl.assert_not_called()
        self.assertFalse(self.units.exists())
        self.assertFalse(auto_patch.AutoPatch().targets())

    def test_interactive_install_opts_in_and_status_reports_scope(self):
        self.cli("install", "--node", sys.executable, answers=["", "y", "y"])
        self.assertIn(str(self.desktop / "extensions.json"), next(self.units.glob("*.path")).read_text())
        self.cli("status")
        self.assertIn("Auto-patch", self.log.getvalue())
        self.cli("restore", "--dry-run")
        self.assertTrue(list(self.units.glob("*.path")))

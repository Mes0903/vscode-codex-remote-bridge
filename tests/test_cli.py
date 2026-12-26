"""Exercise interactive setup with temporary extension directories."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import installer
import manage
from test_installer import SOURCE


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data_home = self.home / "data \N{BLACK STAR}"
        self.env = {"HOME": str(self.home), "PATH": os.defpath, "XDG_DATA_HOME": str(self.data_home)}
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.log = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(installer, "syntax_check"))

    def extension(self, name):
        root = self.home / name
        (root / "out").mkdir(parents=True)
        (root / "package.json").write_text(json.dumps(
            {"name": "chatgpt", "publisher": "openai", "main": "out/extension.js", "version": "1"}
        ))
        (root / "out" / "extension.js").write_bytes(SOURCE)
        return root

    def cli(self, argv, *answers):
        with patch.object(sys, "argv", ["manage.py", *argv]), patch.object(sys.stdin, "isatty", return_value=True), \
                patch("builtins.input", side_effect=answers):
            manage.main()

    def test_no_discovery_retry_and_custom_node(self):
        ext = self.extension("custom ' test \N{BLACK STAR}")
        with patch.object(manage.shutil, "which", side_effect=[None, sys.executable]):
            self.cli([], "3", "~/missing", f'"{ext}"', sys.executable, "", "y")
        current = installer.Extension(ext)
        current.verify()
        self.assertEqual(current.path.parent.parent, self.data_home / "vscode-codex-remote-bridge")
        backup = current.path.parent.rename(self.home / "moved")
        self.cli(["restore"], str(ext), str(backup), "y")
        self.assertEqual(installer.Extension(ext).data, SOURCE)

    def test_registered_extension_preferred(self):
        active = self.extension(".vscode-server/extensions/openai.chatgpt-1")
        self.extension(".vscode-server/extensions/openai.chatgpt-2")
        index = [{"identifier": {"id": "openai.chatgpt"}, "relativeLocation": active.name}]
        (active.parent / "extensions.json").write_text(json.dumps(index))
        self.assertEqual(installer.discover(), [active])
        self.cli(["status"])
        self.assertIn(str(active), self.log.getvalue())

    def test_ambiguous_selection_and_no_guessing(self):
        first = self.extension(".vscode-server/extensions/openai.chatgpt-1")
        second = self.extension(".vscode-server/extensions/openai.chatgpt-2")
        with self.assertRaisesRegex(installer.Error, "--extension-dir"):
            self.cli(["install", "--non-interactive"])
        self.cli(["status"], "0", "4")
        self.assertIn(str(second), self.log.getvalue().splitlines()[-2])
        self.assertEqual(installer.Extension(first).data, SOURCE)

    def test_desktop_and_server_share_one_install_command(self):
        desktop = self.extension(".vscode/extensions/openai.chatgpt-1")
        server = self.extension(".vscode-server/extensions/openai.chatgpt-2")
        install = ["install", "--node", sys.executable, "--non-interactive"]
        self.cli([*install, "--dry-run"])
        self.assertFalse(self.data_home.exists())
        self.cli(install)
        self.cli(["status", "--non-interactive"])
        self.assertEqual(self.log.getvalue().count("Original backup verified."), 2)
        original = installer.Extension(desktop).path
        self.assertNotEqual(original, installer.Extension(server).path)
        self.cli(["restore", "--extension-dir", str(server)], "y")
        self.assertEqual(installer.Extension(server).data, SOURCE)
        self.cli(install)
        self.assertEqual(installer.Extension(desktop).path, original)
        installer.Extension(server).verify()
        self.cli(["restore", "--dry-run", "--non-interactive"])
        installer.Extension(desktop).verify()
        installer.Extension(server).verify()
        self.cli(["restore"], "1", "y")
        for root in (desktop, server):
            self.assertEqual(installer.Extension(root).data, SOURCE)
        self.assertFalse((self.home / ".config/Code/User/settings.json").exists())
        self.assertFalse((self.home / ".profile").exists())

    def test_interactive_pair_can_target_only_one(self):
        desktop = self.extension(".vscode/extensions/openai.chatgpt-1")
        server = self.extension(".vscode-server/extensions/openai.chatgpt-2")
        self.cli(["install", "--node", sys.executable], "4", "", "y")
        self.assertEqual(installer.Extension(desktop).data, SOURCE)
        installer.Extension(server).verify()
        self.assertIn("1. All extensions", self.log.getvalue())
        self.assertIn("2. Enter a different path", self.log.getvalue())
        self.assertIn("3. VS Code desktop", self.log.getvalue())
        self.assertIn("4. VS Code Server", self.log.getvalue())

    def test_multiple_targets_from_menu_and_partial_restore(self):
        desktop = self.extension(".vscode/extensions/openai.chatgpt-1")
        insiders = self.extension(".vscode-insiders/extensions/openai.chatgpt-1")
        server = self.extension(".vscode-server/extensions/openai.chatgpt-2")
        with patch.object(manage.shutil, "which", return_value=sys.executable):
            self.cli([], "3", "3, 5, 3", "", "y")
        installer.Extension(desktop).verify()
        installer.Extension(server).verify()
        self.assertEqual(installer.Extension(insiders).data, SOURCE)
        self.cli(["install", "--node", sys.executable], "1", "", "y")
        installer.Extension(insiders).verify()
        self.cli(["restore"], "3 5", "y")
        self.assertEqual(installer.Extension(desktop).data, SOURCE)
        self.assertEqual(installer.Extension(server).data, SOURCE)
        installer.Extension(insiders).verify()

    def test_invalid_selection_then_cancel_does_not_install(self):
        self.extension(".vscode/extensions/openai.chatgpt-1")
        self.extension(".vscode-server/extensions/openai.chatgpt-2")
        with self.assertRaises(KeyboardInterrupt):
            self.cli(["install", "--node", sys.executable], "3,42", "3,no", "1,3", "2,4", "")
        self.assertFalse(self.data_home.exists())

    def test_custom_path_from_multiple_candidates(self):
        self.extension(".vscode/extensions/openai.chatgpt-1")
        self.extension(".vscode-server/extensions/openai.chatgpt-2")
        custom = self.extension("custom")
        self.cli(["status"], "2", str(custom))
        self.assertIn(str(custom), self.log.getvalue())

    def test_two_desktop_editions_require_selection(self):
        self.extension(".vscode/extensions/openai.chatgpt-1")
        self.extension(".vscode-insiders/extensions/openai.chatgpt-1")
        with self.assertRaisesRegex(installer.Error, "--extension-dir"):
            self.cli(["install", "--non-interactive"])

    def test_moved_backup_requires_one_target(self):
        desktop = self.extension(".vscode/extensions/openai.chatgpt-1")
        server = self.extension(".vscode-server/extensions/openai.chatgpt-1")
        self.cli(["install", "--node", sys.executable, "--non-interactive"])
        moved = installer.Extension(server).path.parent.rename(self.home / "moved")
        restore = ["restore", "--backup-dir", str(moved), "--non-interactive"]
        with self.assertRaisesRegex(installer.Error, "--extension-dir"):
            self.cli(restore)
        self.cli(["restore", "--backup-dir", str(moved)], "2,3", "3", "y")
        self.assertNotIn("All extensions", self.log.getvalue())
        self.assertEqual(installer.Extension(server).data, SOURCE)
        installer.Extension(desktop).verify()

    def test_bad_second_target_blocks_both_changes(self):
        desktop = self.extension(".vscode/extensions/openai.chatgpt-1")
        server = self.extension(".vscode-server/extensions/openai.chatgpt-1")
        target = server / "out/extension.js"
        target.write_bytes(SOURCE.replace(b"--analytics-default-enabled", b"--unknown"))
        install = ["install", "--node", sys.executable, "--non-interactive"]
        with self.assertRaisesRegex(installer.Error, "unsupported launch arguments"):
            self.cli(install)
        self.assertFalse(self.data_home.exists())
        self.assertEqual(installer.Extension(desktop).data, SOURCE)
        target.write_bytes(SOURCE)
        self.cli(install)
        (installer.Extension(server).path.parent / installer.BACKUP).write_bytes(b"bad")
        with self.assertRaises(installer.Error):
            self.cli(["restore", "--non-interactive"])
        installer.Extension(desktop).verify()

    def test_install_cancelled(self):
        root = self.extension(".vscode/extensions/openai.chatgpt-1")
        with self.assertRaises(KeyboardInterrupt):
            self.cli(["install", "--node", sys.executable], "", "n")
        self.assertEqual(installer.Extension(root).data, SOURCE)

    def test_missing_socket_prompt(self):
        with patch.object(manage.bridge, "check", side_effect=[FileNotFoundError(), "connected"]) as probe:
            self.cli(["check"], "~/custom")
            self.assertEqual(probe.call_args.args, (self.home / "custom",))

    def test_install_remembers_custom_codex_home(self):
        root = self.extension(".vscode/extensions/openai.chatgpt-1")
        custom = self.home / "custom"
        with patch.dict(os.environ, CODEX_HOME=str(custom)), patch.object(manage.bridge, "endpoint"):
            self.cli(["install", "--node", sys.executable], "y")
        self.assertIn("export CODEX_HOME=" + str(custom), installer.Extension(root).path.read_text())

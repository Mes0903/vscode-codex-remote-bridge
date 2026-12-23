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
        self.cli(["status"], "0", "2")
        self.assertIn(str(second), self.log.getvalue().splitlines()[-2])
        self.assertEqual(installer.Extension(first).data, SOURCE)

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

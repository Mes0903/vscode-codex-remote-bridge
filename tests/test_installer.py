"""Exercise selective patching and rollback on a synthetic extension only."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import installer


FALLBACK = (
    'let dir=folder(),exe=process.platform==="win32"?"codex.exe":"codex";'
    'return api.Uri.joinPath(root,`${dir}/${exe}`).fsPath'
)
SOURCE = (
    'function select(root){let x=setting("cliExecutable");if(x&&x.trim().length>0)return x;'
    + FALLBACK + '}\n'
    'log("Spawning codex app-server"),p=spawn(this.extensionUri,this.homeProbe,'
    '["-c","features.code_mode_host=true","-c","features.windows_sandbox_service=true",'
    '"app-server","--analytics-default-enabled"])\n'
).encode()


class InstallerTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.base = root / "private files"
        self.extension = root / "extension"
        self.target = self.extension / "out" / "extension.js"
        self.target.parent.mkdir(parents=True)
        (self.extension / "package.json").write_text(json.dumps({
            "publisher": "openai", "name": "chatgpt", "version": "1.0.0",
            "main": "./out/extension.js",
        }))
        self.target.write_bytes(SOURCE)
        self.enterContext(redirect_stdout(io.StringIO()))
        # Keep these filesystem tests independent of the local Node installation.
        self.check = self.enterContext(patch.object(installer, "syntax_check", autospec=True))

    def load(self):
        return installer.Extension(self.extension)

    def install(self, dry_run=False):
        return self.load().install(self.base, "node", dry_run=dry_run)

    def test_repeated_install_restore(self):
        for _ in range(2):
            folder = self.install()
            self.assertEqual((folder / installer.BACKUP).read_bytes(), SOURCE)
            redirect = "return " + installer.MARKER + json.dumps(str(folder / "run"))
            self.assertEqual(self.target.read_bytes(), SOURCE.replace(FALLBACK.encode(), redirect.encode()))
            self.load().verify()
            with self.assertRaises(installer.Error):
                self.install()
            self.load().restore()
            self.assertEqual(self.target.read_bytes(), SOURCE)
        self.assertEqual(len(list(self.base.iterdir())), 2)

    def test_dry_run_does_not_write(self):
        self.install(dry_run=True)
        self.check.assert_called_once()
        self.assertFalse(self.base.exists())
        self.assertEqual(self.target.read_bytes(), SOURCE)
        self.install()
        patched = self.target.read_bytes()
        self.load().restore(dry_run=True)
        self.assertEqual(self.target.read_bytes(), patched)

    def test_dry_run_checks_data_directory(self):
        self.base.mkdir()
        self.base.chmod(0o755)
        with self.assertRaises(installer.Error):
            self.install(dry_run=True)
        self.assertEqual(self.target.read_bytes(), SOURCE)

    def test_launcher_resolves_python3_at_runtime(self):
        folder = self.install()
        stub = self.base / "python3"
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        stub.chmod(0o700)
        result = subprocess.run(
            [folder / "run", *installer.VSCODE_ARGS],
            env={"HOME": str(self.base), "PATH": str(self.base)},
            input="", capture_output=True, text=True, check=True, timeout=5,
        )
        self.assertEqual(result.stdout.splitlines(),
                         ["-ISB", str(folder / "vscode_codex_remote_bridge.py"), *installer.VSCODE_ARGS])

    def test_launcher_with_shell_characters(self):
        private = self.base / "one ' $x test \N{BLACK STAR}"
        folder = self.load().install(private, "node", home=private)
        result = subprocess.run([folder / "run", *installer.VSCODE_ARGS], input=b"",
                                capture_output=True, env={"HOME": str(private), "PATH": os.defpath},
                                timeout=5)
        # A missing socket must fail inside the bridge, not in the shell.
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Codex local connection failed", result.stderr)

    def test_preserve_edits_to_patched_file(self):
        self.install()
        edited = self.target.read_bytes() + b"// local edit\n"
        self.target.write_bytes(edited)
        with self.assertRaises(installer.Error):
            self.load().restore()
        self.assertEqual(self.target.read_bytes(), edited)

    def test_reject_tampered_backup(self):
        folder = self.install()
        patched = self.target.read_bytes()
        (folder / installer.BACKUP).write_bytes(SOURCE + b"// changed\n")
        with self.assertRaises(installer.Error):
            self.load().restore()
        self.assertEqual(self.target.read_bytes(), patched)

    def test_unsupported_layouts_leave_no_files(self):
        for data in (SOURCE * 2, SOURCE.replace(b"joinPath", b"resolve"),
                     SOURCE.replace(b"--analytics-default-enabled", b"--other")):
            with self.subTest(data=data):
                self.target.write_bytes(data)
                with self.assertRaises(installer.Error):
                    self.install()
                self.assertEqual(self.target.read_bytes(), data)
                self.assertFalse(self.base.exists())

    def test_reject_missing_marker(self):
        self.install()
        edited = self.target.read_bytes().replace(installer.MARKER.encode(), b"")
        self.target.write_bytes(edited)
        with self.assertRaises(installer.Error):
            self.load()
        self.assertEqual(self.target.read_bytes(), edited)

    def test_restore_requires_manifest(self):
        folder = self.install()
        patched = self.target.read_bytes()
        (folder / "manifest.json").unlink()
        with self.assertRaises(FileNotFoundError):
            self.load().restore()
        self.assertEqual(self.target.read_bytes(), patched)

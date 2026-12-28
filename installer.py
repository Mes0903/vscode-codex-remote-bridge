"""Locate the installed Linux extension and change only its default CLI selector."""

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import tempfile

from vscode_codex_remote_bridge import PROJECT_NAME, VSCODE_ARGS

BRIDGE = Path(__file__).with_name("vscode_codex_remote_bridge.py")
BACKUP = "extension.js.original"
MARKER = f"/*{PROJECT_NAME}*/"
# Match a narrowly defined selector, independent of minified variable names.
# Leave an explicitly configured chatgpt.cliExecutable in control.
PREFIX = re.compile(
    r'\("cliExecutable"\);if\((?P<var>[\w$]+)&&(?P=var)\.trim\(\)\.length>0\)'
    r'return (?P=var);'
)
BUNDLED = re.compile(
    r'let (?P<dir>[\w$]+)=[\w$]+\(\),(?P<exe>[\w$]+)=process\.platform'
    r'==="win32"\?"codex\.exe":"codex";return [\w$]+\.Uri\.joinPath\([\w$]+,'
    r'`\$\{(?P=dir)\}/\$\{(?P=exe)\}`\)\.fsPath(?=\})'
)
LAUNCH = re.compile(r'"Spawning codex app-server"\),[\w$]+=[\w$]+\(this\.extensionUri,this\.homeProbe,(\[[^\]]+\])\)')
REDIRECT = re.compile(r'return ' + re.escape(MARKER) + r'(?P<path>"(?:[^"\\]|\\.)*")(?=\})')


class Error(Exception):
    """A failed safety check or an unsupported extension layout."""


def ensure(condition, message):
    if not condition:
        raise Error(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path):
    info = path.lstat()
    ensure(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid(),
           f"{path} must be a regular file you own. Symlinks are not allowed.")
    return path.read_bytes()


def extension_roots():
    home = Path.home()
    desktops = {home / ".vscode", home / ".vscode-insiders"}
    servers = {home / ".vscode-server", home / ".vscode-server-insiders"}
    if os.getenv("VSCODE_AGENT_FOLDER"):
        servers.add(Path(os.environ["VSCODE_AGENT_FOLDER"]).expanduser())
    return desktops, servers


def is_desktop_server_pair(candidates):
    if len(candidates) != 2:
        return False
    desktops, servers = extension_roots()
    roots = {directory.parent.parent for directory in candidates}
    return len(roots & (desktops - servers)) == 1 and len(roots & (servers - desktops)) == 1


def registered_versions(index):
    try:
        items = json.loads(read_file(index))
        ensure(isinstance(items, list), f"Invalid extension index: {index}")
        return [(item["relativeLocation"], item.get("version")) for item in items
                if item["identifier"]["id"].lower() == "openai.chatgpt"]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise Error(f"Cannot read the Codex registration in {index}.") from exc


def discover():
    """Prefer VS Code's installed-extension index over leftover directories."""
    desktops, servers = extension_roots()
    found = set()
    for folder in desktops | servers:
        base = folder / "extensions"
        candidates = {p for p in base.glob("openai.chatgpt-*") if (p / "package.json").is_file()}
        index = base / "extensions.json"
        if index.is_file():
            try:
                active = {name for name, _ in registered_versions(index)}
                candidates = {p for p in candidates if p.name in active}
            except (Error, ValueError, TypeError, AttributeError, KeyError, OSError):
                # Never select an obsolete version on a damaged index.
                continue
        found.update(p.resolve() for p in candidates)
    return sorted(found)


def selector(js):
    matches = list(PREFIX.finditer(js))
    ensure(len(matches) == 1, "Expected exactly one cliExecutable selector in the extension.")
    return matches[0].end()


def rewrite(data, executable):
    js = data.decode()
    start = selector(js)
    fallback = BUNDLED.match(js, start)
    ensure(fallback and MARKER not in js, "Unrecognized default CLI path. No changes made.")
    calls = LAUNCH.findall(js)
    ensure(len(calls) == 1 and json.loads(calls[0]) == VSCODE_ARGS,
           "The extension uses unsupported launch arguments.")
    replacement = "return " + MARKER + json.dumps(str(executable))
    return (js[:start] + replacement + js[fallback.end():]).encode()


def syntax_check(node, js):
    result = subprocess.run([node, "--check", "--input-type=commonjs"], input=js,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            timeout=30, env={"PATH": os.defpath})
    ensure(result.returncode == 0, "Node.js syntax check failed. The extension is unchanged.")


def write_private(path, data, mode=0o600):
    with path.open("xb") as stream:
        os.fchmod(stream.fileno(), mode)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def replace(path, expected, new):
    """Use a sibling file so a failed write cannot truncate the extension."""
    mode = path.lstat().st_mode & 0o777
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".bridge-") as tmp:
        staged = Path(tmp) / path.name
        write_private(staged, new, mode)
        ensure(read_file(path) == expected,
               "The extension changed during this operation. Refusing to overwrite it.")
        os.replace(staged, path)
    ensure(read_file(path) == new, "Could not verify the updated file. Check the backup.")


def extension_version(root):
    meta = json.loads(read_file(root / "package.json"))
    ensure(isinstance(meta, dict) and meta.get("name") == "chatgpt"
           and meta.get("publisher") == "openai"
           and meta.get("main") in ("out/extension.js", "./out/extension.js"),
           "The directory does not contain a supported OpenAI Codex extension.")
    return str(meta.get("version", "unknown"))


def bridge_files(home):
    launcher = "#!/bin/sh\n"
    if home:
        launcher += "export CODEX_HOME=" + shlex.quote(str(home)) + "\n"
    launcher += f'exec python3 -ISB "${{0%/*}}/{BRIDGE.name}" "$@"\n'
    return {BRIDGE.name: read_file(BRIDGE), "run": launcher.encode()}


class Extension:
    def __init__(self, directory):
        root = Path(directory).expanduser().resolve(strict=True)
        self.directory = root
        self.extensions_dir = root.parent
        self.version = extension_version(root)
        self.target = root / "out" / "extension.js"
        ensure(self.target.resolve() == self.target,
               "The extension entry point must not use symlinks.")
        self.data = read_file(self.target)
        js = self.data.decode()
        pos = selector(js)
        redirect = REDIRECT.match(js, pos)
        self.path = None
        if redirect:
            self.path = Path(json.loads(redirect["path"]))
            ensure(self.path.is_absolute() and self.path.name == "run",
                   "The extension already uses a different CLI path. No changes made.")
        else:
            ensure(BUNDLED.match(js, pos) and MARKER not in js,
                   "Unrecognized CLI path. No changes made.")

    def original(self, directory=None):
        """Accept only a backup that recreates every byte of the current file."""
        ensure(self.path, "The extension is not using the bridge.")
        folder = Path(directory).expanduser().absolute() if directory else self.path.parent
        mode = folder.lstat()
        ensure(stat.S_ISDIR(mode.st_mode) and mode.st_uid == os.getuid() and not mode.st_mode & 0o077,
               "You must own the backup directory and have exclusive access to it.")
        original = read_file(folder / BACKUP)
        meta = json.loads(read_file(folder / "manifest.json"))
        ensure(isinstance(meta, dict) and meta.get("target") == str(self.target)
               and meta.get("version") == self.version
               and meta.get("original") == digest(original)
               and meta.get("patched") == digest(self.data),
               "The files do not match the installation manifest. Refusing to overwrite.")
        ensure(rewrite(original, self.path) == self.data,
               "The backup does not match the current extension. Refusing to overwrite.")
        return original

    def verify(self):
        self.original()
        ensure(os.access(self.path, os.X_OK), "The bridge is missing or not executable.")
        folder = self.path.parent
        meta = json.loads(read_file(folder / "manifest.json"))
        for name in ("run", BRIDGE.name):
            ensure(digest(read_file(folder / name)) == meta.get(name),
                   f"The installed copy of {name} has changed.")

    def install(self, base, node, home=None, dry_run=False, *, template=None):
        ensure(not self.path, "The bridge is already installed. Restore the extension first.")
        base = base.expanduser().resolve()
        ensure(not base.is_relative_to(self.directory),
               "Choose a backup directory outside the extension.")
        # Never execute code from a mutable project checkout when the editor starts.
        files = bridge_files(home) if template is None else template
        # Preflight before creating any backup or state directory.
        ensure(os.access(self.target.parent, os.W_OK | os.X_OK),
               "Cannot write to the extension directory.")
        parent = next(p for p in (base, *base.parents) if p.exists())
        ensure(parent.is_dir() and os.access(parent, os.W_OK | os.X_OK),
               f"Cannot write to directory {parent}.")
        if base.exists():
            info = base.stat()
            ensure(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                   "Use --data-dir to select a private directory you own with permissions 700.")
        trial = rewrite(self.data, base / "preview" / "run")
        syntax_check(node, trial)
        if dry_run:
            return
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = base.stat()
        ensure(info.st_uid == os.getuid() and not info.st_mode & 0o077,
               "You must own the installation directory and set its permissions to 700.")
        folder = Path(tempfile.mkdtemp(prefix="install-", dir=base))
        patched = rewrite(self.data, folder / "run")
        syntax_check(node, patched)
        meta = {"target": str(self.target), "version": self.version,
                "original": digest(self.data), "patched": digest(patched),
                BRIDGE.name: digest(files[BRIDGE.name]), "run": digest(files["run"])}
        files = {**files, BACKUP: self.data, "manifest.json": (json.dumps(meta, indent=2) + "\n").encode()}
        for name, contents in files.items():
            write_private(folder / name, contents, 0o700 if name == "run" else 0o600)
            ensure(read_file(folder / name) == contents,
                   f"Could not verify {name}. Installation canceled.")
        print(f"Backup directory  {folder}")
        if template is not None:
            active = registered_versions(self.extensions_dir / "extensions.json")
            ensure(active == [(self.directory.name, self.version)], "Codex registration changed. Run sync again.")
        replace(self.target, self.data, patched)
        return folder

    def restore(self, directory=None, dry_run=False):
        original = self.original(directory)
        if not dry_run:
            replace(self.target, self.data, original)

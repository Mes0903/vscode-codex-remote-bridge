"""Reapply the bridge to registered Codex updates on opted-in extension roots."""

from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys

from installer import (
    BRIDGE, PROJECT_NAME, Error, Extension, digest, ensure, read_file, registered_versions,
    replace, write_private,
)


UNIT = f"{PROJECT_NAME}-sync"
HEADER = f"# Managed by {PROJECT_NAME}\n"
DEFAULT_DELAY = 2
MAX_DELAY = 60
DELAY_PREFIX = "ExecStartPre=/usr/bin/sleep "
START_LIMIT_SECONDS = 10


def systemctl(*args):
    try:
        return subprocess.run(["systemctl", "--user", *args], check=True, timeout=30,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise Error(f"systemctl --user {args[0]} failed: {getattr(exc, 'stderr', None) or exc}") from exc


def recover(*args):
    try:
        systemctl(*args)
    except Error as exc:
        print(f"Could not restore systemd state: {exc}", file=sys.stderr)


def registered_extension(root):
    index = root / "extensions.json"
    versions = registered_versions(index)
    if not versions:
        return None
    ensure(len(versions) == 1, f"Multiple Codex versions registered in {index}.")
    name, version = versions[0]
    ensure(isinstance(name, str) and name.startswith("openai.chatgpt-") and Path(name).name == name,
           f"Invalid Codex directory in {index}.")
    directory = root / name
    ensure(directory.resolve() == directory, f"Refusing linked extension directory: {directory}")
    ext = Extension(directory)
    ensure(version and version == ext.version, f"Version mismatch in {index}.")
    return ext


def unit_path(path):
    value = str(path)
    ensure(path.is_absolute() and value.isprintable() and not value.endswith("\\"),
           f"Unsupported systemd path: {value!r}")
    return value.replace("%", "%%")


def argument(path):
    value = unit_path(path).replace("$", "$$").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{value}"'


def update_file(path, contents):
    if path.exists():
        previous = read_file(path)
        if contents is None:
            path.unlink()
        elif contents != previous:
            replace(path, previous, contents)
    elif contents is not None:
        write_private(path, contents)


class AutoPatch:
    def __init__(self, directory=None):
        config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
        self.directory = directory or config / PROJECT_NAME
        self.state = self.directory / "targets.json"
        self.units = self.directory.parent / "systemd/user"
        self.service = self.units / (UNIT + ".service")

    @contextmanager
    def lock(self, extensions=()):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(descriptor)
            ensure(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                   f"Expected a private directory owned by you: {self.directory}")
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            for ext in extensions:
                ensure(read_file(ext.target) == ext.data, f"{ext.target} changed. Run the command again.")
            yield
        finally:
            os.close(descriptor)

    def targets(self):
        if not self.state.exists():
            return {}
        targets = json.loads(read_file(self.state))
        ensure(isinstance(targets, dict), f"Invalid auto-patch configuration: {self.state}")
        return targets

    def configured_delay(self):
        if self.service.exists():
            for line in read_file(self.service).decode().splitlines():
                if line.startswith(DELAY_PREFIX):
                    delay = int(line.removeprefix(DELAY_PREFIX))
                    ensure(1 <= delay <= MAX_DELAY, f"Invalid auto-patch delay in {self.service}.")
                    return delay
        return None

    def status(self):
        targets = self.targets()
        if not targets:
            print("Auto-patch disabled.")
            return
        try:
            state = systemctl("is-active", UNIT + ".path")
        except Error:
            state = "inactive or systemd unavailable"
        print(f"Auto-patch watcher: {state}")
        delay = self.configured_delay()
        if delay is not None:
            print(f"Auto-patch delay: {delay} s")
        for root in targets:
            print(f"  {root}/extensions.json")

    def enable(self, extensions, node, *, delay=None):
        targets = self.targets()
        for ext in extensions:
            root = ext.extensions_dir
            current = registered_extension(root)
            ensure(current and current.target == ext.target and current.path,
                   f"Install the bridge on the registered Codex extension in {root} first.")
            current.verify()
            folder = current.path.parent
            targets[str(root)] = {
                "node": node, "template": str(folder),
                "hashes": {name: digest(read_file(folder / name)) for name in ("run", BRIDGE.name)},
            }
        self.configure(targets, install_worker=True, delay=delay)
        self.sync()

    def disable(self, extensions=None):
        targets = self.targets()
        remove = {str(ext.extensions_dir) for ext in extensions} if extensions is not None else set(targets)
        if remove.intersection(targets):
            self.configure({key: value for key, value in targets.items() if key not in remove})
        elif extensions is None:
            print("Auto-patch already disabled.")

    def configure(self, targets, install_worker=False, *, delay=None):
        path_unit = self.units / (UNIT + ".path")
        service = self.service
        previous = self.state.exists()
        changes = {self.state: None, path_unit: None, service: None}
        for unit in (path_unit, service):
            if unit.exists():
                ensure(read_file(unit).startswith(HEADER.encode()), f"Refusing to overwrite {unit}.")
        worker = self.directory / "auto_patch.py"
        if install_worker or not targets:
            for name in (worker.name, "installer.py", BRIDGE.name):
                copy = self.directory / name
                ensure(previous or not copy.exists(), f"Refusing to overwrite {copy}.")
                changes[copy] = read_file(Path(__file__).with_name(name)) if install_worker else None
        if targets:
            if delay is None:
                delay = self.configured_delay() or DEFAULT_DELAY
            burst = max(6, START_LIMIT_SECONDS // delay + 1)
            self.units.mkdir(parents=True, exist_ok=True)
            changes[self.state] = (json.dumps(targets, indent=2) + "\n").encode()
            watch = "".join(f"PathChanged={unit_path(Path(root) / 'extensions.json')}\n"
                            for root in sorted(targets))
            changes[path_unit] = (HEADER + "[Path]\n" + watch + "\n[Install]\nWantedBy=default.target\n").encode()
            changes[service] = (
                HEADER + f"[Unit]\nStartLimitIntervalSec={START_LIMIT_SECONDS}s\nStartLimitBurst={burst}\n\n"
                "[Service]\nType=oneshot\nUMask=0077\n"
                f"{DELAY_PREFIX}{delay}\n"
                f"ExecStart={argument(Path(sys.executable))} -ESB {argument(worker)}\n"
                "\n[Install]\nWantedBy=default.target\n"
            ).encode()
        with ExitStack() as rollback:
            if previous:
                rollback.callback(recover, "restart", path_unit.name)
                rollback.callback(recover, "enable", path_unit.name, service.name)
                rollback.callback(recover, "daemon-reload")
            if not targets:
                systemctl("disable", "--now", path_unit.name, service.name)
            for path, contents in changes.items():
                old = read_file(path) if path.exists() else None
                update_file(path, contents)
                rollback.callback(update_file, path, old)
            systemctl("daemon-reload")
            if targets:
                if not previous:
                    rollback.callback(recover, "disable", "--now", path_unit.name, service.name)
                systemctl("enable", path_unit.name, service.name)
                systemctl("restart", path_unit.name)
            rollback.pop_all()
        print("Auto-patch enabled." if targets else "Auto-patch disabled.")

    def sync(self, dry_run=False):
        targets = self.targets()
        if not targets:
            print("Auto-patch disabled. No targets to sync.")
            return
        errors = []
        for root, target in targets.items():
            try:
                ext = registered_extension(Path(root))
                if not ext:
                    print(f"No Codex extension registered in {root}.")
                    continue
                if ext.path:
                    ext.verify()
                    print(f"Already patched: {ext.target}")
                    continue
                folder = Path(target["template"])
                files = {name: read_file(folder / name) for name in ("run", BRIDGE.name)}
                ensure(all(digest(data) == target["hashes"][name] for name, data in files.items()),
                       f"Bridge template changed: {folder}")
                ext.install(folder.parent, target["node"], template=files, dry_run=dry_run)
                if dry_run:
                    print(f"Would patch: {ext.target}")
                else:
                    Extension(ext.directory).verify()
                    print(f"Patched {ext.target}. Reload any window already using this version.")
            except (Error, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                errors.append(f"{root}: {exc}")
        if errors:
            raise Error("\n".join(errors))


if __name__ == "__main__":
    watcher = AutoPatch(Path(__file__).resolve().parent)
    try:
        with watcher.lock():
            watcher.sync()
    except (Error, OSError, ValueError) as exc:
        sys.exit(f"Auto-patch failed: {exc}")

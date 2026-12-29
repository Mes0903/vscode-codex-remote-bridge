"""Identify standalone VS Code writers and stop one explicitly selected process."""
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import select
import signal
import time

from installer import Error, ensure, extension_roots, extension_version, read_file
from vscode_codex_remote_bridge import VSCODE_ARGS


EXIT_TIMEOUT = 5
THREAD_LOCK = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.lock")


@dataclass(frozen=True)
class Writer:
    pid: int
    started: int
    executable: Path
    locks: dict[Path, tuple[int, int]]

    def summary(self):
        boot = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
        start = datetime.fromtimestamp(boot + self.started / os.sysconf("SC_CLK_TCK"))
        return f"PID {self.pid}  |  Started {start:%Y-%m-%d %H:%M:%S}  |  Locked sessions: {len(self.locks)}"

    def protected(self, parents):
        current = os.getenv("CODEX_THREAD_ID")
        return self.pid in parents or any(path.stem == current for path in self.locks)


def process_stat(pid):
    fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
    return int(fields[1]), int(fields[19])


def ancestors():
    parents = set()
    pid = os.getpid()
    while pid > 1 and pid not in parents:
        parents.add(pid)
        pid, _ = process_stat(pid)
    return parents


def write_locks():
    owners = {}
    for line in Path("/proc/locks").read_text().splitlines():
        fields = line.split()
        if len(fields) != 8 or fields[2:4] != ["ADVISORY", "WRITE"] or fields[6:] != ["0", "EOF"]:
            continue
        major, minor, inode = fields[5].split(":")
        owners[os.makedev(int(major, 16), int(minor, 16)), int(inode)] = int(fields[4])
    return owners


def writer(pid, owners, roots, directory):
    process = Path(f"/proc/{pid}")
    if pid <= 1 or process.stat().st_uid != os.getuid():
        return None
    executable = Path(os.readlink(process / "exe").removesuffix(" (deleted)"))
    if not executable.match("bin/linux-*/codex"):
        return None
    extension = executable.parents[2]
    if directory:
        if extension != directory:
            return None
    elif extension.parent not in roots or not extension.name.startswith("openai.chatgpt-"):
        return None
    args = (process / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    if args[1:] != [os.fsencode(arg) for arg in VSCODE_ARGS]:
        return None
    _, started = process_stat(pid)
    locks = {}
    for link in (process / "fd").iterdir():
        try:
            path = link.readlink()
            if path.parent.name != "thread-writer-locks" or not THREAD_LOCK.fullmatch(path.name):
                continue
            info = link.stat()
        except FileNotFoundError:
            continue
        key = (info.st_dev, info.st_ino)
        if owners.get(key) == pid:
            locks[path] = key
    return Writer(pid, started, executable, locks) if locks else None


def default_roots():
    desktops, servers = extension_roots()
    return {(root / "extensions").resolve() for root in desktops | servers}


def writers(extension_dir=None):
    directory = extension_dir.expanduser().resolve() if extension_dir else None
    if directory:
        extension_version(directory)
    roots = default_roots()
    owners = write_locks()
    found = []
    for pid in sorted(set(owners.values())):
        try:
            candidate = writer(pid, owners, roots, directory)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if candidate:
            found.append(candidate)
    return found


def session_names(index):
    try:
        lines = read_file(index).splitlines()
    except (OSError, Error):
        return {}
    names = {}
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            continue
        title = entry.get("thread_name")
        if isinstance(title, str):
            names[entry["id"]] = "".join(char for char in title[:120] if char.isprintable())
    return names


def show_sessions(target):
    print(f"  Executable: {target.executable}")
    for home in sorted({path.parent.parent for path in target.locks}):
        names = session_names(home / "session_index.jsonl")
        for path in sorted(target.locks):
            if path.parent.parent == home:
                print(f"  {path.stem}  {names.get(path.stem, '')}".rstrip())


def stop(target, extension_dir=None):
    ensure(hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"),
           "Cleanup requires Linux pidfd support. No signal sent.")
    handle = os.pidfd_open(target.pid)
    try:
        ensure(target in writers(extension_dir) and not target.protected(ancestors()),
               "The process or its session locks changed. Run cleanup again.")
        signal.pidfd_send_signal(handle, signal.SIGTERM)
        exited, _, _ = select.select([handle], [], [], EXIT_TIMEOUT)
        ensure(exited, f"PID {target.pid} is still running. No further signal sent.")
    finally:
        os.close(handle)
    ensure(not set(target.locks.values()).intersection(write_locks()),
           "The process exited but some files are still locked. Check status again.")
    print(f"PID {target.pid} exited and released its session locks.")

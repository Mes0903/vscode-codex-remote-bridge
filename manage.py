#!/usr/bin/env python3
"""Interactive setup and rollback for VS Code Codex Remote Bridge."""

import argparse
import asyncio
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

if sys.version_info < (3, 11) or sys.platform != "linux":
    sys.exit("Use Python 3.11 or later on the Linux host running the VS Code extension.")

import vscode_codex_remote_bridge as bridge
import cleanup
from auto_patch import DEFAULT_DELAY, MAX_DELAY, AutoPatch
from installer import (
    BACKUP, Error, Extension, discover, extension_roots, extension_version, is_desktop_server_pair,
)


ACTIONS = {
    "status": "Show installation status",
    "check": "Check the Codex connection",
    "install": "Install the bridge",
    "restore": "Restore the original launcher",
    "enable": "Enable automatic patching for selected extensions",
    "disable": "Disable automatic patching for all extensions",
    "sync": "Patch updates in the monitored extension directories",
    "cleanup": "Review and stop a standalone VS Code Codex process holding session locks",
}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Share one local Codex service between the VS Code sidebar and your phone."
    )
    parser.add_argument("action", choices=ACTIONS, nargs="?", help="omit to open the interactive menu")
    parser.add_argument("--extension-dir", type=Path, help="Codex extension directory containing package.json")
    parser.add_argument("--node", help="Node.js executable for syntax checks")
    parser.add_argument("--delay", type=int, metavar="SECONDS",
                        help=f"wait before automatic sync (enable or interactive install, 1-{MAX_DELAY} seconds, "
                             f"default: {DEFAULT_DELAY})")
    parser.add_argument("--codex-home", type=Path, help="Codex data directory (defaults to CODEX_HOME or ~/.codex)")
    parser.add_argument("--data-dir", type=Path, help="private directory for the bridge and backups")
    parser.add_argument("--backup-dir", type=Path, help="location of a backup that you moved")
    parser.add_argument("--dry-run", action="store_true",
                        help="preview install, restore, sync, or cleanup without changes")
    parser.add_argument("--non-interactive", action="store_true",
                        help="skip prompts and fail if required information is missing; cleanup only previews")
    args = parser.parse_args()
    args.interactive = sys.stdin.isatty() and not args.non_interactive
    if not args.action:
        if args.interactive:
            for i, title in enumerate(ACTIONS.values(), 1):
                print(f"  {i}. {title}")
            args.action = list(ACTIONS)[select_number(len(ACTIONS))]
        else:
            args.action = "status"
    if args.dry_run and args.action not in ("install", "restore", "sync", "cleanup"):
        parser.error("--dry-run requires install, restore, sync, or cleanup")
    if args.backup_dir and args.action != "restore":
        parser.error("--backup-dir requires restore")
    if args.data_dir and args.action != "install":
        parser.error("--data-dir requires install")
    if args.node and args.action not in ("install", "enable"):
        parser.error("--node requires install or enable")
    if args.delay is not None:
        if args.action != "enable" and not (args.action == "install" and args.interactive and not args.dry_run):
            parser.error("--delay requires enable or an interactive install")
        if not 1 <= args.delay <= MAX_DELAY:
            parser.error(f"--delay must be between 1 and {MAX_DELAY} seconds")
    if args.extension_dir and args.action not in ("status", "install", "restore", "enable", "cleanup"):
        parser.error("--extension-dir requires status, install, restore, enable, or cleanup")
    if args.codex_home and args.action not in ("check", "install"):
        parser.error("--codex-home requires check or install")
    return args


def select_number(count):
    while True:
        choice = input("Enter a number or press Enter to cancel: ").strip()
        if not choice:
            raise KeyboardInterrupt
        if choice.isdecimal() and 1 <= int(choice) <= count:
            return int(choice) - 1
        print(f"Choose a number from 1 to {count}.")


def ask_path(prompt, optional=False):
    value = input(prompt).strip()
    if len(value) >= 2 and value[0] in ("'", '"') and value[0] == value[-1]:
        value = value[1:-1]
    if not value:
        if optional:
            return None
        raise KeyboardInterrupt
    return Path(value).expanduser().absolute()


def select_targets(candidates, single):
    desktops, servers = extension_roots()
    custom = 1 if single else 2
    choices = {str(number): path for number, path in enumerate(candidates, custom + 1)}
    print("Codex extensions on this host:")
    if single:
        print("  --backup-dir applies to one extension only.")
    else:
        print("  1. All extensions")
    print(f"  {custom}. Enter a different path")
    for number, path in choices.items():
        root = path.parent.parent
        label = "VS Code"
        if root in desktops:
            label = "VS Code desktop"
        elif root in servers:
            label = "VS Code Server"
        if root.name in (".vscode-insiders", ".vscode-server-insiders"):
            label += " (Insiders)"
        try:
            version = extension_version(path)
        except (Error, OSError, ValueError):
            version = "unknown"
        print(f"  {number}. {label}  |  Codex {version}\n     {path}")
    prompt = "Select one number" if single else "Select numbers (e.g. 3,4 or 3 4)"
    while True:
        choice = input(f"{prompt}, or press Enter to cancel: ").strip()
        if not choice:
            raise KeyboardInterrupt
        if choice == str(custom):
            return []
        if choice == "1" and not single:
            return candidates
        numbers = re.split(r"\s*,\s*|\s+", choice)
        if all(number in choices for number in numbers) and (not single or len(numbers) == 1):
            return [choices[number] for number in dict.fromkeys(numbers)]
        print("Choose one number." if single else "Select extension numbers, or choose all or a custom path separately.")


def choose_extensions(args):
    path = args.extension_dir
    if not path:
        candidates = discover()
        if len(candidates) == 1:
            path = candidates[0]
        elif candidates:
            if args.interactive:
                selected = select_targets(candidates, single=bool(args.backup_dir))
                if selected:
                    return [Extension(directory) for directory in selected]
            elif not args.backup_dir and is_desktop_server_pair(candidates):
                return [Extension(directory) for directory in candidates]
            else:
                print("Found multiple Codex extensions. Choose one with --extension-dir:")
                for entry in candidates:
                    print(f"  {entry}")
        else:
            print("No registered Codex extension found.")
    while True:
        if path:
            try:
                return [Extension(path)]
            except (Error, OSError, ValueError) as exc:
                if not args.interactive:
                    raise
                print(f"Cannot use this directory. {exc}")
        if not args.interactive:
            raise Error("Use --extension-dir to specify the extension directory containing package.json.")
        path = ask_path("Enter the Codex extension directory or press Enter to cancel: ")


def find_node(args):
    candidate = args.node or "node"
    while True:
        node = shutil.which(os.path.expanduser(candidate))
        if node:
            return str(Path(node).absolute())
        if not args.interactive:
            raise Error("Node.js not found. Use --node to specify the executable.")
        candidate = str(ask_path("Node.js not found. Enter the full path to the node executable: "))


def codex_home(args, probe):
    explicit = args.codex_home or os.environ.get("CODEX_HOME")
    home = Path(explicit).expanduser().absolute() if explicit else None
    while True:
        try:
            if probe:
                status = asyncio.run(bridge.check(home))
                print(f"Local Codex service reached. Remote control is {status}.")
                if status != "connected":
                    raise Error("Check that remote control is enabled.")
            else:
                bridge.endpoint(home)
                if home:
                    print(f"The launcher will use CODEX_HOME={home}")
            return home
        except (OSError, ValueError, KeyError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            print("Cannot access the Codex socket. Run 'codex remote-control start' and check directory permissions.")
        if not args.interactive:
            if not probe and not home:
                print("Continuing installation. Start the shared service before reloading VS Code.")
                return None
            raise Error("Use --codex-home to specify the directory containing app-server-control.")
        default = "cancel" if probe else "use the VS Code environment"
        prompt = f"Enter the Codex data directory or press Enter to {default}: "
        home = ask_path(prompt, optional=not probe)
        if not home:
            return None


def confirm(args):
    if args.interactive and not args.dry_run:
        if input("Continue? [y/N] ").strip().lower() not in {"y", "yes"}:
            raise KeyboardInterrupt


def warn_about_writers(args, extensions):
    try:
        directory = None
        if args.extension_dir or (len(extensions) == 1
                                  and extensions[0].extensions_dir not in cleanup.default_roots()):
            directory = extensions[0].directory
        writers = cleanup.writers(directory)
    except (Error, OSError, ValueError) as exc:
        print(f"Could not check session locks: {exc}")
        return
    if writers:
        print("Warning: standalone VS Code Codex processes still hold session locks:")
        for writer in writers:
            print(f"  {writer.summary()}")
        option = f" --extension-dir {shlex.quote(str(directory))}" if directory else ""
        print(f"Review them in a separate terminal:\n  python3 manage.py cleanup{option}")


def cleanup_writers(args):
    writers = cleanup.writers(args.extension_dir)
    if not writers:
        print("No standalone VS Code Codex processes with session locks found.")
        return
    preview = args.dry_run or not args.interactive
    parents = cleanup.ancestors()
    choices = []
    for writer in writers:
        if writer.protected(parents):
            print(f"  {writer.summary()}  (current process tree or session, protected)")
        else:
            choices.append(writer)
            print(f"  {len(choices)}. {writer.summary()}")
        if preview:
            cleanup.show_sessions(writer)
    if preview:
        print("Preview only. No signals sent.")
        return
    if not choices:
        print("Run cleanup from a separate terminal after your work is finished.")
        return
    target = choices[select_number(len(choices))]
    print(target.summary())
    cleanup.show_sessions(target)
    print(f"Stopping PID {target.pid} disconnects ALL its sessions and may interrupt running tasks.")
    print("Cleanup does not delete conversation history.")
    confirm(args)
    cleanup.stop(target, args.extension_dir)


def backup_directory(args, ext):
    directory = args.backup_dir
    while True:
        try:
            ext.original(directory)
            return directory
        except FileNotFoundError:
            if not args.interactive:
                raise Error(f"Missing backup for {ext.target}. Specify --extension-dir and --backup-dir.")
            directory = ask_path(f"Backup missing for {ext.target}. Enter the backup directory: ")


def manage_extensions(args, watcher, extensions):
    pending = []
    for ext in extensions:
        print(f"Codex {ext.version}  {ext.directory}")
        if ext.path:
            print(f"Bridge  {ext.path}")
            print(f"Original backup  {ext.path.parent / BACKUP}")
            if args.action == "restore":
                pending.append(ext)
            else:
                ext.verify()
                print("Bridge installed. Original backup verified.")
        else:
            print("The extension is using its original launcher.")
            if args.action == "install":
                pending.append(ext)
    monitored = watcher.targets() if args.action == "restore" else {}
    stop = [ext for ext in extensions if str(ext.extensions_dir) in monitored]
    for ext in stop:
        print(f"Restore will stop automatic patching in {ext.extensions_dir}.")
    if not pending and not stop:
        return

    if args.action == "install":
        node = find_node(args)
        home = codex_home(args, probe=False)
        data_home = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
        base = args.data_dir or data_home / bridge.PROJECT_NAME
        print(f"Bridge and backup directory  {base.expanduser().resolve()}")
        print("Installation changes out/extension.js for every window using the selected extensions.")
        for ext in pending:
            ext.install(base, node, home, dry_run=True)
        if not args.dry_run:
            confirm(args)
            with watcher.lock(pending):
                for ext in pending:
                    ext.install(base, node, home)
            if args.interactive and all((ext.extensions_dir / "extensions.json").is_file() for ext in extensions):
                print("Bridge installed. Automatic patching is optional.")
                answer = input("Enable automatic patching after extension updates with systemd? [y/N] ")
                if answer.strip().lower() in {"y", "yes"}:
                    with watcher.lock():
                        watcher.enable(extensions, node, delay=args.delay)
    else:
        backups = [(ext, backup_directory(args, ext)) for ext in pending]
        if not args.dry_run:
            confirm(args)
            with watcher.lock(extensions):
                watcher.disable(extensions)
                for ext, directory in backups:
                    ext.restore(directory)
    if args.dry_run:
        print("Dry run passed. No files were written.")
    else:
        print("Done. When your work is finished, run 'Developer: Reload Window' in VS Code.")


def main():
    args = parse_args()
    watcher = AutoPatch()
    if args.action == "check":
        codex_home(args, probe=True)
    elif args.action == "cleanup":
        cleanup_writers(args)
    elif args.action == "enable":
        extensions = choose_extensions(args)
        node = find_node(args)
        with watcher.lock():
            watcher.enable(extensions, node, delay=args.delay)
    elif args.action == "disable":
        with watcher.lock():
            watcher.disable()
    elif args.action == "sync":
        if args.dry_run:
            watcher.sync(dry_run=True)
        else:
            with watcher.lock():
                watcher.sync()
    else:
        if args.action == "status":
            watcher.status()
        extensions = choose_extensions(args)
        manage_extensions(args, watcher, extensions)
        if args.action in ("install", "status"):
            warn_about_writers(args, extensions)


if __name__ == "__main__":
    try:
        os.umask(0o077)
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("Canceled.")
    except (Error, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Operation failed. {exc}")

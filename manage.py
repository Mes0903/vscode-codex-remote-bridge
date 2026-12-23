#!/usr/bin/env python3
"""Interactive setup and rollback for VS Code Codex Remote Bridge."""

import argparse
import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import sys

if sys.version_info < (3, 11) or sys.platform != "linux":
    sys.exit("Use Python 3.11 or later on the Linux host running the VS Code extension.")

import vscode_codex_remote_bridge as bridge
from installer import BACKUP, Error, Extension, discover


ACTIONS = {
    "status": "Show installation status",
    "check": "Check the Codex connection",
    "install": "Install the bridge",
    "restore": "Restore the original launcher",
}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Share one local Codex service between the VS Code sidebar and your phone."
    )
    parser.add_argument("action", choices=ACTIONS, nargs="?", help="omit to open the interactive menu")
    parser.add_argument("--extension-dir", type=Path, help="Codex extension directory containing package.json")
    parser.add_argument("--node", help="Node.js executable for syntax checks")
    parser.add_argument("--codex-home", type=Path, help="Codex data directory (defaults to CODEX_HOME or ~/.codex)")
    parser.add_argument("--data-dir", type=Path, help="private directory for the bridge and backups")
    parser.add_argument("--backup-dir", type=Path, help="location of a backup that you moved")
    parser.add_argument("--dry-run", action="store_true", help="preview installation or restoration without writing files")
    parser.add_argument("--non-interactive", action="store_true",
                        help="skip prompts and fail if required information is missing")
    args = parser.parse_args()
    args.interactive = sys.stdin.isatty() and not args.non_interactive
    if not args.action:
        if args.interactive:
            for i, title in enumerate(ACTIONS.values(), 1):
                print(f"  {i}. {title}")
            args.action = list(ACTIONS)[select_number(len(ACTIONS))]
        else:
            args.action = "status"
    if args.dry_run and args.action not in ("install", "restore"):
        parser.error("--dry-run requires install or restore")
    if args.backup_dir and args.action != "restore":
        parser.error("--backup-dir requires restore")
    if (args.data_dir or args.node) and args.action != "install":
        parser.error("--data-dir and --node are only available with install")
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


def choose_extension(args):
    path = args.extension_dir
    if not path:
        candidates = discover()
        if len(candidates) == 1:
            path = candidates[0]
        elif candidates:
            print("Found multiple Codex extensions. Choose one.")
            for i, entry in enumerate(candidates, 1):
                print(f"  {i}. {entry}")
            if args.interactive:
                print(f"  {len(candidates) + 1}. Enter a different path")
                index = select_number(len(candidates) + 1)
                if index < len(candidates):
                    path = candidates[index]
        else:
            print("No registered Codex extension found.")
    while True:
        if path:
            try:
                return Extension(path)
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


def main():
    args = parse_args()
    if args.action == "check":
        codex_home(args, probe=True)
        return
    ext = choose_extension(args)
    print(f"Codex {ext.version}  {ext.target.parent.parent}")
    if ext.path:
        print(f"Bridge  {ext.path}")
        print(f"Original backup  {ext.path.parent / BACKUP}")
    if args.action == "status":
        if ext.path:
            ext.verify()
            print("Bridge installed. Original backup verified.")
        else:
            print("The extension is using its original launcher.")
        return
    if args.action == "install":
        if ext.path:
            ext.verify()
            print("Bridge already installed. To update it, run 'restore' first.")
            return
        node = find_node(args)
        home = codex_home(args, probe=False)
        data_home = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
        base = args.data_dir or data_home / bridge.PROJECT_NAME
        print(f"Bridge and backup directory  {base.expanduser().resolve()}")
        print("Installation changes out/extension.js for every VS Code window using this extension version.")
        confirm(args)
        ext.install(base, node, home, dry_run=args.dry_run)
    else:
        if not ext.path:
            print("The original launcher is already in place. Nothing to restore.")
            return
        directory = args.backup_dir
        while True:
            try:
                ext.original(directory)
                break
            except FileNotFoundError:
                if not args.interactive:
                    raise Error("Original backup not found. Use --backup-dir to specify its directory.")
                directory = ask_path("Backup not found. Enter the directory containing the original backup: ")
        if directory:
            print(f"Using the backup in {directory.expanduser().absolute()}")
        confirm(args)
        ext.restore(directory, dry_run=args.dry_run)
    if args.dry_run:
        print("Dry run passed. No files were written.")
    else:
        print("Done. When your work is finished, run 'Developer: Reload Window' in VS Code.")


if __name__ == "__main__":
    try:
        os.umask(0o077)
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("Canceled.")
    except (Error, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Operation failed. {exc}")

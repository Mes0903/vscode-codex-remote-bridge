# VS Code Codex Remote Bridge

Keep VS Code open on your Linux machine and pick up the same Codex conversation on your phone when you leave. The bridge connects the VS Code sidebar to the Codex service your phone already uses.

> This is an unofficial tool. Consider the risks before installing it. The codebase is small, so you can review it yourself or ask your coding agent to check it.

The installer backs up `out/extension.js` in the version of the VS Code Codex extension (`openai.chatgpt`) you select, then changes how the extension launches Codex by default. This affects every VS Code window that uses that extension version under your Linux account.

If you've set `chatgpt.cliExecutable`, the extension will keep using that executable. Clear the setting to use the bridge.

VS Code usually installs each extension version in a separate directory. After an update, the new version may start Codex without the bridge.

```
openai.chatgpt-26.1215.61830/  ← Bridge installed
openai.chatgpt-26.1220.12345/  ← New version after an update (example)
```

If the new version uses the original launcher, your phone may report that the session is already in use. After an update, run the first command below from the repository root. If the installer lists multiple versions, select the one VS Code is using.

```sh
python3 manage.py install --dry-run
python3 manage.py install
```

The first command checks compatibility without changing the extension. The installer uses regular expressions to find where the extension selects the Codex executable. It checks the launch arguments and uses Node.js to validate the syntax of the proposed JavaScript changes. It stops if it finds zero or multiple matches, the arguments differ, or the syntax check fails.

Once you see `Dry run passed. No files were written.`, run the second command and select the same extension version. Wait for any active tasks to finish, run `Developer: Reload Window` in VS Code, then check that you can resume the conversation on your phone.

## Set up another host

Run these commands on **the Linux host where the Codex extension runs**. If you use Remote - SSH, connect first and open a terminal on the remote host. Use your usual development account. You don't need sudo.

You'll need Python 3.11 or later, Node.js, the `openai.chatgpt` extension for VS Code, and a [standalone Codex CLI](https://developers.openai.com/codex/cli/) that supports remote control.

1. Check that you're signed in to ChatGPT on the host, then start [remote control](https://learn.chatgpt.com/docs/developer-commands?surface=cli#codex-remote-control).

   ```sh
   codex login status
   codex remote-control start
   ```

   If you're signed out, run `codex login` before `codex remote-control start`. If the new host needs pairing, run `codex remote-control pair`. Open ChatGPT on your phone, sign in to the same account and workspace, and follow the pairing instructions.

2. Open the interactive menu from the root of [vscode-codex-remote-bridge](https://github.com/Mes0903/vscode-codex-remote-bridge).

   ```sh
   python3 manage.py
   ```

   - Select **2. Check the Codex connection**. The message `Local Codex service reached. Remote control is connected.` confirms that the host is connected to the remote control service. You'll test the handoff to your phone in step 4.
   - Run `python3 manage.py` again and select **3. Install the bridge**.
     - If the installer can't find the extension, Node.js, or the Codex data directory, enter the requested path when prompted.
     - If it finds multiple extension versions, enter the number next to the version you want or select **Enter a different path** to specify the directory yourself.
     - Review the extension version, target directory, and backup location. Enter `y` at the `Continue? [y/N]` prompt to install.
   - Run `python3 manage.py` again and select **1. Show installation status**. The message `Bridge installed. Original backup verified.` confirms that the installed files and backup passed verification.

3. Wait for active tasks to finish, then run `Developer: Reload Window` from the VS Code Command Palette. Reload any other windows still using the old service once their tasks finish.

4. Open a saved conversation in the sidebar and leave the window open. On your phone, select the same host and conversation. Send a test message and check that it appears on both devices.

## Restore the original launcher

On the host where you installed the bridge, run `python3 manage.py` and select **4. Restore the original launcher**. Check the extension version and backup location, then enter `y` at the `Continue? [y/N]` prompt. You can restore the launcher even if the Codex service is offline.

You can also restore from the command line. The first command verifies the backup. If the check passes, run the second command to restore the launcher.

```sh
python3 manage.py restore --dry-run
python3 manage.py restore
```

After the restore, wait for active tasks to finish and run `Developer: Reload Window`. Restoring the launcher keeps the backup and leaves the service, phone pairing, and conversations intact. If you moved the backup, enter its current directory when prompted or pass `--backup-dir`.

The tool checks the extension path and version, the current `out/extension.js`, and the original backup. It refuses to overwrite the file if it has changed since installation or the backup doesn't match. If VS Code installed an update in a new directory and the old directory still exists, use `--extension-dir` to restore the old version's launcher.

To update the bridge itself, run `restore` with the version of the bridge you originally installed, then run `install` with the new version.

## Commands and paths

| Command | What it does |
| --- | --- |
| `python3 manage.py status` | Identifies the extension. If the bridge is installed, shows the installation and backup paths and verifies the files. |
| `python3 manage.py check` | Checks remote control status over a local socket without opening a conversation. |
| `python3 manage.py install --dry-run` | Checks the launch code, directory permissions, and JavaScript syntax without modifying the extension. |
| `python3 manage.py install` | Backs up the original file and installs the bridge. Skips installation if the bridge is already installed. |
| `python3 manage.py restore --dry-run` | Checks whether the backup matches the current extension without modifying it. |
| `python3 manage.py restore` | Verifies the backup and restores the original launcher. Leaves the file untouched if the original launcher is already in place. |
| `python3 manage.py --help` | Lists the available options. |

The tool searches the extension directories for VS Code, VS Code Server, and their Insiders editions. It also checks `VSCODE_AGENT_FOLDER` if set. When it finds an `extensions.json` file, it uses the versions registered there.

To specify custom paths, set the variables to your actual directories before running these examples.

```sh
python3 manage.py install --extension-dir "$EXTENSION_DIR" --dry-run
python3 manage.py install --extension-dir "$EXTENSION_DIR" --node "$(command -v node)"
python3 manage.py restore --extension-dir "$EXTENSION_DIR" --backup-dir "$BACKUP_DIR"
```

### Command-line options

- `--extension-dir` selects the extension directory (`status`, `install`, `restore`).
  - Choose the directory for a single version. It must contain `package.json` and `out/extension.js`.

- `--node` specifies the Node.js executable (`install`).
  - The installer uses this `node` executable to check the syntax of the modified JavaScript.

- `--data-dir` sets the private directory for the bridge and its backups (`install`).
  - The default is `~/.local/share/vscode-codex-remote-bridge`.
  - If `XDG_DATA_HOME` is set, the default is `$XDG_DATA_HOME/vscode-codex-remote-bridge`.
  - Each installation gets its own subdirectory. Keep these directories and leave backups out of Git.

- `--backup-dir` points to a backup you've moved (`restore`).
  - Choose the private directory for that installation. It must contain `extension.js.original` and `manifest.json`.

- `--codex-home` selects the Codex data directory (`check`, `install`).
  - Choose the directory that contains `app-server-control`.
  - If you pass `--codex-home` or set `CODEX_HOME` during installation, the launcher remembers that path.
  - Otherwise, the launcher uses `CODEX_HOME` from the VS Code environment, which defaults to `~/.codex`.
  - If you use a custom directory, point `check` and `install` to the same location.

- `--non-interactive` skips prompts and confirmations (all commands).
  - The tool automatically uses this mode when standard input isn't a terminal.
  - If you omit the command in this mode, the tool runs `status`.
  - If the tool finds no extension or multiple candidates, use `--extension-dir` to select the target.
  - With the default Codex data directory, you can install the bridge while the service is offline. Start the service before reloading the VS Code window.

### After installation

- By default, the executable and backups live outside the repository, so you can move the repository after installation.
- Each time the bridge starts, it looks up `python3` on the VS Code host's `PATH`. It requires Python 3.11 or later.

## How it works and current limitations

When two Codex services try to write to the same conversation, Codex's [single-writer mechanism](https://github.com/openai/codex/pull/34986) can cause one client to report that the conversation is already in use. The bridge forwards JSONL messages from the sidebar to the existing Codex service over a Unix socket. That service handles writes for both clients.

- The bridge currently supports Linux only. It uses `SO_PEERCRED` to verify that the local service runs under your account. Each message is limited to 32 MiB.
- If the sidebar can't connect after a reboot, run `codex remote-control start`, then `python3 manage.py check`, and reload the window. The bridge never starts a second service on its own.
- If the sidebar still reports that the conversation is in use, check for windows you haven't reloaded and check the `chatgpt.cliExecutable` setting. An explicitly configured executable takes precedence over the bridge.

## Tests

If you're modifying the bridge, run either of the following commands from the repository root.

### Test installation, restoration, and message forwarding

These tests simulate the VS Code extension and the Codex service in temporary directories. They check that the bridge forwards messages in both directions and can restore the original extension file after installation.

```sh
python3 -B -m unittest discover -s tests -v
```

You can run these tests without the Codex CLI. With `CODEX_TEST_BIN` unset, `OK (skipped=1)` means the tests passed and only the integration test below was skipped.

### Also test sharing a conversation across two clients

If you've installed the standalone Codex CLI, this command locates `codex` and runs both the tests above and the integration test.

```sh
CODEX_TEST_BIN="$(command -v codex)" python3 -B -m unittest discover -s tests -v
```

The integration test starts an isolated Codex service in a temporary directory. Two local connections simulate a computer and a phone sharing a conversation.

1. The phone opens the same conversation while the computer keeps it open.
2. The phone renames the conversation, and the computer reads the new name.
3. The phone disconnects. The computer renames the conversation again. When the phone reconnects, it resumes the same conversation and reads the latest name.

The test requires no physical phone. It runs without using your account, changing your existing conversations, or calling an AI model. If you see `OK` with no `skipped` count, the integration test passed too. If you still see `skipped=1`, run `command -v codex` and check that it prints the absolute path to the Codex executable.

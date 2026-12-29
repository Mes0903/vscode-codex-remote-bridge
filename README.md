# VS Code Codex Remote Bridge

> This is an unofficial tool. Consider the risks before installing it. The codebase is small, so you can review it yourself or ask your coding agent to check it.

This bridge lets the VS Code sidebar on Linux and the ChatGPT app on your phone share one Codex background service. You can leave VS Code open and continue the same conversation on your phone when you step away.

![VS Code Server and VS Code desktop each use a bridge on the Linux host. The phone connects to the same Codex service through remote control.](assets/architecture-en.svg)

Install the bridge only on the Linux **host** that runs the Codex extension. If you connect from another computer (the **client**) over Remote - SSH, you don't need to install the bridge on the client. For each selected copy of the Codex extension (`openai.chatgpt`), the installer backs up and patches `out/extension.js` to change the default launch path. This affects every VS Code window that uses that copy.

Run `status`, `install`, `enable`, and `restore` on the host. If the tool finds only one copy of the Codex extension, it uses that copy automatically. If it finds several, the interactive menu lists each copy's type, version, and path. You can select one, several, or all of them.

VS Code usually installs each extension version in a separate directory. After an update, the new version may start Codex without the bridge.

```
openai.chatgpt-26.1215.61830/  ← Bridge installed
openai.chatgpt-26.1220.12345/  ← New version after an update (example)
```

The new version uses the original launcher, so the session may appear to be in use again. You can [reapply the patch automatically](#automatically-reapply-the-patch-after-extension-updates) or do it manually after each update. To patch manually, run the first command below from the repository root on the host. The installer verifies and skips copies that already have the bridge patch. It patches only the remaining copies you select.

```sh
python3 manage.py install --dry-run
python3 manage.py install
```

The first command checks compatibility without changing the extension. The installer uses regular expressions to find where the extension selects the Codex executable. It checks the launch arguments and uses Node.js to validate the syntax of the proposed JavaScript changes. It stops if it finds zero or multiple matches, the arguments differ, or the syntax check fails.

Once you see `Dry run passed. No files were written.`, run the second command. Wait for active tasks to finish, then restart VS Code or run `Developer: Reload Window` in each affected window. Check that you can open the same conversation on your phone while it's still open in both the desktop and Remote - SSH windows.

## Automatically reapply the patch after extension updates

Automatic patching is off by default and requires `systemctl --user` on the host. If the bridge is already installed, run these commands on the host and select the copies to monitor:

```sh
python3 manage.py enable
python3 manage.py status
```

Look for `Auto-patch watcher: active` and check the listed paths. For example, selecting only VS Code Server leaves the desktop extension alone. The tool uses [systemd.path](https://www.freedesktop.org/software/systemd/man/latest/systemd.path.html) to watch each selected directory's `extensions.json`. It also checks for missed updates when your systemd user manager starts.

By default, the watcher waits 2 seconds before checking for updates so it can process several changes together. To set a different delay, such as 5 seconds, run `python3 manage.py enable --delay 5` on the host. Run `python3 manage.py status` to verify the setting. The `--delay` option applies only to automatic checks. When you run `sync` manually, it skips this delay.

When VS Code registers a new version of the Codex extension, the tool checks compatibility and backs up the original `out/extension.js`. It then patches the new version to use the existing bridge and launcher. Keep the original installation directory and the Node.js executable in place. The tool doesn't download updates or restart VS Code. If a window has already loaded the new version, wait for active tasks to finish, then run `Developer: Reload Window`.

If the tool can't identify a single Codex extension version in `extensions.json` or the new version fails a check, it leaves that copy untouched. On the host, run `python3 manage.py sync --dry-run` to see why, or run `journalctl --user -u vscode-codex-remote-bridge-sync.service` to view the logs.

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
     - If the extension list appears, choose which copies to patch:
       - `1`: Select all copies (recommended).
       - `2`: Enter a different extension directory.
       - `3`: Select the first copy.
       - `3,4` or `3 4`: Select the first two copies.
       - Press Enter without a selection to cancel.
     - Review the extension version, target directory, and backup location. Enter `y` at the `Continue? [y/N]` prompt to install.
     - If prompted about automatic patching, enter `y` to enable it for the selected copies or press Enter to skip it. Non-interactive installation skips this step.
   - Run `python3 manage.py` again and select **1. Show installation status**. The message `Bridge installed. Original backup verified.` confirms that the installed files and backup passed verification.

3. Wait for active tasks to finish, then run `Developer: Reload Window` from the VS Code Command Palette. Reload any other windows still using the old service once their tasks finish.

4. Open a saved conversation in the VS Code sidebar and leave the window open. If you use both the host desktop and Remote - SSH, open the same conversation in both windows. On your phone, select the same host and conversation, then send a test message. Check that the message appears on your phone and in each open window.

## If a conversation is still in use after installation

A standalone Codex process that started before you installed the bridge may still hold a conversation's write lock, even after you disconnect from Remote - SSH. For each process they detect, `install` and `status` list the process ID (PID), start time, and number of locked conversations. Neither command stops any processes.

Open a separate terminal on the host. Run the first command to review the affected conversations. Run the second command when you know which process to stop:

```sh
python3 manage.py cleanup --dry-run
python3 manage.py cleanup
```

Select one process and check the executable path, conversation IDs, and any available titles. **Stopping the process disconnects all conversations it handles and interrupts any tasks still running.** Once all your tasks have finished, enter `y` at the `Continue? [y/N]` prompt to stop the selected process and release its locks.

The tool excludes the shared Codex service and the Codex process that launched `cleanup`. If the process identity or list of locks has changed, the tool cancels the operation. Otherwise, it sends `SIGTERM` once and checks whether the process exited and released its write locks.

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
| `python3 manage.py status` | Shows watcher status and monitored paths. Identifies the extension and verifies the installed bridge and backup. |
| `python3 manage.py check` | Checks remote control status over a local socket without opening a conversation. |
| `python3 manage.py install --dry-run` | Checks the launch code, directory permissions, and JavaScript syntax without modifying the extension. |
| `python3 manage.py install` | Backs up the original file and installs the bridge. Skips installation if the bridge is already installed. |
| `python3 manage.py enable` | Adds the selected, already patched extensions to automatic monitoring. |
| `python3 manage.py sync --dry-run` | Checks the registered versions in monitored directories without writing files. |
| `python3 manage.py sync` | Checks monitored directories immediately and reapplies the patch if needed. |
| `python3 manage.py cleanup --dry-run` | Lists standalone Codex processes that hold write locks and the affected conversations. |
| `python3 manage.py cleanup` | Stops one selected process after confirmation and checks that it released its write locks. |
| `python3 manage.py disable` | Stops all monitoring without removing existing patches. |
| `python3 manage.py restore --dry-run` | Checks whether the backup matches the current extension without modifying it. |
| `python3 manage.py restore` | Stops monitoring the selected directories and restores the original launchers from verified backups. |
| `python3 manage.py --help` | Lists the available options. |

The tool searches the extension directories for VS Code, VS Code Server, and their Insiders editions. It also checks `VSCODE_AGENT_FOLDER` if set. When it finds an `extensions.json` file, it uses the versions registered there.

To specify custom paths, set the variables to your actual directories before running these examples.

```sh
python3 manage.py install --extension-dir "$EXTENSION_DIR" --dry-run
python3 manage.py install --extension-dir "$EXTENSION_DIR" --node "$(command -v node)"
python3 manage.py restore --extension-dir "$EXTENSION_DIR" --backup-dir "$BACKUP_DIR"
```

### Command-line options

- `--extension-dir` selects the extension directory (`status`, `install`, `enable`, `restore`, `cleanup`).
  - Choose the directory for a single version. It must contain `package.json` and `out/extension.js`.

- `--node` specifies the Node.js executable (`install`, `enable`).
  - The installer uses this `node` executable to check the syntax of the modified JavaScript.
  - Automatic patching saves the absolute path. If it changes, run `enable --node /path/to/node` again for the patched copies.
- `--delay SECONDS` sets how many seconds the watcher waits before checking for updates (`enable`, interactive `install`).
  - Enter a whole number from 1 to 60. All directories monitored by the same user on the host share this setting.
  - If you omit `--delay`, the watcher keeps the current setting. The first time you enable the watcher, the default is 2 seconds.

- `--data-dir` sets the private directory for the bridge and its backups (`install`).
  - The default is `~/.local/share/vscode-codex-remote-bridge`.
  - If `XDG_DATA_HOME` is set, the default is `$XDG_DATA_HOME/vscode-codex-remote-bridge`.
  - Each installation gets its own subdirectory. Keep these directories and leave backups out of Git.

- `--backup-dir` points to a backup you've moved (`restore`).
  - Each backup applies to one extension, so this option disables multiple selection.
  - Choose the private directory for that installation. It must contain `extension.js.original` and `manifest.json`.

- `--codex-home` selects the Codex data directory (`check`, `install`).
  - Choose the directory that contains `app-server-control`.
  - If you pass `--codex-home` or set `CODEX_HOME` during installation, the launcher remembers that path.
  - Otherwise, the launcher uses `CODEX_HOME` from the VS Code environment, which defaults to `~/.codex`.
  - If you use a custom directory, point `check` and `install` to the same location.

- `--non-interactive` skips prompts and confirmations (all commands).
  - The tool automatically uses this mode when standard input isn't a terminal.
  - In this mode, `cleanup` lists processes and conversations without stopping any processes.
  - If you omit the command in this mode, the tool runs `status`.
  - For `status`, `install`, `enable`, and `restore`, the tool searches for Codex extensions on the host unless you specify `--extension-dir`:
    - If it finds only one copy, it uses that copy.
    - If it finds exactly one desktop copy and one VS Code Server copy, and you haven't specified `--backup-dir`, it handles both automatically. In interactive mode, you choose from a menu instead.
    - In all other cases, use `--extension-dir` to specify the extension directory.
  - With the default Codex data directory, you can install the bridge while the service is offline. Start the service before reloading the VS Code window.

### After installation

- By default, the executable and backups live outside the repository, so you can move the repository after installation.
- Automatic patching stores its scripts and configuration in `~/.config/vscode-codex-remote-bridge` and its user units in `~/.config/systemd/user`. If set, `XDG_CONFIG_HOME` replaces `~/.config`.
- Each time the bridge starts, it looks up `python3` on the VS Code host's `PATH`. It requires Python 3.11 or later.

## How it works and current limitations

When two Codex services try to write to the same conversation, Codex's [single-writer mechanism](https://github.com/openai/codex/pull/34986) can cause one client to report that the conversation is already in use. The bridge forwards JSONL messages from the sidebar to the existing Codex service over a Unix socket. That service handles writes for all connected clients.

- The bridge currently supports Linux only. It uses `SO_PEERCRED` to verify that the local service runs under your account. Each message is limited to 32 MiB.
- If the sidebar can't connect after a reboot, run `codex remote-control start`, then `python3 manage.py check`, and reload the window. The bridge never starts a second service on its own.
- If the sidebar still reports that the conversation is in use, check for windows you haven't reloaded, [identify processes that hold write locks](#if-a-conversation-is-still-in-use-after-installation), and review the [host and client executable settings](#host-and-client-executable-settings).

> **Note:** The single-writer rule limits which background service can write to a conversation. It doesn't prevent multiple clients from sending messages at the same time. The bridge can't guarantee that messages from different clients will reach Codex in the order you sent them.
>
> For example, if you send “Change the code” from VS Code and immediately send “Test the changes” from your phone, Codex might receive the test request first. The bridge is designed for switching between devices. We recommend sending messages from one device at a time.

## Tests

If you're modifying the bridge, run either of the following commands from the repository root.

### Test installation, restoration, and message forwarding

These tests simulate the VS Code extension and the Codex service in temporary directories. They check message forwarding and verify that the tool automatically reapplies the patch after an extension update and can restore the original file.

```sh
python3 -B -m unittest discover -s tests -v
```

You can run these tests without the Codex CLI. With `CODEX_TEST_BIN` unset, `OK (skipped=1)` means the tests passed and only the integration test below was skipped.

### Test sharing a conversation across three clients

If you've installed the standalone Codex CLI, this command locates `codex` and runs both the tests above and the integration test.

```sh
CODEX_TEST_BIN="$(command -v codex)" python3 -B -m unittest discover -s tests -v
```

The integration test starts an isolated Codex service in a temporary directory. Two bridge processes simulate desktop and Remote - SSH windows. A third connection goes directly to the service to simulate the phone. This does not exercise SSH or the mobile remote control network.

1. The phone opens the same conversation while both windows keep it open.
2. The phone renames the conversation, and both windows read the new name.
3. The phone disconnects. The computer renames the conversation again. When the phone reconnects, it resumes the same conversation and reads the latest name.

The test requires no physical phone. It runs without using your account, changing your existing conversations, or calling an AI model. If you see `OK` with no `skipped` count, the integration test passed too. If you still see `skipped=1`, run `command -v codex` and check that it prints the absolute path to the Codex executable.

## Host and client executable settings

The Codex extension gives `chatgpt.cliExecutable` precedence over the bridge. Even if `python3 manage.py status` confirms that the bridge is installed, the sidebar may still be using a different executable.

Check that `chatgpt.cliExecutable` is unset in the VS Code user settings file (`settings.json`) on the appropriate computer:

- **VS Code on the host:** Check the host's user settings.
- **Remote - SSH:** Check the client's user settings.
- **Both:** Check the user settings on both computers.

If you've set `chatgpt.cliExecutable`, remove or comment out that entry, then reload the affected VS Code windows.

The client applies this setting to other hosts too. For example, if you set it to `"codex"`, the extension may find a different Codex CLI on a host's `PATH` instead of using its bundled version, even if that host has no bridge. An incompatible CLI can prevent the sidebar from starting.

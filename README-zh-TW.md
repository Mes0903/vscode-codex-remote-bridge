# VS Code Codex Remote Bridge

> 這是非官方工具，請自行判斷風險，內容不多，你可以請你的 agent 自行檢查

讓 Linux 上的 VS Code 側欄和手機共用同一個 Codex 背景服務。 你可以讓 VS Code 保持開啟，出門後直接用手機繼續同一段對話

![](assets/architecture.svg)

此工具只需要在 Bridge 的 Linux 主機（host）上安裝，工具會分別備份並修改 Codex 擴充套件（`openai.chatgpt`）的 `out/extension.js`，變更預設啟動路徑。 注意，使用該版擴充套件的所有視窗都會受到影響

在 host 上執行 `status`、`install`、`enable` 或 `restore` 時，若只找到一份 Codex 擴充套件，工具會直接使用該份。 若找到多份，互動選單會列出每份的類型、版本和路徑，讓你單選、複選或全選

因為不同版本通常會安裝在不同的目錄內，所以當 VS Code 的 Codex 擴充套件更新後，轉接功能可能會失效：

```
openai.chatgpt-26.1215.61830/  ← 已套用轉接
openai.chatgpt-26.1220.12345/  ← 更新後的新版本（舉例）
```

新版本會使用原本的啟動方式，所以可能再次出現 session 被占用的問題。 你可以[在擴充套件更新後自動套用轉接程式](#在擴充套件更新後自動套用轉接程式)，也可以每次更新後手動安裝。 若要手動安裝，請在 host 的 repo 根目錄先執行第一行。 工具會驗證並略過已套用 Bridge 的擴充套件，並修改尚未套用 Bridge 的擴充套件：

```sh
python3 manage.py install --dry-run
python3 manage.py install
```

第一行只會做檢查，工具會用正規表示式找出擴充套件選擇 Codex 執行檔的位置，核對啟動參數，再用 Node.js 檢查修改後的 JavaScript 語法。 如果找不到唯一符合的程式片段、啟動參數不符或語法檢查失敗，工具就會停止

看到 `Dry run passed. No files were written.` 後，再執行第二行來安裝。 等目前的工作完成後，再重啟 VS Code，或藉由 `Developer: Reload Window` 來套用設定，並用手機確認一下是否可以同時三方開啟同一段對話

## 在擴充套件更新後自動套用轉接程式

這項功能預設關閉，主機須支援 `systemctl --user`。 如果你已經安裝了轉接程式，請在主機上執行以下指令，選擇要監控的擴充套件：

```sh
python3 manage.py enable
python3 manage.py status
```

看到 `Auto-patch watcher: active` 後，請核對下方列出的路徑。 例如，只選 VS Code Server 時，工具就不會修改桌面版的擴充套件。 工具會透過 [systemd.path](https://www.freedesktop.org/software/systemd/man/latest/systemd.path.html) 監控所選目錄裡的 `extensions.json`，並在使用者的 systemd 服務管理程式啟動時，檢查有沒有漏掉的更新

為了一次處理多筆變更，監控程式預設會先等 2 秒再檢查更新。 若要改成 5 秒之類的自訂秒數，請在主機上執行 `python3 manage.py enable --delay 5`，再用 `python3 manage.py status` 確認設定。 `--delay` 僅適用於自動更新，手動執行 `sync` 時不會套用此延遲

每當 VS Code 登記新版 Codex 擴充套件時，工具就會檢查相容性、備份新版的原始檔案，並套用原本的轉接程式和啟動器。 請保留原安裝目錄和 Node.js 執行檔。 工具不會自行下載更新或重啟 VS Code。 若視窗已經載入新版擴充套件，請等工作完成後再執行 `Developer: Reload Window`

若無法從 `extensions.json` 確認唯一的版本，或新版未通過檢查，工具就不會修改該份擴充套件。 你可以在主機上執行 `python3 manage.py sync --dry-run` 查看原因，或用 `journalctl --user -u vscode-codex-remote-bridge-sync.service` 查看執行紀錄

## 在另一台主機上使用

請在**執行 Codex 擴充套件的 Linux 主機**上操作。 使用 Remote SSH 時，在連線後的遠端終端機執行以下指令。 請使用平常開發的帳號，不需要 sudo

準備 Python 3.11 以上、Node.js、VS Code 的 `openai.chatgpt` 擴充套件，以及支援遠端控制的[獨立 Codex CLI](https://developers.openai.com/codex/cli/)

1. 確認這台主機已登入 ChatGPT，並啟動[遠端控制](https://learn.chatgpt.com/docs/developer-commands?surface=cli#codex-remote-control)

   ```sh
   codex login status
   codex remote-control start
   ```

   尚未登入時請先執行 `codex login`，再執行 `codex remote-control start`。 新主機需要配對時，執行 `codex remote-control pair`，用手機的 ChatGPT 登入相同帳號與工作區，依畫面提示配對

2. 進入 [vscode-codex-remote-bridge](https://github.com/Mes0903/vscode-codex-remote-bridge) 的根目錄，執行互動選單

   ```sh
   python3 manage.py
   ```

   - 選擇 **2. Check the Codex connection**。 看到 `Local Codex service reached. Remote control is connected.` 表示主機已連上遠端控制服務，手機能否接手要在步驟 4 確認
   - 再次執行 `python3 manage.py`，選擇 **3. Install the bridge**
     - 如果找不到擴充套件、Node.js 或 Codex 資料目錄，請依提示輸入對應的路徑
     - 若出現擴充套件清單，請依需求選擇：
       - `1`：全選（建議）
       - `2`：自行指定擴充套件目錄
       - `3`：選第一份擴充套件
       - `3,4` 或 `3 4`：選前兩份擴充套件
       - 直接按 Enter：取消
     - 確認擴充套件版本、目標目錄與備份位置後，在 `Continue? [y/N]` 輸入 `y` 開始安裝
     - 若工具詢問是否要在擴充套件更新後自動套用轉接程式，輸入 `y` 即可監控所選目錄，直接按 Enter 則略過。 非互動安裝會略過這一步
   - 再次執行 `python3 manage.py`，選擇 **1. Show installation status**。 看到 `Bridge installed. Original backup verified.` 表示安裝檔和備份已通過檢查

3. 等正在執行的工作完成，在 VS Code 命令選擇區執行 `Developer: Reload Window`。 其他仍使用舊服務的視窗也要等工作完成後重載

4. 在側欄開啟一段已儲存的對話，保持視窗開啟。 在手機上選擇同一台 host 和同一段對話，傳送一則測試訊息，確認各端的 session 上能同時看到對話（client 同理，三方應該要能同時顯示）

## 安裝後對話仍被占用

完成安裝後，即使 Remote SSH 已斷線，安裝前啟動的獨立 Codex 行程可能仍持有這段對話的寫入鎖。 `install` 和 `status` 會列出偵測到的行程編號（PID）、啟動時間和持有寫入鎖的對話數量，不會停止任何行程

在主機上另開終端機，先執行第一行查看受影響的對話。 確認要停止哪個行程後，再執行第二行：

```sh
python3 manage.py cleanup --dry-run
python3 manage.py cleanup
```

選擇一個行程，核對執行檔路徑、對話 ID 和可取得的對話名稱。 **停止行程會中斷該行程的所有對話，包含仍在執行的工作**。 確認你的工作都執行完成後，你可以在 `Continue? [y/N]` 輸入 `y` 來清除這些舊的行程以將鎖釋放出來

工具會排除共用的 Codex 背景服務和啟動 `cleanup` 的 Codex 行程。 若行程身分或鎖清單已變更，工具會取消操作。 否則工具只會送出一次 `SIGTERM`，再檢查行程是否結束、寫入鎖是否釋放

## 還原

在安裝時使用的主機上執行 `python3 manage.py`，選擇 **4. Restore the original launcher**。 確認擴充套件版本與備份位置後，在 `Continue? [y/N]` 輸入 `y`。 還原不需要背景服務上線

也可以用以下指令先檢查備份，確認通過後再執行第二行還原

```sh
python3 manage.py restore --dry-run
python3 manage.py restore
```

還原完成後，等目前的工作結束再執行 `Developer: Reload Window`。 還原會保留備份，不會停止背景服務、取消手機配對或刪除對話。 若已移動備份，請依提示指定備份目前所在的目錄，或使用 `--backup-dir`

工具會核對擴充套件的路徑、版本、目前的 `out/extension.js` 和原始備份。 若檔案又被編輯或備份不符，工具會拒絕覆寫。 若擴充套件更新到新目錄，且舊目錄仍在，可用 `--extension-dir` 選回舊目錄還原

如果要更新轉接程式本身，請先用當初安裝的版本執行 `restore`，再用新版執行 `install`

## 指令與路徑

| 指令 | 用途 |
| --- | --- |
| `python3 manage.py status` | 列出監控狀態和路徑，辨識擴充套件並核對安裝檔和備份 |
| `python3 manage.py check` | 透過本機通訊端查詢遠端控制狀態，不開啟對話 |
| `python3 manage.py install --dry-run` | 不寫入擴充套件，先檢查啟動格式、目錄權限和 JavaScript 語法 |
| `python3 manage.py install` | 備份並安裝，已安裝時不疊加修改 |
| `python3 manage.py enable` | 開始監控所選目錄，須先安裝轉接程式 |
| `python3 manage.py sync --dry-run` | 檢查監控目錄裡登記的版本，不寫入檔案 |
| `python3 manage.py sync` | 立即檢查監控目錄，若有需要就重新套用轉接程式 |
| `python3 manage.py cleanup --dry-run` | 列出持有寫入鎖的獨立 Codex 行程及受影響的對話 |
| `python3 manage.py cleanup` | 選擇一個行程，確認後停止該行程並檢查寫入鎖是否釋放 |
| `python3 manage.py disable` | 停止所有監控，保留已安裝的轉接程式 |
| `python3 manage.py restore --dry-run` | 檢查備份能否還原目前的擴充套件，不寫入檔案 |
| `python3 manage.py restore` | 停止監控所選目錄，並用通過驗證的備份還原啟動器 |
| `python3 manage.py --help` | 查看選項 |

自動搜尋範圍包括 VS Code、VS Code Server、兩者的 Insiders 版本和 `VSCODE_AGENT_FOLDER`。 若有 `extensions.json`，會優先使用登記的版本。 指定自訂路徑時，可參考下列指令。 請先將變數設為實際目錄

```sh
python3 manage.py install --extension-dir "$EXTENSION_DIR" --dry-run
python3 manage.py install --extension-dir "$EXTENSION_DIR" --node "$(command -v node)"
python3 manage.py restore --extension-dir "$EXTENSION_DIR" --backup-dir "$BACKUP_DIR"
```

### 指令選項

- `--extension-dir` 指定擴充套件目錄（`status`、`install`、`enable`、`restore`、`cleanup`）
  - 請選擇單一版本的目錄，裡面須有 `package.json` 和 `out/extension.js`

- `--node` 指定 Node.js 執行檔（`install`、`enable`）
  - 安裝時會用這個 `node` 執行檔檢查修改後的 JavaScript 語法
  - 啟用監控時，工具會記住絕對路徑。 路徑變更後，請對已安裝轉接程式的擴充套件重新執行 `enable --node /path/to/node`
- `--delay SECONDS` 指定自動檢查前的等待秒數（`enable`、互動式 `install`）
  - 請輸入 1 到 60 之間的整數。 同一台主機上，同一位使用者監控的所有目錄共用這項設定
  - 省略 `--delay` 時，工具會保留目前的設定。 首次啟用時預設為 2 秒

- `--data-dir` 指定安裝和備份用的私人目錄（`install`）
  - 預設使用 `~/.local/share/vscode-codex-remote-bridge`
  - 若已設定 `XDG_DATA_HOME`，則使用 `$XDG_DATA_HOME/vscode-codex-remote-bridge`
  - 每次安裝都會建立獨立的子目錄。 請保留這些目錄，勿將備份加入 Git

- `--backup-dir` 指定移動後的備份目錄（`restore`）
  - 一份備份只能還原一份擴充套件，指定此選項時不能複選
  - 目錄裡須有 `extension.js.original` 和 `manifest.json`

- `--codex-home` 指定 Codex 資料目錄（`check`、`install`）
  - 請選擇含有 `app-server-control` 的目錄
  - 安裝時若指定了 `--codex-home` 或設定了 `CODEX_HOME`，啟動器會記住該路徑
  - 若兩者都沒設定，啟動器會沿用 VS Code 環境中的 `CODEX_HOME`，預設為 `~/.codex`
  - 使用自訂目錄時，請讓 `check` 和 `install` 指向同一個目錄

- `--non-interactive` 跳過提問和確認（所有指令）
  - 標準輸入不是終端機時，工具會自動採用此模式
  - 在此模式下，`cleanup` 只會列出行程和對話，不會停止行程
  - 在此模式下，省略指令時預設執行 `status`
  - 執行 `status`、`install`、`enable` 或 `restore` 時，若未指定 `--extension-dir`，工具會自動搜尋 Codex 擴充套件：
    - 只找到一份：直接處理該份
    - 恰好找到桌面版和 VS Code Server 各一份，且未指定 `--backup-dir`：非互動模式會自動處理兩份，互動模式則會顯示選單讓你選擇
    - 其他情況：請用 `--extension-dir` 指定要處理的擴充套件目錄
  - 使用預設 Codex 資料目錄時，可以先安裝，等到重載 VS Code 視窗前再啟動背景服務

### 安裝後的注意事項

- 預設會把執行檔和備份放在 repo 外，安裝後可以移動 repo
- 啟用監控後，工具會把監控程式和設定存放在 `~/.config/vscode-codex-remote-bridge`，把 systemd 使用者單元存放在 `~/.config/systemd/user`。 若已設定 `XDG_CONFIG_HOME`，則以該路徑取代 `~/.config`
- 轉接程式每次啟動時都會從 VS Code 的 `PATH` 尋找 `python3`，版本須為 Python 3.11 以上

## 運作方式與限制

當兩個 Codex 服務嘗試寫入同一段對話時，[單一寫入者機制](https://github.com/openai/codex/pull/34986)可能讓其中一端顯示對話已被占用。 這個工具會把側欄的 JSONL 訊息轉送至既有 Codex 服務的 Unix 通訊端，讓兩端共用同一個寫入者

- 目前僅支援 Linux，使用 `SO_PEERCRED` 核對本機服務所屬帳號。 單一訊息上限為 32 MiB
- 若重開機後側欄連不上，先執行 `codex remote-control start`，再執行 `python3 manage.py check` 並重載視窗。 轉接程式不會自行啟動第二個服務
- 若側欄仍顯示占用，請檢查其他未重載的視窗、[仍持有寫入鎖的行程](#安裝後對話仍被占用)，以及 [host 和 client 的執行檔設定](#host-和-client-的執行檔設定)

> **注意：** 單一寫入者機制只限制哪個背景服務能寫入對話，不會阻止多個用戶端同時送出訊息。 因此我們的 Bridge 自然也不保證不同用戶端的訊息會依送出順序抵達
>
> 例如，你先在 VS Code 送出「修改程式」，隨即在手機送出「測試剛才的修改」，Codex 可能先收到測試要求。 所以建議是一次只在一端送訊息，而這也是我們的初衷

## 測試

如果你想自行修改程式，可以在 repo 根目錄選擇以下一種方式來執行測試

### 檢查安裝、還原和訊息轉送

這組測試會在暫存目錄裡模擬 VS Code 擴充套件和 Codex 服務，檢查訊息轉送、擴充套件更新後的自動安裝和確認能否還原原始檔案

```sh
python3 -B -m unittest discover -s tests -v
```

這組測試不需要安裝 Codex CLI。 未設定 `CODEX_TEST_BIN` 時，看到 `OK (skipped=1)` 表示這組測試通過，只有下方的整合測試被略過

### 三端能否共用同一段對話

如果已經安裝了獨立版的 Codex CLI，直接執行下方指令即可。 它會自動尋找 `codex` 的路徑，並一次執行上面的測試和共用對話的整合測試

```sh
CODEX_TEST_BIN="$(command -v codex)" python3 -B -m unittest discover -s tests -v
```

整合測試會在暫存目錄裡啟動一個獨立的 Codex 服務，讓兩個 Bridge 分別模擬桌面版和 Remote SSH，第三個連線會直接連到服務，模擬手機

1. 兩個視窗開著對話時，手機端也能開啟同一段對話
2. 手機端修改對話名稱後，兩個視窗都能讀到新名稱
3. 手機端斷線期間，電腦端再次修改名稱。 手機端重新連線後，能繼續原本的對話並讀到最新名稱

整個過程不需要實際操作手機，也不會使用你的帳號、修改現有對話或呼叫 AI 模型。 看到 `OK` 且沒有 `skipped` 表示整合測試也通過了。 如果結果仍顯示 `skipped=1`，請執行 `command -v codex`，確認它有印出 Codex 執行檔的絕對路徑

## host 和 client 的執行檔設定

Codex 擴充套件會優先使用 `chatgpt.cliExecutable` 指定的執行檔。 因此，即使 `python3 manage.py status` 顯示安裝成功，側欄也可能沒有使用 Bridge

請依照使用情境，確認以下電腦的 VS Code 使用者設定檔 `settings.json` 中沒有設定 `chatgpt.cliExecutable`：

- **使用 host 本機的 VS Code**：檢查 host 的使用者設定
- **使用 Remote SSH**：檢查 client 的使用者設定
- **兩者都使用**：檢查 host 和 client 兩邊的使用者設定

若已設定 `chatgpt.cliExecutable`，請移除（或註解掉）這一項，再重新載入對應的 VS Code 視窗

同一個 client 連到其他 host 時也會沿用這項設定。 例如，若設為 `"codex"`，即使某台 host 沒有安裝 Bridge，擴充套件也可能從該台 host 的 `PATH` 找到其他版本的 Codex CLI，而不是使用內附版本。 若該版本不相容，側欄可能會無法啟動

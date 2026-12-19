# Pipeline 各階段模型設定畫面：設計

日期：2026-12-19　狀態：等 owner 核准

## 為什麼要做

`auto-improve/improve.sh` 每個階段用的模型都寫死在腳本裡（`PLAN_MODEL`、`REVIEW_MODEL`、`pick_roles()` 等）。owner 每次想換模型都得請 Claude 改腳本。目標是 owner 在一個畫面上自己決定每個階段用哪個模型、思考程度多少，不必再改腳本。

長期目標：簡單的工作派給本機 Ollama（交給 multi-agents-orch），把 Claude 額度留給需要的地方。

## 目標

1. n8n 上一個設定網頁，一頁列出 pipeline 所有會呼叫模型的階段，顯示目前設定，可以修改、儲存。
2. 每個階段可選：
   - **預設**：沿用 `improve.sh` 現在的規則（下面「預設規則」）。
   - **指定模型**：三家任選一個模型加思考程度。
     - Claude：`claude-haiku-5-5`、`claude-sonnet-5-5`、`claude-opus-5-5`，搭配 low／medium／high。
     - Gemini（經 agy）：`gemini-4-hydrogen-*`、`gemini-4-neon-*`，思考程度寫在 agy 的型號名稱裡（low／medium／high）。
     - GPT（經 Codex CLI）：**這一版不做**（owner，2026-12-19：「codex可以先不用加」），畫面上先顯示成「尚未啟用」。
   - **ollama**：把這個階段交給 multi-agents-orch，它內部用自己的 Decision 挑本機模型。**這一版先顯示成「尚未啟用」**，見「第二階段」。
3. 思考程度可設為 **auto**，並選 Decision 1 或 Decision 2：模型照上面的選擇，由 Decision 依任務內容決定 medium 或 high。
4. 改了從下一輪開始生效，正在跑的那一輪不受影響。
5. PR 頁尾照常寫出實際用的模型（現在的 `MODELS` 那一行）。owner 沒改任何設定時，頁尾和現在一字不差；有改的階段或退回預設時才多寫一行。AI 審查和協調者在 PR 開出後才跑，它們實際用的模型寫在各自的留言裡（審查留言現在已有模型），不改 PR 內文。（我的決定）

## 非目標

- 不讓 Decision 挑模型或判定難度。owner 選了「auto 只決定思考程度」，模型選擇由 owner 或預設規則決定。
- 不改 multi-agents 本身的路由設定（那是另一套系統）。
- 不做多人帳號、權限分級；畫面只給 owner 在本機用。
- 不改 `redesign.sh`（UI 改版工作），它的引擎選擇維持在 `uiRedesign` workflow。
- 不改隱私檢查用的模型（`decision.py privacy` 固定用 Decision，不在畫面上）。

## 反目標（做了也算失敗）

- 設定網頁可以讓任何人改 pipeline 設定，或能把任意字串送進 shell。
- 設定壞掉（格式錯、模型下架、額度用完）讓 pipeline 整輪失敗或卡住，而不是退回預設。
- 繞過 owner 既有的規則：不能選 `claude-fable-*`、任何 `xhigh`、`gemini-4-carbon-*`、agy 的 `claude-*`／`gpt-*`（owner 留給自己手動用）。
- 沒有標示就讓 Claude 額度被大量消耗，例如所有階段都選 Opus high 卻沒人發現。
- 弱模型當 AI 審查、放行自動 merge。

## 階段清單（畫面上的列）

依實際執行順序。「PR」這一步只是 `gh pr create`，不呼叫模型，所以不在畫面上；PR 標題和內文由「實作」階段產生。

| 畫面名稱 | `improve.sh` 呼叫點 | 能改檔 | 現在的預設 |
|---|---|---|---|
| 規劃 | `run_claude plan`（約 324 行） | 否 | Opus 5.5，思考程度由 Decision 1 決定（`decision.py plan-effort`） |
| 實作（含修正 fix） | `run_agent CODER exec`／`fix` | 是 | 規劃者選 claude 或 agy；依難度：easy Sonnet medium／neon-medium，medium Sonnet high／neon-high，hard Opus high／neon-high |
| 獨立測試 | `run_agent TESTER tester` | 是（只留測試檔） | 與實作不同家族；依難度 |
| 文件 | `run_claude docs` | 是 | 與實作的 Claude 模型相同（`EXEC_MODEL`） |
| 翻譯 | `run_claude translate` | 是 | Haiku 5.5 medium |
| AI 審查 | `run_claude review` | 否 | Opus 5.5，思考程度由 Decision 1 決定（`decision.py review-effort`） |
| 協調者 | `run_claude coord` | 否（只經 `gh-post` 寫 issue） | Opus 5.5 high |

「實作」和「修正」用同一個設定（`fix` 是實作者第二輪補修，`CODER` 同一組）。

## 預設規則（每階段的「預設」= 現在的行為，不得改變）

- 規劃者在 `CODER: claude|agy` 選實作家族；測試永遠用另一家族（owner，2026-12-05）。
- agy Gemini 週額度低於 `AGY_MIN_WEEKLY`（10%）時，Gemini 階段改用 Claude。
- 規劃：全部 open issue 都是 `[審查]` 時用 medium，否則依 Decision 1。
- 只有在 owner 沒動過任何設定時，行為要和現在逐字相同（以 `smoke-test.sh` 驗證）。

## 設定的規則與檢查

- **同家族警告**：owner 把「實作」和「獨立測試」選成同一家族時，畫面顯示警告但允許儲存。（我的決定，可改成硬擋）
- **AI 審查有下限**（owner，2026-12-19）：審查只能選 Opus 或 Neon（owner：「只有opus/neon」）：`claude-opus-5-5`（medium／high／auto）或 `gemini-4-neon-high`，其他選項不出現在畫面上，驗證腳本也拒絕。自動 merge 照常。Opus medium 列入是因為現在的預設就會讓 Decision 1 把審查降到 medium（我的判斷）。
- **規劃者選家族**：「實作」設成指定模型時，規劃者的 `CODER:` 選擇被忽略，log 寫一行說明。「獨立測試」若是「預設」，仍取與實作不同的家族。
- **agy 額度保護**照舊：選了 Gemini 但週額度 < 10% 時改用預設的 Claude 模型，PR 頁尾註明。
- **失敗退回**（我的決定）：只有「模型根本沒跑起來」才退回，也就是 CLI 啟動錯誤、型號不存在、額度用完，而且這一階段還沒留下任何 commit 或檔案變更。這時用預設規則重跑一次，PR 頁尾寫「實作 gemini-4-neon-high → 沒跑起來，改用預設 Sonnet/high」。逾時（rc 124）和做到一半才失敗都不重跑，照現在的流程往下走，避免一輪拖到 4 小時、額度加倍。文件、翻譯、協調者照現在的方式，失敗就略過。
- **成本提示**：畫面顯示每個階段選的是哪一家的額度（Claude Max 或 agy Gemini），Opus high 的階段數量一目了然。

## auto 思考程度（Decision 1 或 2）

- 規劃、AI 審查沿用現有問題（`SPECIFIED`、`LOW_RISK`）與門檻。
- 實作、測試、文件、翻譯、協調者目前沒有對應問題，需要新增，例如對規劃內容問「這是小而明確、範圍單一的改動嗎？」。題目文字與門檻留給實作者，但要用過去的 run（`logs/*.plan.json` 與合併後的 PR）校準。
- **Decision 2 要有自己的門檻**：2026-12-18 實測，Decision 2 給的分數普遍比 Decision 1 低（隱私題沿用 0.3 只抓到 7/16）。每題對 Decision 1、2 各存一組門檻；Decision 2 的門檻沒校準前，畫面上的「Decision 2」選項標「尚未校準」且不能選。
- Decision 不可用（沒金鑰、API 錯誤，`decision.py` exit 3）時，退回該階段預設的思考程度。
- 費用：Decision 用 owner 的 Gemini API 金鑰（月上限 $5），每輪多幾次呼叫，量很小；仍要計入。

## 怎麼做（已選定）

### 考慮過的做法

1. **n8n 上的自訂網頁（選定）**：仿照 `autoImproveStatus`，一個 n8n workflow 用 GET webhook 回傳 HTML（內容由 SSH 取得目前設定），POST webhook 收表單、經 SSH 寫回。不新增服務、看得到目前值、n8n 本來就在跑。
2. n8n 內建 Form 節點：最快，但開啟時不顯示目前設定。owner 未選。
3. ai-dev-workflow 自己跑一個本機小網頁：最好客製，但多一個要啟動、維護的服務。owner 未選。

### 資料與流程

- 設定檔：`auto-improve/stage-models.json`，列入 `.gitignore`，不進公開 repo，owner 每次儲存都不會弄髒工作樹。預設值寫在腳本裡（我的決定）。不存在或讀不懂時一律當成「全部預設」。設定是全域的，五個 repo 共用。
- 寫入路徑：瀏覽器 → n8n POST webhook → SSH forced command（`ssh-entry.sh`）→ 一個驗證腳本（例如 `stage-config.py set`）→ 原子寫入設定檔。
- **安全邊界**：`ssh-entry.sh` 只接受固定格式，例如 `stage-config set <base64 JSON>`；驗證腳本把 JSON 對照允許清單（階段名、家族、模型、思考程度、Decision 版本）逐欄檢查，任何不在清單上的值整筆拒絕。值永遠不進 shell 命令。webhook 只綁本機 n8n（與狀態頁相同），並加一個 CSRF 對策（例如表單內 token 或只接受同源）。
- 讀取：`stage-config show` 回傳目前設定與允許清單（Claude 與 agy 的模型清單固定寫在驗證腳本裡），給網頁產生選單。
- `improve.sh` 每輪開始時讀一次設定（`pick_roles` 之前），整輪用同一份；執行中改設定不影響這一輪。
- 修改 `improve.sh` 時遵守現有規則：有 run 在跑時不能原地編輯（複製、改、`bash -n`、`mv`），改完跑 `./smoke-test.sh`。

### 唯讀階段也能用 Gemini（owner，2026-12-19：全部開放）

規劃、AI 審查、協調者目前只跑 Claude，唯讀與寫入範圍靠 Claude 的 `--allowedTools`／`--disallowedTools`。`run_agy` 用 `--dangerously-skip-permissions` 加單一份 deny 清單 `AGY_DENY`，沒有唯讀模式，而且擋掉 `gh`（headless agy 碰到被擋的指令就結束整輪），但規劃和協調者的 prompt 需要 `gh issue list`／`gh pr list`。

所以要替 agy 做**依階段區分的 deny 設定**：

- 規劃、審查：不能改檔、不能 commit，允許唯讀的 `gh`（`issue list`／`issue view`／`pr list`／`pr view`／`pr diff`），其他照 `AGY_DENY`。
- 協調者：同上，另外只能經 `$GH_POST` 寫入；`COORD_CAN_OPEN` 不成立時不能 `issue create`；`DRY_RUN=1` 時完全不能寫。
- 規劃階段如果仍改了檔，`improve.sh` 在進入實作前要偵測並還原（`git status` 不乾淨就 reset），並在 log 記一筆。

在 `smoke-test.sh` 用假任務證明每一條都擋得住，才在畫面上開放這三個階段的 Gemini 選項。證明之前，這三列的 Gemini 先標「尚未啟用」。

## 之後的階段（另外的專案）

### GPT（Codex CLI）

之後要加時，新增與 `run_agy` 對等的 `run_codex`（`codex exec`、`-m`、思考程度、`--json`），限制要和 agy 一樣（不能 push、不能呼叫 gh／curl／ssh／sudo／docker／其他 agent），並先用 `smoke-test.sh` 證明擋得住。開工前先確認 owner 的 ChatGPT 方案：Codex CLI 顯示「Logged in using ChatGPT」，但記憶中 2026-12-03 時沒有訂閱。

### ollama 選項

選「ollama」的階段要交給 multi-agents-orch。multi-agents 目前只能從頭到交付跑完整任務，沒有「只做一個階段、回傳結果」的指令。需要：

1. 在 multi-agents 開 issue（已開：#222，2026-12-19）：新增單一階段的指令（輸入 prompt 與工作目錄，用它的路由和 Decision 挑 Ollama 模型，輸出結果文字；改檔類階段由它套用 FILE_START 區塊）。由 multi-agents 的 pipeline 實作，Claude 審查後 merge。
2. 之後在 `improve.sh` 新增 `run_multi_agents`，畫面上的 ollama 選項才啟用。
3. 已知限制：本機模型 context 32K（multi-agents #184），大任務會失敗，因此 ollama 適合翻譯、文件這類小階段；失敗照「失敗退回」處理。

第一階段的畫面要預留 GPT 與 ollama 選項（顯示但不能選），之後啟用時不必再改畫面結構。

## 留給實作者決定

- 網頁的版面、文案（繁體中文）、樣式。
- `stage-models.json` 的欄位命名與結構，只要涵蓋上面的選項。
- auto 思考程度的新題目文字與校準方法，只要用 owner 的歷史資料校準並記錄結果。
- 測試：設定驗證腳本要有單元測試（含惡意輸入）；`improve.sh` 的設定讀取與退回用 `smoke-test.sh` 新模式涵蓋。

## 已確認的決定（2026-12-19）

- 放在 n8n 上的自訂網頁。
- auto 只讓 Decision 決定思考程度。
- 三家都列；GPT（Codex）這一版不做；ollama 交給 multi-agents，之後再接。
- 規劃、AI 審查、協調者也開放 Gemini，但要先有依階段區分的 agy 權限並證明擋得住。
- AI 審查設下限，只能選 Opus 或 Neon，自動 merge 照常。

標「我的決定」的項目由 Claude 決定，owner 可以改。

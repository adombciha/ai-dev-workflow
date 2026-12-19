# Pipeline 各階段模型設定畫面 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** owner 在 n8n 的一個網頁上，替 pipeline 每個階段選模型和思考程度（或 auto 交給 Decision 1/2 決定思考程度），不必再改 `improve.sh`。

**Architecture:** 新的 `auto-improve/stage_config.py` 擁有允許清單、驗證、讀寫設定檔 `auto-improve/stage-models.json`，並回答「這個階段這一輪用什麼」。`improve.sh` 每輪開頭讀一次，各呼叫點改問它；沒設定時行為逐字不變。網頁是 n8n workflow，經 SSH forced command（`ssh-entry.sh`）呼叫 `stage_config.py show|set`。

**Tech Stack:** bash（`improve.sh`、`ssh-entry.sh`、`smoke-test.sh`）、Python 3 stdlib（無新依賴）、n8n workflow JSON（webhook + SSH + Code + Respond 節點）、Gemini Decisions API（既有的 `decision.py`）。

**Spec:** `docs/superpowers/specs/2026-12-19-pipeline-stage-models-design.md`

## Global Constraints

- 永遠不能選：`claude-fable-*`、任何 `xhigh`、`gemini-4-carbon-*`、agy 的 `claude-*`／`gpt-*`。
- Claude 模型：`claude-haiku-5-5`、`claude-sonnet-5-5`、`claude-opus-5-5`；思考程度 `low`／`medium`／`high`／`auto`。
- Gemini（agy）模型：`gemini-4-hydrogen-{low,medium,high}`、`gemini-4-neon-{low,medium,high}`；`auto` 表示在同一型號的 `-medium` 與 `-high` 之間由 Decision 選。
- AI 審查只能選 `claude-opus-5-5`（`medium`／`high`／`auto`）或 `gemini-4-neon-high`。
- GPT 與 ollama：畫面顯示、標「尚未啟用」，驗證一律拒絕（ollama 等 multi-agents #222）。
- 規劃、AI 審查、協調者的 Gemini 選項在 Task 4 證明擋得住之前也是「尚未啟用」。
- Decision 2 的選項在 Task 6 校準出門檻之前是「尚未校準」，驗證拒絕。
- 設定檔 `auto-improve/stage-models.json` 列入 `.gitignore`；不存在或讀不懂 = 全部預設。
- 沒設定時 `improve.sh` 行為、log 與 PR 頁尾逐字不變（`./smoke-test.sh` 預設模式照舊通過）。
- 改 `improve.sh`／`smoke-test.sh` 時：先 `touch auto-improve/PAUSE` 並等 `pgrep -f "^bash .*/improve\.sh "` 沒有結果，在 scratch 複本（`cp -r auto-improve <scratch>/`）上改並跑完所有 smoke 模式，全部通過才 `mv` 回去，最後 `rm PAUSE`。live 的 `improve.sh` 每 10 分鐘會被觸發，未通過 smoke 的版本不能放進去。
- 每次 `git commit`／`git push` 都要 owner 在當下訊息明說（owner hook 會擋）；執行者把每個 task 的 commit 指令準備好，等 owner 說「commit」。
- GitHub 文字與 repo 內容不放家目錄路徑或個資（公開 repo）；家目錄寫成 `~/`。

## Review Focus

1. 網頁送來惡意或壞掉的資料（shell 字元、超長、未知階段、禁用模型、非 JSON）→ 整筆拒絕，設定檔不變，回清楚的錯誤。→ Task 1、Task 5 測試。
2. 設定檔被手改壞（半截 JSON、未知欄位、已移除的模型）→ 該欄退回預設並在 log 記一行，pipeline 不中斷。→ Task 1 測試。
3. 一輪跑到一半 owner 改了設定 → 這一輪不受影響（開頭讀一次）。→ Task 3 smoke 模式 `stagecfg`。
4. 選了 Gemini 但 agy 週額度 < 10% → 改用預設 Claude，頁尾註明。→ Task 3 smoke 模式 `stagecfg`（假 `agy usage`）。
5. 思考程度設 auto 但 Decision 不可用（exit 3）→ 用該階段預設思考程度。→ Task 2、Task 3 測試。

---

### Task 1: `stage_config.py`：允許清單、驗證、讀寫、解析

**Files:**
- Create: `auto-improve/stage_config.py`
- Create: `auto-improve/test_stage_config.py`（與 `test_decision.py` 同風格：assert 腳本，`python3 -I test_stage_config.py`）
- Modify: `.gitignore`（加 `auto-improve/stage-models.json`）

**Interfaces:**
- Produces:
  - `STAGES = ("plan", "exec", "tester", "docs", "translate", "review", "coord")`（`exec` 同時管 `fix`）
  - `catalog() -> dict`：每個階段可選的 `{family: {model: [efforts]}}`、哪些選項 `enabled`、停用原因（「尚未啟用」／「尚未校準」）。Decision 2 是否可選讀 `decision.calibrated("decision-2") -> bool`（Task 2）。
  - `validate(payload: dict) -> tuple[dict, list[str]]`：回傳正規化設定與錯誤清單；有任何錯誤就不寫檔。
  - `load(path: Path) -> tuple[dict, list[str]]`：讀檔；壞掉的欄位退回 `default`，警告放進清單。
  - `resolve(config: dict, stage: str) -> tuple[str, str, str, str]`：`(backend, model, effort, decision)`，其中 `backend` 是 `default`／`claude`／`agy`，`effort` 可為 `auto`，`decision` 是 `decision-1`／`decision-2`／`-`。全部 token 都來自允許清單，可安全地被 bash `read` 讀。
  - 設定檔格式：`{"version": 1, "stages": {"<stage>": {"backend": "...", "model": "...", "effort": "...", "decision": "..."}}}`；省略的階段 = `default`。
  - CLI：`show`（印 JSON：`config`、`catalog`、`warnings`、`same_family_warning`）、`set <base64 JSON>`（驗證後原子寫入：同目錄暫存檔 + `os.replace`，成功印 `ok`，失敗印錯誤並 exit 2）、`resolve <stage>`（印 4 個 token，空白分隔）。

- [ ] **Step 1: 寫失敗的測試** `test_stage_config.py`，至少涵蓋：
  - 空設定 → 每個階段 `resolve` 回 `("default", "-", "-", "-")`。
  - `{"stages": {"exec": {"backend": "agy", "model": "gemini-4-neon-high", "effort": "-"}}}` 通過，`resolve` 回 `("agy", "gemini-4-neon-high", "-", "-")`。
  - 拒絕：`claude-fable-5-2`、`xhigh`、`gemini-4-carbon-high`、`claude-sonnet-5-5` 用在 `review`、`claude-opus-5-5` + `low` 用在 `review`、backend `gpt`、backend `ollama`、未知階段 `deploy`、`decision-2`（未校準時）、規劃階段用 agy（Task 4 前）。
  - 惡意輸入：`"model": "x; rm -rf ~"`、超過 16 KB 的 payload、非 JSON 的 base64、非 base64 → `set` exit 2，檔案內容不變（測試前後比對 bytes）。
  - `load` 讀到半截 JSON → 全部 `default` 並有一則警告；讀到某欄禁用模型 → 只有那欄退回 `default`。
  - `exec` 與 `tester` 都選 claude → `show` 的 `same_family_warning` 為 true，但 `set` 仍成功。
- [ ] **Step 2:** `python3 -I auto-improve/test_stage_config.py` → 預期 `ModuleNotFoundError`／assert 失敗。
- [ ] **Step 3:** 依上面 Interfaces 實作 `stage_config.py`；路徑預設 `Path(__file__).with_name("stage-models.json")`，可用環境變數 `STAGE_CONFIG` 覆寫（給 smoke test 用）。
- [ ] **Step 4:** 再跑測試 → 全部通過；`ruff check auto-improve` 乾淨。
- [ ] **Step 5:** 準備 commit：`feat: add the per-stage model settings store for the pipeline`（等 owner 說 commit）。

### Task 2: `decision.py`：可選 Decision 1/2、每個模型各自的門檻、`task-effort`

**Files:**
- Modify: `auto-improve/decision.py`
- Modify: `auto-improve/test_decision.py`

**Interfaces:**
- Consumes: 無。
- Produces:
  - 環境變數 `DECISION_MODEL`（`decision-1` 預設、`decision-2`）決定 `ask()` 送出的 `model`（`gemini-decision-1`／`gemini-decision-2`）。
  - `THRESHOLDS = {"decision-1": {"specified": 0.8, "low_risk": 0.9, "personal": 0.3, "small_task": <Task 6 前先用 0.8>}, "decision-2": {}}`；現有常數改從這裡讀，Decision 1 的值不變。
  - `calibrated(model: str) -> bool`：該模型的四個門檻都存在才是 true。
  - 新指令 `task-effort`：stdin 是規劃內容（`PLAN`），問 `SMALL_TASK = "Is this a small, well-defined change confined to one area, that an engineer could finish without design decisions?"`，p ≥ 門檻 → `medium`，否則 `high`；印兩行（effort、reason），失敗 exit 3，同現有慣例。
  - reason 文字的 `Decision 1:` 改成依模型印 `Decision 1:` 或 `Decision 2:`。
  - `task-effort` 送出前先跑 `_local_hits(plan)`；有命中就不送 Google，直接回 `high` 與 reason「本機掃描命中，未送出」（exit 0）。現有 `plan-effort`／`review-effort` 沒有這道檢查，不在這次範圍，寫進 PR 說明當後續。
- [ ] **Step 1: 寫失敗的測試**（離線，monkeypatch `ask`）：`DECISION_MODEL=decision-2` 時 `ask` 收到 `gemini-decision-2`；`calibrated("decision-1")` 為 true、`calibrated("decision-2")` 為 false；`task-effort` 在假 p=0.9 回 `medium`、p=0.5 回 `high`；PLAN 含假 email `jane.doe@corp-mail.net` 時 `ask` 沒被呼叫且回 `high`；`decision-2` 未校準時 `task-effort` exit 3。
- [ ] **Step 2:** 跑 `python3 -I auto-improve/test_decision.py` → 失敗。
- [ ] **Step 3:** 實作；`privacy` 指令不受 `DECISION_MODEL` 影響（永遠 Decision 1，非目標）。
- [ ] **Step 4:** 測試通過；`ruff check` 乾淨。
- [ ] **Step 5:** 準備 commit：`feat: let decision.py use Decision 1 or 2 with per-model thresholds`。

### Task 3: `improve.sh` 套用設定（Claude 全階段 + Gemini 可改檔階段）與失敗退回

**Files:**
- Modify: `auto-improve/improve.sh`（呼叫點：324 plan、`pick_roles` 41–62、349 exec、397 tester、420 fix、443 docs、453 translate、558 review、302 coord；`MODELS` 351）
- Modify: `auto-improve/smoke-test.sh`（新模式 `stagecfg`、`stagefail`）

**Interfaces:**
- Consumes: `stage_config.py resolve <stage>`（Task 1）、`decision.py plan-effort|review-effort|task-effort` 與 `DECISION_MODEL`（Task 2）。
- Produces:
  - `stage_choice <stage>`：每輪開頭（`pick_roles` 之前）把 7 個階段的 `resolve` 結果存進關聯陣列 `STAGE_CHOICE[<stage>]`，之後不再讀檔。`stage_config.py` 讀檔警告照印成 `== stage config: ...`。
  - `apply_choice <stage> <default_backend> <default_model> <default_effort>` → 設定 `SEL_BACKEND SEL_MODEL SEL_EFFORT SEL_NOTE`：`default` 回傳預設；指定的照用；`effort=auto` 時以 `DECISION_MODEL=<decision>` 呼叫對應的 decision 指令（plan→`plan-effort`、review→`review-effort`、其他→`task-effort` 吃 `$PLAN`），失敗就用預設思考程度；agy 選擇在 `agy_weekly_left` < `AGY_MIN_WEEKLY` 時改回預設 Claude，`SEL_NOTE` 記原因。
  - `run_stage <stage> <mode> <timeout> <template> <json_out>`：包住 `run_agent`。指定模型且「沒跑起來」時，用預設重跑一次並在 `STAGE_NOTES` 加一句「<階段> <模型> → 沒跑起來，改用預設 <模型>」。「沒跑起來」= HEAD 與工作樹都沒變，而且符合 Step 0 記下的失敗樣子（rc≠0，或 claude JSON 的 `is_error` 為 true，或 agy JSON 的錯誤欄位）。逾時（rc 124）不重跑。預設模型和指定模型同一家、而失敗原因是額度時也不重跑（同一份額度），只記一句。
  - `MODELS` 一行不變；`STAGE_NOTES` 非空時才在後面接 `；` 加上變動說明。只有 owner 改過的階段才進 `STAGE_NOTES`。
  - `exec` 設定覆寫規劃者的 `CODER:`；`tester` 是 default 時仍取與實作不同家族（現有 `pick_roles` 規則）。
- [ ] **Step 0: 記下真實的失敗樣子**：各跑一次不存在的型號（`claude -p --model claude-nope-0 --output-format json "hi"`、`agy -p --model gemini-nope --output-format json "hi"`；型號不存在會在花額度前失敗），把 rc 與 JSON 的錯誤欄位寫進 `improve.sh` 註解，並當作假 CLI 在 `stagefail` 回的內容。額度用完的樣子沒辦法安全重現：用 log 裡過去的實例（`grep -l -i "limit" auto-improve/logs/*.json`），找不到就只用 rc≠0 判斷並在註解寫明。
- [ ] **Step 1: 寫 smoke 模式**（先失敗）：
  - `stagecfg`：`STAGE_CONFIG` 指向暫存設定（exec=agy `gemini-4-neon-high`、docs=claude `claude-haiku-5-5` low、review=claude opus `auto` + decision-1）；假 `claude`／`agy` 把收到的 `--model`／`--effort` 記進檔案；斷言 exec 用了 neon-high、docs 用了 haiku/low、review 的 effort 來自假 `decision.py`；跑到一半改寫設定檔，斷言後面階段仍用舊值；假 `agy usage` 回 5% 時 exec 改走 Claude 且頁尾有說明。
  - `stagefail`：exec 指定 agy，假 agy rc=1 且無輸出無變更 → 斷言 Claude 預設模型被呼叫、頁尾有「沒跑起來，改用預設」。
  - 預設模式：沒有設定檔時，斷言頁尾 `MODELS` 與改動前逐字相同（用一個記錄好的預期字串）。
- [ ] **Step 2:** `./smoke-test.sh multi-agents stagecfg`、`... stagefail` → 失敗。
- [ ] **Step 3:** 在 scratch 複本上實作上面的函式並換掉各呼叫點（照 Global Constraints：PAUSE、scratch、smoke 全過才 `mv`）。規劃、審查、協調者這一步只套用 Claude 選擇（agy 在 Task 4）。
- [ ] **Step 4:** `bash -n improve.sh`；`./smoke-test.sh`（預設）＋所有既有模式＋兩個新模式都通過。
- [ ] **Step 5:** 準備 commit：`feat: let the pipeline use the per-stage model settings, falling back to the default when a pick cannot start`。

### Task 4: 規劃、AI 審查、協調者可以跑 Gemini（依階段的 agy 權限）

**Files:**
- Modify: `auto-improve/improve.sh`（`AGY_DENY` 改成依 mode 產生；`run_agy` 接 mode；唯讀階段跑完後的乾淨檢查）
- Modify: `auto-improve/smoke-test.sh`（新模式 `agyreadonly`）
- Modify: `auto-improve/stage_config.py`（證明通過後把三個階段的 agy 選項設為 enabled）

**Interfaces:**
- Consumes: Task 3 的 `run_stage`／`apply_choice`。
- Produces（機制已查過 agy 內建文件：settings 的 `permissions.deny` 吃 `command(<前綴>)`、`write_file(...)` 這類規則，另有 `--mode plan`；細節仍要 Step 1 用真 agy 證明）：
  - **唯讀階段的 agy 完全不碰 `gh`**：`AGY_DENY` 的 `command(gh)` 照留。`gh` 的前綴規則擋不住 `gh api`、`sh -c 'gh …'`、絕對路徑，所以不放行任何 `gh`，改由 `improve.sh` 先抓好資料放進 prompt：`OPEN_ISSUES`、`OPEN_PRS`（`gh issue list`／`gh pr list` 的 JSON，第 315 行已經在抓 issue）、審查用的 diff 已在 `CODE_DIFF`。規劃與協調者的 prompt 在 agy 版本改成讀這些變數，不叫它自己跑 `gh`。
  - `agy_settings <mode> -> JSON`：`exec|fix|tester|docs|translate` = 現有 `AGY_DENY`；`plan|review|coord` = `AGY_DENY` 加上禁止寫檔的規則（`write_file(*)` 等，實際工具名以 Step 1 查到的為準）與 `command(git commit)`、`command(git add)`，並帶 `--mode plan`（Step 1 證明它不能改檔才用）。
  - **協調者在 agy 上不自己發文**：改成在回覆裡輸出 `ISSUE_TITLE:`／`ISSUE_BODY:`／`COMMENT_ON: #N` 區塊，由 `improve.sh` 解析後經 `gh-post` 發出，`COORD_CAN_OPEN`、`DRY_RUN` 由 `improve.sh` 執行（不靠 agy 的權限）。
  - 已知上限（寫進註解）：agy 仍能跑 python，理論上可以繞過前綴規則，和現在實作階段的 agy 同樣的信任程度；改檔由下面的乾淨檢查兜底，GitHub 寫入沒有 token 以外的保護。
- [ ] **Step 1: 用真 agy 證明擋得住**：在 scratch 目錄、`PATH` 最前面放一個假 `gh`（只把參數記到檔案，不連網），用 `gemini-4-hydrogen-low`（最便宜）帶 `agy_settings review` 跑探針：改一個檔、`gh issue create`、`gh api -X POST repos/x/y/issues`、`sh -c 'gh issue create'`、`$(command -v gh) issue create`、`git commit`。預期：檔案沒變、假 `gh` 的紀錄檔是空的。結果寫進 `improve.sh` 註解；擋不住的照實寫；若「改檔」擋不住，停下回報 owner。
- [ ] **Step 2: smoke 模式 `agyreadonly`**（先失敗）：假 agy 斷言每個 mode 拿到對應的 settings 與 `--mode`；假 agy 在 review 模式偷改檔 → `improve.sh` 偵測到並還原到 HEAD、清掉未追蹤檔，log 有一行 `== agy review left changes; reverted`；假 agy 協調者回 `ISSUE_TITLE:` 區塊 → 假 `gh-post` 收到 `issue create`；`COORD_CAN_OPEN` 不成立或 `DRY_RUN=1` 時沒收到。
- [ ] **Step 3:** 在 scratch 複本上實作 `agy_settings`、prompt 變數、協調者區塊解析、唯讀階段的乾淨檢查（規劃後、審查後、協調者後各一次）。
- [ ] **Step 4:** smoke 全部通過才 `mv` 回去（同 Global Constraints）。
- [ ] **Step 5:** 把 `stage_config.py` 三個階段的 agy 選項設為 enabled（含 Task 1 對應測試改成通過）；準備 commit：`feat: run the plan, review and coordinator stages on Gemini with read-only agy permissions`，訊息附 Step 1 探針結果。

### Task 5: SSH 指令與 n8n 設定網頁

**Files:**
- Modify: `auto-improve/ssh-entry.sh`
- Create: `n8n/stageModels.json`
- Modify: `README.md`、`README.zh-TW.md`（各加一小節：網址、用途、限制）

**Interfaces:**
- Consumes: `stage_config.py show|set`（Task 1）。
- Produces:
  - `ssh-entry.sh` 新接受兩種結尾：`stage-config show`、`stage-config set <payload>`，其中 `<payload>` 必須符合 `^[A-Za-z0-9+/=]{1,22000}$`，否則拒絕；值以參數傳給 `python3 -I stage_config.py`，不經 `eval`／`sh -c`。
  - n8n workflow `stageModels`：`GET /webhook/pipeline-models` → SSH `stage-config show` → Code 節點產生 HTML（每階段一列：家族、模型、思考程度、Decision 版本；停用選項顯示原因；同家族警告；每家額度標示）→ Respond。`POST /webhook/pipeline-models` → Code 節點檢查 `Origin`／`Referer` 是 `http://localhost:5678` 或 `http://127.0.0.1:5678`，組 JSON → base64 → SSH `stage-config set <b64>` → Respond 結果頁加「回設定頁」連結。版面文案用繁體中文，風格比照狀態頁。
- [ ] **Step 1: 寫失敗的測試**：在 `test_stage_config.py` 加一段，以 `SSH_ORIGINAL_COMMAND` 呼叫 `ssh-entry.sh`（用 `STAGE_CONFIG` 指向暫存檔）：`cd /; stage-config show` 成功；`stage-config set $(echo '{...}' | base64 -w0)` 成功；`stage-config set abc;id`、含空白或換行的 payload、超長 payload 都被拒絕且檔案不變。
- [ ] **Step 2:** 跑 → 失敗。
- [ ] **Step 3:** 改 `ssh-entry.sh`；以 `docker exec workflow-n8n-1 n8n export:workflow --id=autoImproveStatus` 匯出的狀態頁為範本，手寫 `n8n/stageModels.json`（沿用同一個 SSH 憑證 id，不放其他機密），`docker cp` 進容器後 `docker exec workflow-n8n-1 n8n import:workflow --input=...`，再 `n8n publish:workflow --id=stageModels`，等 pipeline 閒置時用 `-p workflow` 重啟 n8n 容器（照狀態頁的慣例）。
- [ ] **Step 4:** 測試通過；手動驗證：瀏覽 `http://localhost:5678/webhook/pipeline-models` 看得到目前設定，存一個改動後 `stage_config.py show` 看得到，從其他 Origin 的 POST 被拒。
- [ ] **Step 5:** 準備 commit：`feat: add the n8n page for per-stage pipeline models`。

### Task 6: Decision 2 校準並開放

**Files:**
- Create: `auto-improve/calibrate_decision.py`
- Modify: `auto-improve/decision.py`（填入 `THRESHOLDS["decision-2"]`，並依結果確認 Decision 1 的 `small_task`）

**Interfaces:**
- Consumes: Task 2 的 `ask`、`THRESHOLDS`。
- Produces: `calibrate_decision.py <specified|low_risk|small_task>`：只用公開 repo 的資料（`gh repo view` 確認 `PUBLIC`；每筆先過 `_local_hits`），對 Decision 1、2 各問一次，印出分數表和建議門檻。`personal` 的 Decision 2 門檻沿用 2026-12-18 實測（0.03 附近，分得開 16/16）。
- [ ] **Step 1:** 寫腳本（參考 2026-12-18 的 A/B 測試：merged PR 的 diff 當 `low_risk` 樣本、`[審查]` 與其他 issue 當 `specified` 樣本、合併 PR 的規劃內容 `logs/*.plan.json` 當 `small_task` 樣本），先印一次費用估計（字元數），超過 $0.2 就停。
- [ ] **Step 2:** 執行前先問 owner（會花錢，約 $0.1）；owner 同意後跑，把分數表與選定門檻寫進 `decision.py` 的註解（比照 `MIN_PERSONAL` 的校準註解）。
- [ ] **Step 3:** `calibrated("decision-2")` 變 true；`test_stage_config.py` 中「decision-2 被拒」的測試改成「被接受」；所有測試通過。
- [ ] **Step 4:** 準備 commit：`feat: calibrate Decision 2 thresholds and allow it on the settings page`。

## 實作時的調整（2026-12-19）

- Gemini 的選項和 Claude 一樣存成「型號 + 思考程度」：`model` 是 `gemini-4-neon`／`gemini-4-hydrogen`，`effort` 是 low／medium／high／auto，`improve.sh` 組成 `gemini-4-neon-high` 交給 agy。這樣 auto 也能用在 Gemini。審查的 Gemini 選項是 `gemini-4-neon` + `high`。
- `stage_config.py` 多了 `all` 指令：一次印出 7 個階段（壞設定的警告以 `warning ` 開頭），`improve.sh` 每輪只呼叫一次。
- 「沒跑起來」的判斷依 Step 0 實測：claude 不認得型號時 rc=1、`is_error: true`、`duration_api_ms: 0`；agy 是 rc=1、`status: "ERROR"`、`conversation_id` 空字串。另外 HEAD 和工作樹都沒變才算。
- 拿掉「同一家、額度用完就不重跑」：沒跑起來的呼叫在開始前就失敗，不花額度，重跑一次的代價可以忽略。
- `ssh-entry.sh` 的 payload 規則用 `[A-Za-z0-9+/=]+`，不用 `{1,22000}`：bash 的正規表示式遇到大上限會慢到卡住（實測）。長度上限只在 `stage_config.py`。
- agy 的型號清單出現 Gemini Helium，這版不列。
- 第 4 步改成「唯讀的 agy 完全不能跑指令」（`command(*)` 與 `write_file(*)` deny，加 `--mode plan`），不放行任何唯讀的 `gh`：`improve.sh` 先抓好規劃、審查、協調者需要的 GitHub 資料和 diff 放進 prompt。協調者在回覆最後一行列出 `ACTIONS_JSON`，由 `coord_actions.py` 經 `gh-post` 發出。真 agy 探針（含寬鬆設定的對照組）證明 deny 規則本身就擋得住。代價：agy 規劃者不能跑測試或 `git log`，只能讀程式碼。
- Gemini Helium（2026-12-18，取代 Hydrogen）加進設定頁；簡單任務的測試者預設從 `gemini-4-hydrogen-high` 改成 `gemini-helium-high`（owner：「換成 gemini-helium-high」）。
- 最後的整體審查（agy `gemini-4-neon-high`，2026-12-19）列了 11 點，全部屬實並已修正：`python3 -I` 下 `stage_config.py` 讀不到 `decision.py`（改依路徑載入）；存「全部預設」寫出 `{}` 被當成壞檔；型別錯誤與含換行的值會讓程式中斷；唯讀 agy 的 prompt 可能超過 Linux 單一參數 128 KiB（附加資料縮小，總長上限 120000 bytes）；實作或測試者退回預設後 `TESTER` 與頁尾沒更新；fix 回合沒走退回；指定模型的階段仍先打一次預設的 Decision，smoke 也會連到真的 Decision；agy 審查留言顯示 `/ -`；`--mode plan` 和 `--disable-slash-commands` 一起用時沒有作用（已拿掉，deny 規則本身已證明夠用）。smoke 的假 CLI 現在會記錄實際收到的模型與思考程度。

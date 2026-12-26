# AI Dev Workflow

[English](README.md) · **繁體中文**

林華振 (Evan Lin) · 2026-12 · GitHub: https://github.com/adombciha

## 摘要

我自己設計並在運作兩套互相配合的系統：

1. **n8n 自動改進流水線**（就是這個 repo）：n8n 每 10 分鐘觸發一次，輪流對 5 個 repo 跑「規劃 → 實作 → 獨立測試 → 文件 → 檢查 → AI 審查 → 合併」。全程無人值守，每一步的結果都由流水線自己驗證，不採信 AI 的自我回報。
2. **[Multi-Agent Orchestrator](https://github.com/adombciha/multiple-agents-orch)**（開源，Python）：用確定性狀態機協調 PM、Architect、RD、QA、Reviewer 等角色，把每個角色分派給本機 Ollama 或雲端模型；變更都在獨立的 Git worktree 裡進行，交付前一定要人確認。

兩者的關係：流水線每天在改進 Orchestrator 本身。下一步是讓 Orchestrator 接手流水線的實作階段，簡單的工作交給本機模型，只在需要時才用 Claude，以降低 token 用量。

## 成果（截至 2026-12-08）

| 項目 | 數字 |
|---|---|
| 流水線開始運作 | 2026-11-30 |
| 自動產生並合併的 PR | 94 個，4 個 repo，8 天（Orchestrator 42、gitMCPApplication 25、stockMCP 21、destiny-calculator 6） |
| Orchestrator 規模 | 372 個 commit、約 19,000 行 Python（不含測試）、1,700 多個測試，CI 跑 Python 3.12 / 3.13 |
| 文件 | README 有 5 種語言版本，由流水線在同一個 PR 內同步 |

## 一、n8n 自動改進流水線

### 流程

```
n8n 排程（每 10 分鐘）→ SSH → improve.sh <repo>，5 個 repo 依序執行
  前置檢查：暫停開關、每個 repo 每天最多 9 次、該 repo 還有未合併的 PR 就跳過、已收斂就跳過
  1.  規劃      Claude Opus 讀 README、open issues、過去 PR 的審查意見和研究筆記，只挑一件事：
                open issue → roadmap → 找得到重現方法的 bug。同時評難度、決定由哪個模型寫程式
  2.  實作      依難度選模型：Claude Sonnet / Opus，或 Gemini（Antigravity CLI）
  2a. 獨立測試  由「沒寫程式的另一家模型」依規劃寫測試，只保留測試檔
  2b. 文件      CHANGELOG 和繁體中文操作手冊
  2c. 翻譯      README 有改，就由 Claude Haiku 同步其他語言版本
  3.  獨立檢查  流水線自己重跑整套測試（Orchestrator 另加 ruff lint）
  4.  機械關卡  測試全過、非測試程式碼的變更少於 300 行、沒有刪除或放寬測試、CI 通過
  5.  AI 審查   Claude Opus 以「找理由不合併」的立場審 diff；第 4 步沒過就不跑這一步
  合併：3 個 repo 自動合併；核心的 Orchestrator 一律人工審查後才合併
  協調者：Claude Opus 以產品負責人的角度看這次的結果，開 issue 引導下一輪
```

### 設計重點

- **不採信 AI 的自我回報**：測試和 CI 結果都由流水線自己檢查。
- **寫程式和寫測試用不同家的模型**（Claude 和 Gemini 互換），讓同一個模型的盲點不會同時出現在程式和測試裡。測試沒過時，先退回給寫測試的模型一次，再給寫程式的模型一次，並在 PR 標明是程式錯還是測試錯。
- **便宜的檢查先跑**：機械關卡沒過，就不花 token 跑 Opus 審查。
- **閉環**：審查發現的問題開成 `[審查]` issue，協調者的建議開成 `[協調者]` issue；下一輪規劃優先處理 issue，PR 合併時用 `Fixes #N` 自動關閉。
- **知道什麼時候該停**：規劃者只接受「會影響使用者」的工作（open issue、roadmap、能重現的 bug），不做純重構或美化。連續 3 次回答「沒有值得做的事」，該 repo 就標記為收斂、不再執行，避免為了產出而硬改。
- **每個 repo 有自己的長期記憶**：研究筆記記錄每次探查過哪些模組、發現什麼；規則檔記錄驗證過的教訓，規劃、實作、審查三個角色都必須讀。
- **成本控制**：只用 Claude Max 訂閱，不用按量計費的 API。實測規劃階段占了 Claude 用量的 49%，所以當待辦全是已寫明原因和修法的 issue 時，規劃改用較低的 effort，並以 PR 品質決定要不要保留這個做法。
- **各階段模型不必改腳本**：`http://localhost:5678/webhook/pipeline-models` 這個頁面（n8n workflow，`n8n/stageModels.json`）可以替每個階段選模型和思考程度，或選 auto 交給 Gemini Decision 決定 medium 或 high。改動從下一輪生效。指定的模型沒跑起來時會改用預設重跑一次，PR 頁尾會註明。頁面只列出允許清單裡的模型（不含 Fable、Gemini Carbon；xhigh 只有規劃與 AI 審查的 Opus 與 Gemini Neon 可以選；AI 審查只能選 Opus 或 Gemini Neon），儲存時會驗證短時效簽章 CSRF token（`stage_config.py`，金鑰存放在 repo 外的 `~/.cache/auto-improve/`）並將 webhook CORS 鎖定為本機，每次儲存 `stage_config.py` 也會再檢查一次。目前預設停用 Claude（`CLAUDE_ENABLED=0`，設為 `1` 可重新啟用）：各階段預設與退回皆改用 `agy`（Gemini），Gemini 週額度低於 10% 時會直接跳過該輪等待重置。
- **安全**：每次都在獨立的 Git worktree 執行；Gemini agent 用 deny 規則禁止 push、gh、curl/ssh、sudo、docker；規劃明文禁止修改 CI、secrets、依賴套件，也不准為了讓指標變好看去調參數或放寬測試。
- **只有一條發布的路**：pipeline 要貼到 GitHub 的東西（pull request、審查留言、協調者開的 issue 和留言）全部經過 `auto-improve/gh-post`。公開 repo 會先在本機掃描標題、說明、commit 訊息和 diff 新增的行（base 分支上已經公開的內容不重複檢查） 有沒有個人資料（家目錄路徑、email、token），再請 Gemini Decision 複查；任一邊找到，或檢查沒有結論（本機掃描無法執行、看不懂 Decision 的回答），就不 push，分支留在本機給維護者檢查。審查留言被擋時，改貼一句簡短說明，全文留在本機日誌。連不上 Decision 時只靠本機掃描決定，PR 最後會加一行註明（issue 和留言不加）。離線檢查：`python3 -I auto-improve/test_gh_post.py`。

## 二、Multi-Agent Orchestrator（開源）

https://github.com/adombciha/multiple-agents-orch

### 狀態機

```
PLANNING → DEVELOPING_PLAN → REVIEWING_PLAN → IMPLEMENTING
→ TESTING → REVIEWING_CODE → WAITING_FOR_DELIVERY → COMPLETED
```

QA 失敗或 Reviewer 退回就回到 IMPLEMENTING；超過重試上限就停在 WAITING_FOR_OWNER，由人決定通過、重做或否決。

### 設計重點

- **角色分工**：PM 分析需求並視需要加派專家（UI/UX、DevOps、FAE 等），Architect 審計畫，RD 實作，QA 跑測試並附上證據給出判定，Reviewer 對照需求、計畫、測試結果和 diff 審查，Assistant 產出 CHANGELOG。
- **多後端路由**：本機 Ollama、Antigravity CLI（Gemini / Claude）、Codex。一個本機小模型只負責路由決策，而且只收到任務摘要、收不到完整 prompt；路由失敗就退回固定順序。
- **用管理小公司的方式管理模型**：本機模型是「員工」，有依表現更新的信任權重；雲端模型是「外包」，有獨立的計分卡。QA 依權重投票；本機模型一直卡關時，自動轉給評分最高的外包處理。
- **公司記憶**：SQLite + FTS5 記錄失敗教訓，以 RAG 注入之後的 prompt。只有固定的程式碼能寫入，模型輸出不會直接寫進去，避免 prompt injection 汙染長期記憶；雲端模型看不到這份記憶。
- **可靠運作**：狀態快照原子寫入、執行鎖、在步驟邊界暫停、重啟後保留審查意見。交付要先看 Git 預覽，再用 token 二次確認；一般的繼續執行永遠不會合併。
- **可觀測**：用 LiteLLM 記錄 token 用量（不存 prompt 和輸出），另有本機 GUI 顯示狀態和可執行的操作。

## 三、執行環境

- WSL2 + Docker：n8n、Qdrant（向量資料庫）；無人值守執行不會寫進 ai-memory：它只記錄放了 `.ai-memory.toml` 標記檔的 repo，pipeline 的 worktree 沒有標記檔，pipeline 的 agent 也不能用它的 MCP 工具。
- Windows 上的 Ollama 跑本機模型；`ollama-proxy/` 讓容器連得到它。
- n8n webhook 狀態頁：每個 repo 的進度、當天執行次數和收斂狀態。

## 流水線維護的 repo

| Repo | 內容 | 公開 |
|---|---|---|
| [multiple-agents-orch](https://github.com/adombciha/multiple-agents-orch) | 上面的 Multi-Agent Orchestrator | 公開 |
| [video-dubbing](https://github.com/adombciha/video-dubbing) | 地端影片配音，中英互轉；語音辨識、翻譯、語音合成都在本機執行 | 公開 |
| [destiny-calculator](https://github.com/adombciha/destiny-calculator) | Streamlit 命盤工具（紫微斗數、八字、占星等） | 公開 |
| stockMCP | 台股指數分析，附 MCP server | 私人 |
| gitMCPApplication | 桌面 app：選檔案、AI 草擬 Conventional Commits 訊息、確認後 commit 並 push | 私人 |

## 這個 repo 的內容

| 路徑 | 用途 |
|---|---|
| `auto-improve/improve.sh` | 流水線本體：每次執行最多產生一個 PR |
| `auto-improve/*-prompt.md` | 各角色的 prompt：規劃、實作、測試、修正、文件、翻譯、審查、協調者 |
| `auto-improve/smoke-test.sh` | 用假的 `claude` CLI 端到端檢查 `improve.sh`：不呼叫模型、不 push |
| `auto-improve/status.sh` | 給 n8n 狀態頁用的進度報告 |
| `auto-improve/ssh-entry.sh` | SSH forced command：n8n 的金鑰只能執行 `improve <repo>` 或 `status` |
| `auto-improve/notes/multi-agents.rules.md` | 每個 repo 規則檔的範例 |
| `n8n/autoImproveNight1.json` | n8n workflow：排程 → 5 個 SSH 節點（不含憑證） |
| `docker-compose.yml` | n8n 和 Qdrant，只開放給本機 |
| `ollama-proxy/ollama_proxy.py` | 把容器的連線轉給 Windows 上的 Ollama |

這是個人環境的快照：預設目標 repo 都在 `$HOME` 底下，並需要已登入的 `claude` CLI、Antigravity CLI（`agy`）和 `gh`。執行紀錄和各 repo 的研究筆記沒有放進來。

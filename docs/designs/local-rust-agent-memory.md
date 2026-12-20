# Local Rust Per-Folder Cross-Agent Memory Tool

* **Author:** Evan (Hua Chen) Lin
* **Date:** 2026-12-20

## Overview

This concept defines a single-binary, local-only Rust memory tool replacing two problematic workflows on a 16 GB RAM workstation (WSL2 + Docker + Ollama):

1. **Manual Redis session save/load** (used previously on another machine), which requires manual commands and burns LLM tokens during compaction on save and full-history injection on load.
2. **Hindsight** (installed on this host), which depends on Docker and a local LLM server and exceeds available memory headroom alongside existing Docker services and Ollama.

The converged design is a lean, static Rust binary (`rusqlite` with bundled SQLite WAL + FTS5 `tokenize='trigram'` + BM25, zero neural embedding runtime, zero Docker, zero background daemon) exposed as both fast fail-open hook commands and a shared `stdio` MCP server. It stores all state out-of-tree under an XDG data directory with zero project-folder footprint (no files, no symlinks, no `.gitignore` edits), removes data automatically when a folder is deleted (via two-phase tombstone GC), captures deterministic workspace and command telemetry at 0 extra LLM tokens, pairs that with explicit lightweight MCP writes (`memory_handoff`, `memory_pin`) for semantic branch purpose and gotchas, and shares context across **Claude Code**, **Codex CLI**, and **Antigravity CLI (`agy`)**.

## Analysis

### Goldfish Reviewer Status

All seven independent Goldfish lenses completed review in fresh contexts:

| Reviewer | Brainstorm Lens | Status |
| --- | --- | --- |
| `egm-design` | Cost, Quota & Token Economics + Architecture & Risk | completed |
| `egm-codebase-details` | Codebase Grounding, Host Reuse & Maintenance | completed |
| `egm-zoom-out` | Contrarian / YAGNI & Complexity Minimization | completed |
| `egm-comprehension` | UX, Developer Ergonomics & Naive-Reader Clarity | completed |
| `egm-implementation-readiness` | Implementation Readiness, Migration & Compatibility | completed |
| `egm-structural` | Observability, SRE Debuggability & Structural Coherence | completed |
| `egm-inventive-catalyst` | TRIZ Contradiction Elimination & Ideal Final Result | completed |

### Host Reality Check & Coexistence Context

Codebase and host inspection verified key constraints on this workstation that directly shape implementation and rollout:

1. **Active overlapping plugins on this host:** Beyond Hindsight (scheduled for retirement), this workstation also has `context-mode` (SQLite FTS5 session continuity in Claude/Codex), `TokenEconomizer` (`microskills=envfacts` in Claude/Codex, experimental `agy`), `ecc_ecc-memory` MCP, and `~/.config/owner-hooks/owner_hooks.py` (`L1–L40`). Coexistence or selective disablement of overlapping startup hooks must be settled during formal design so multiple memory layers do not inject duplicate context.
2. **Existing reference patterns owned by the author:** `~/multi-agents/orchestrator/core/brain.py` (`L1–L160`), `~/multi-agents/orchestrator/core/role_memory.py` (`L1–L65`), and `~/multi-agents/orchestrator/core/memory_inject.py` (`L14–L200`) already validate SQLite + FTS5 (`tokenize='trigram'`) + BM25, character budgeting, prompt-injection delimiter escaping, and evidence-gated promotion (`trial`/`active`/`retired`) on Traditional Chinese + English workloads.
3. **Intentional exception to language rule:** [auto-improve/notes/_owner.rules.md](../../auto-improve/notes/_owner.rules.md#L6) records a standing rule against rewriting in another language for speed. The author explicitly approves a lean Rust binary here to obtain a single static executable free of nvm/Node/venv PATH drift across hook shells. On the 16 GB host, compilation must cap build parallelism (e.g., `CARGO_BUILD_JOBS=2`) to avoid compile-time swap/OOM spikes.
4. **Unattended pipeline exemptions:** [auto-improve/improve.sh](../../auto-improve/improve.sh#L17-L23) runs unattended jobs in ephemeral worktrees (`~/.cache/auto-improve/wt-*`) and disables interactive hooks via `HINDSIGHT_CONFIG`, `TE_DISABLE=1`, and `PLUGINS_OFF`. The new tool must mirror `owner_hooks.py`'s exemption rules (`MULTI_AGENTS_POLICY`, `/.cache/auto-improve`, `/.ai-company`) and expose a single kill-switch env var (`AGENT_MEM_DISABLED=1`).
5. **Anti-poisoning baseline:** [README.md](../../README.md#L79) states that limiting writes to fixed code paths prevents prompt injection from poisoning long-term memory. All injected context must be framed as advisory historical data subordinate to live repo files and user prompts, and sentinel tags must be stripped on ingest to block self-amplifying feedback loops.

### Converged Architecture & Risk Mitigations

#### 1. Retrieval Engine & Token Economics (Prompt-Cache Safe)
* **Engine:** Bundled SQLite (`WAL`, `synchronous=NORMAL`, `busy_timeout=5000`, `mmap_size=0`) + **FTS5 (`tokenize='trigram'`) + BM25F** + structured metadata (`workspace_id`, `branch`, `scope`, `referenced_files`). No ONNX runtime, no neural weights, **0 MB idle RAM**, **8–15 MB transient RSS**, **5–15 ms latency**, native support for Traditional Chinese + English + exact code tokens.
* **Two-tier prompt-cache-safe delivery:**
  * **Tier 1 (Turn-1 Bootstrap, <=500 tokens):** Injected once on fresh session start (skipped or byte-identical on `--resume`/`--continue` to preserve 75%–90% prefix prompt caching). Contains live git snapshot (`branch`, `HEAD`, dirty files, recent commits), active branch's `branch_state` handoff card, and top verified repo habits/gotchas.
  * **Tier 2 (On-Demand Cold Search via MCP `memory_search`):** Never auto-injected per turn. Appends results at the conversation tail as normal tool output, preserving prefix cache while letting the calling LLM expand synonyms/keywords at zero local RAM cost.

| Approach (5-session branch workflow) | Capture Tokens / Session | Retrieval Tokens / Session | Prompt Cache Effect | 5-Session Extra Token Total | Peak RAM | Hook Latency |
| --- | --- | --- | --- | --- | --- | --- |
| Manual Redis save/load | 2,000–5,000 | 1,500–3,000 | Preserved (turn-1 load) | 17,500–40,000 | Low | Manual |
| Naive 0-token raw-transcript vector RAG | 0 | 2,500–3,500 (noisy chunks) | Broken if dynamic/per-turn | 12,500–200,000+ | 300–1,800 MB (OOM risk) | 1–5 s |
| Converged Rust + SQLite FTS5 + MCP | 0 (telemetry) or ~50–250 (explicit MCP pin/handoff) | 350–600 (turn-1 fixed header) + 0–800 (tail tool search) | Preserved (turn-1 + tail append) | 1,750–4,250 | 8–15 MB | 5–15 ms |

#### 2. Two-Channel Capture (No Raw Transcript Scraping)
* **Channel A — 0-Token Deterministic Telemetry:** Live git metadata (branch, diff stat, recent commits), recurring build/test commands, touched files, and `(non-zero command error -> succeeding fix)` transitions filtered by error class/recurrence. Never indexes raw stdout >512 B or full file dumps.
* **Channel B — Explicit Lightweight Semantic Writes (MCP):** Shared `stdio` MCP tools `memory_handoff` (overwrites active branch purpose/WIP/next-steps slot) and `memory_pin` (records verified repo gotchas or operational habits), executed in-band by the active session while context is already loaded—no separate compaction pass.

#### 3. Three-Harness Integration Matrix (No `SessionEnd`-Only Dependency)
Verified against host configs, `agy` (`~/.gemini/config/hooks.json` (`L1–L16`)) has no `SessionEnd` or `UserPromptSubmit`, interactive Codex `/exit` does not emit `SessionEnd`, and `Ctrl+C`/crashes bypass exit hooks everywhere. Core logic stays behind a versioned `HookEventV1` boundary with three isolated thin adapters plus shared stdio MCP:

| Harness | Startup Injection Surface | Incremental Capture Surface | Shared On-Demand / Explicit Surface |
| --- | --- | --- | --- |
| **Claude Code** | `SessionStart` hook (fresh start only; skip/freeze on resume) | Per-turn `Stop` / `PreCompact` cursor checkpoint + next-start catch-up | `stdio` MCP (`memory_bootstrap`, `memory_search`, `memory_handoff`, `memory_pin`) |
| **Codex CLI** | Native startup hook where supported, or 1-line `AGENTS.md` `memory_bootstrap` call | Turn completion hook + next-start catch-up (does not depend on `/exit`) | Same `stdio` MCP server |
| **Antigravity CLI (`agy`)** | `PreInvocation` (`injectSteps`, Turn-1 once per `conversationId`) / plugin `SessionStart` | Per-turn `Stop` cursor checkpoint (camelCase payload) + next-start catch-up | Same `stdio` MCP server |

Short read-only subagent runs (`parent_session_id != null` or trivial turn count) are filtered out so they cannot overwrite active branch handoffs.

#### 4. Out-of-Tree Storage, Two-Tier Keying, Concurrency & Operational Safety
* **Zero repo footprint:** All DBs and logs live under `$XDG_DATA_HOME/<tool>/` (`0700` dir / `0600` files); zero files, symlinks, or `.gitignore` edits inside project directories.
* **Two-tier workspace identity:**
  * `repo-durable` (habits, gotchas): keyed by canonical `git rev-parse --git-common-dir` (shared across git worktrees and subdirectories; canonical `realpath` for non-git folders).
  * `branch-ephemeral` & `handoff-checkpoint`: keyed by `(workspace_id, branch_name)` so parallel worktrees never collide and merged/deleted branches auto-demote to the Cold Archive.
* **Folder-deletion lifecycle:** Central lightweight registry (`registry.sqlite`) maps `workspace_id` to `(canonical_root, git_common_dir, repo_fingerprint, dev_inode, last_seen_at, missing_since)`. Lazy bounded GC marks disappeared folders with `missing_since` and purges after a grace window (e.g., 7–14 days, protecting temporarily unmounted volumes), with `mem rebind` for moved folders and `mem gc --prune` for immediate cleanup.
* **Staleness witnesses:** At read time, check branch existence and whether `referenced_files` changed since `anchor_commit_sha`; auto-demote stale items to Cold Archive or tag `[UNVERIFIED / FILES CHANGED]` instead of asserting outdated rules.
* **Concurrency, upgrades & corruption recovery:** One SQLite DB per workspace (WAL + `busy_timeout=5000`); parse outside transactions; atomic `spool/` fallback on lock timeout; normalized append/upsert records keyed by content hash (no mutable singleton clobbering); `_schema_meta` (`schema_version`, `min_reader_version`, `min_writer_version`) with `flock`-guarded transactional migrations, automatic `.bak.v<N>` pre-migration copies, and forward-safe downgrade refusal; automatic quarantine (`memory.db.corrupt.<ts>`) on `SQLITE_CORRUPT`.
* **Observability, trust & security:** Mandatory pre-write secret redaction (`Bearer `, API keys, PEM blocks, `.env` assignments, `~/keys/` denylist matching `owner_hooks.py`); fail-open `exit 0` hooks with `<=150 ms` read ceiling; rotating `diag.jsonl` + injection audit log; inline `[mem:<id> scope:... branch:... age:...]` provenance tags stripped before re-ingest; fast CLI control plane (`doctor`, `show`, `trace --last`, `explain`, `list`, `note`, `pin`, `forget`, `rebind`, `gc`, `pause`).

### TRIZ Contradictions, Inventive Patterns & Ideal Final Result (IFR)

| Contradiction | Inventive Pattern(s) | Applied Transform | Secondary Trade-offs |
| --- | --- | --- | --- |
| Rich semantic capture vs. 0 extra LLM tokens & no local LLM daemon | **Extraction** + **Blessing in Disguise** + **Inversion** | Split capture into Channel A (0-token git state, recurring commands, `(error -> fix)` transitions) and Channel B (in-band explicit MCP `memory_handoff`/`memory_pin`). | Unlogged verbal rationale requires an explicit pin/handoff; `(error -> fix)` mining needs error-class/recurrence filtering. |
| Cross-agent inheritance (`claude`, `codex`, `agy`) vs. asymmetric hooks & crash loss | **Intermediary** + **Beforehand Cushioning** + **Preliminary Action** | Single Rust core + shared `stdio` MCP + 3 thin adapters; incremental per-turn cursor checkpointing + lazy next-start catch-up. | Thin adapter updates when CLIs change hook JSON fields; small bounded catch-up parse cost on next session start. |
| Retain while folder exists vs. startup token bloat & stale poisoning | **Segmentation** + **Self-Service** + **Dynamics** | 3-tier lifecycle: Folder Invariants (hot), Active Branch Capsule (hot, branch-swapped), Cold Searchable Archive (indefinite, 0 startup tokens); git/file witness auto-demotion. | Major file renames can demote still-valid notes to Cold Archive; strict startup cap keeps long-tail items search-only. |
| Local "RAG" vs. 16 GB RAM & bilingual ZH-TW+EN support | **Cheap Dispensables** + **Inversion** | Stateless ephemeral Rust CLI + session-scoped `stdio` MCP over SQLite WAL + FTS5 (`trigram` + BM25F); invert semantic synonym expansion onto the calling LLM via structured MCP query arguments. | LLM synonym expansion applies to on-demand pull queries, not static Turn-1 headers; minor tool-argument token overhead. |
| Automatic capture vs. noise & cross-vendor credential leakage | **Beforehand Cushioning** + **Staging/Recurrence** | Pre-write secret redaction + sentinel stripping; stage unverified observations in Cold Archive and promote to Hot Brief only on recurrence (>=2 sessions), verified `(error -> fix)`, commit backing, or explicit pin. | Promotion lag for newly observed unpinned habits; deterministic redactors occasionally mask harmless hashes. |

**Ideal Final Result (IFR):** A single static, zero-daemon, zero-Docker Rust binary over out-of-tree SQLite WAL/FTS5 (`trigram`) using 0 MB idle RAM, <15 MB transient RSS, and <15 ms startup, leaving zero files inside project folders, automatically injecting an `O(1)`-token (<=500 tokens), prompt-cache-safe, branch-accurate brief across Claude Code, Codex CLI, and Antigravity CLI (`agy`), capturing deterministic workspace telemetry at 0 tokens alongside explicit lightweight MCP `memory_handoff`/`memory_pin` writes, self-demoting stale entries via git/file witnesses, and removing deleted-folder stores cleanly after a safe grace window.

## Goals vs. Non-Goals

* **In-Scope Goals:**
  * Single static Rust binary (`rusqlite` bundled SQLite WAL + FTS5 `tokenize='trigram'` + BM25) serving both fast hooks and a shared `stdio` MCP server (`0 MB` idle RAM, `<15 MB` transient RSS, `<=150 ms` hook read ceiling).
  * Zero footprint inside project folders: no files, no symlinks, no `.gitignore` edits; all data stored under `$XDG_DATA_HOME/<tool>/` (`0700`/`0600`).
  * Exactly three target harnesses for v1: **Claude Code**, **Codex CLI**, and **Antigravity CLI (`agy`)**, isolated behind stateless `HookEventV1` adapters plus shared `stdio` MCP.
  * Two-channel capture: 0-token automatic deterministic telemetry (live git state, recurring commands, `(error -> fix)` pairs) + explicit lightweight MCP `memory_handoff` and `memory_pin` tools.
  * Prompt-cache-safe two-tier retrieval: fixed-budget Turn-1 bootstrap (`<=500 tokens`, fresh start only) + on-demand tail-appended MCP `memory_search` supporting Traditional Chinese + English + exact code tokens.
  * Two-tier workspace identity (`git-common-dir` for repo habits/gotchas; `(repo, branch)` for active branch handoff) + git/file witness staleness demotion + two-phase tombstone GC for deleted folders.
  * Operational safety & diagnostics: fail-open `exit 0` hooks, pre-write secret redaction, sentinel strip-on-ingest, unattended pipeline exemptions (`improve.sh`/`multi-agents`, `AGENT_MEM_DISABLED=1`), transactional schema migrations with pre-migration backup, corruption quarantine, and CLI diagnostics (`doctor`, `show`, `trace --last`, `explain`, `forget`, `rebind`, `gc`).
  * Decommission Hindsight server and hooks across the 3 harnesses, and disable/remove `qdrant` from `docker-compose.yml` after verifying `n8n` does not use it.
* **Out-of-Scope Non-Goals:**
  * Local neural embedding models (`ort`/`fastembed-rs`/`candle`), local LLM servers, Docker containers, or local fine-tuning / weight training.
  * Cloud API calls for summarization, compaction, or embeddings.
  * Supporting standalone **Gemini CLI** (`~/.gemini/settings.json`) in v1.
  * Building a legacy **Redis session importer** (Redis memory exists only on a separate work machine, not on this workstation).
  * Replacing static global personal instruction files (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`) for cross-project preferences.
  * Creating any files, directories, or symlinks inside project repositories, or modifying `.gitignore`.
  * Storing unredacted raw transcripts or raw stdout blobs (>512 B) in the active index.

## Alternatives Weighed

1. **Manual Redis session save/load (Status Quo 1)** — *Rejected by author*: burns LLM tokens on compaction and reload, requires manual commands, and is not present on this workstation (work computer only).
2. **Hindsight (Status Quo 2)** — *Rejected by author*: requires Docker and a local LLM server, overloading a 16 GB RAM host already running Docker and Ollama.
3. **Local model fine-tuning / weight training ("本地訓練")** — *Rejected (technical infeasibility)*: impossible within 16 GB RAM on an interactive host, and cloud models used by Claude Code, Codex, and `agy` cannot load local fine-tuned weights.
4. **In-project storage (`.agent-memory/` or `.git/agent-memory/`)** — *Rejected by author*: violates strict zero-repo-footprint requirement (no files inside project folders, no `.gitignore` edits) and risks `git clean -fdx` / Docker build context leaks.
5. **Central storage with in-folder symbolic links** — *Rejected after critique*: `rm -rf <folder>` deletes only the symlink and leaves orphaned central data, still places a tracked/ignored entry in the repo, and breaks on Docker bind mounts and directory moves. Replaced by direct out-of-tree canonical path / `git-common-dir` hash mapping + two-phase tombstone GC.
6. **Local neural embedding RAG (`ort`/`fastembed-rs`/`candle`)** — *Rejected by author after Goldfish review*: 150–600 MB RSS (English) or 1.5–3+ GB RSS (Traditional Chinese + English), 0.5–5 s cold start or resident daemon, OOM risk on 16 GB RAM, and inferior precision on exact code tokens compared to SQLite FTS5 `trigram` + BM25.
7. **`SessionEnd`-only hook capture** — *Rejected (technical infeasibility)*: `agy` has no `SessionEnd`, interactive Codex `/exit` does not emit `SessionEnd`, and `Ctrl+C`/crashes skip it everywhere. Replaced by incremental per-turn checkpoints + next-session catch-up + explicit MCP `memory_handoff`/`memory_pin`.
8. **Python stdlib CLI reusing `~/multi-agents/orchestrator/core/brain.py`** — *Rejected by author*: although Python aligns with [auto-improve/notes/_owner.rules.md](../../auto-improve/notes/_owner.rules.md#L6), the author explicitly selected a lean static Rust binary for a single zero-runtime executable immune to nvm/Node/venv PATH drift across hook shells.
9. **Consolidating existing host plugins (`context-mode` + `TokenEconomizer` + `ecc_ecc-memory`) or adopting off-the-shelf binaries (`akitaonrails/ai-memory`, `SAME`)** — *Rejected by author for primary architecture*: author prefers one unified Rust store across Claude Code, Codex, and `agy` enforcing strict zero-repo-footprint constraints; coexistence with remaining installed plugins will be coordinated during rollout.
10. **Supporting Gemini CLI (`~/.gemini/settings.json`) alongside `agy`** — *Rejected by author for v1*: author targets Antigravity CLI (`agy`) only, eliminating a fourth hook/transcript adapter.
11. **Legacy Redis session importer** — *Rejected by author*: Redis session store is on a separate company machine, not this workstation; v1 uses clean cold-start cutover with shadow-mode validation.

## Key Decisions & Staging for Next Steps

### Resolved Decisions (Locked)

1. **Implementation Language & Runtime:** Lean static **Rust** binary (`rusqlite` bundled SQLite, no ONNX/ML runtime), explicitly accepted as an exception to `_owner.rules.md#L6` for zero-runtime portability across hook shells; cap Cargo compile parallelism on the 16 GB host.
2. **v1 Retrieval Engine:** **SQLite WAL + FTS5 (`tokenize='trigram'`) + BM25 + live git state** (0 MB idle RAM, <15 MB transient RSS, bilingual Traditional Chinese + English + exact code tokens).
3. **Capture Model:** **0-token automatic deterministic telemetry** (git state, recurring commands, `(error -> fix)` pairs) **+ lightweight explicit `stdio` MCP (`memory_handoff`, `memory_pin`)**; no unvetted raw transcript scraping.
4. **Target Harnesses (v1):** **Claude Code**, **Codex CLI**, and **Antigravity CLI (`agy`)** only (Gemini CLI excluded).
5. **Storage & Decommission:** Strict **zero project-folder footprint** (out-of-tree XDG store + two-tier `git-common-dir`/`branch` keying + two-phase tombstone GC); **retire Hindsight** across all 3 harnesses and **disable/remove unused Qdrant**; **no Redis migration**.

### Staging Items to Carry Directly Into `/egm:egm-draft`

1. **Verify live installed hook/MCP schemas** across current local versions of Claude Code, Codex CLI (noting Codex `/hooks` trust re-approval and `owner_hooks.py` `rule_self_protect`), and `agy` (`PreInvocation`/`Stop` + `injectSteps`) before freezing the 3 adapter specs.
2. **Confirm coexistence policy for remaining installed interactive hooks** (`context-mode`, `TokenEconomizer`, `ecc_ecc-memory`) so rollout does not stack duplicate startup injections.
3. **Pre-retirement check for `qdrant`**: confirm no active `n8n` workflow queries `qdrant` before disabling/removing it from [docker-compose.yml](../../docker-compose.yml#L14-L21).
4. **Freeze exact v1 contracts in Tech Design:** SQLite tables + `_schema_meta` migration rules, MCP tool JSON schemas (`memory_bootstrap`, `memory_search`, `memory_handoff`, `memory_pin`), pre-write secret redaction patterns, sentinel tags, `CARGO_BUILD_JOBS` build profile, and 3-phase rollout (Shadow Capture -> Pilot Repo -> Global Cutover + Hindsight Retirement).
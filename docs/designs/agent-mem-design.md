# Local Rust Per-Folder Cross-Agent Memory Tool

*   **Author:** Evan (Hua Chen) Lin
*   **Status:** Proposed
*   **Date:** 2026-12-20

--------------------------------------------------------------------------------

## Overview

This document specifies a local-only, single-binary Rust memory tool hosted in a standalone repository (`~/session-memory/`, public GitHub repo `https://github.com/adombciha/session-memory`) and compiled to `~/.local/bin/session-memory` (`<=10 MiB`). It gives **Claude Code**, **Codex CLI**, and **Antigravity CLI (`agy`)** shared per-folder and per-branch continuity on a 16 GB RAM workstation running WSL2, Docker, and Ollama.

To replace manual Redis session save/load and Docker-backed Hindsight, `session-memory` combines live git snapshots with explicit in-band writes over the Model Context Protocol (`MCP`, via `stdio`) and an operator CLI. All state is stored outside project repositories under the XDG Base Directory path `$XDG_DATA_HOME/session-memory/` (default `~/.local/share/session-memory/`) using bundled SQLite with Write-Ahead Logging (`WAL`), Full-Text Search 5 (`FTS5`) `trigram` tokenization, negated `bm25()` ranking, and a `<3`-character SQL `instr()` fallback for short Traditional Chinese terms and CLI flags. Retrieval runs in two prompt-cache-safe tiers: a Turn-1 bootstrap capped at `<=500` tokens on fresh sessions only, and on-demand tail-appended MCP search capped at `<=800` tokens. There is `0 MiB` daemon RAM when no agent session is open (`~3–15 MiB` transient RSS per CLI/hook call or active `stdio` MCP child process), zero Docker containers, zero neural embedding runtime, and zero files or `.gitignore` changes inside project folders.

## The Problem

A developer switching sessions and coding agents (**Claude Code**, **Codex CLI**, and **Antigravity CLI `agy`**) inside the same project repeatedly loses three forms of working context: folder-specific operational habits (build/test commands, environment quirks), what the active git branch is trying to accomplish, and project gotchas learned during prior debugging. Re-teaching this context on every new session wastes developer time and input tokens.

Both prior workarounds fail under real workstation constraints:

1. **Manual Redis session save/load (prior workflow on another machine):** Requires manual save and load steps across every session boundary, triggers conversation compaction on save (2,000–5,000 tokens), and injects bulky history on load (1,500–3,000 tokens).
2. **Hindsight (currently installed on this host):** Runs a local memory server backed by Docker and a local LLM (API configured at `http://127.0.0.1:8888` in `~/.hindsight/coding-agent.json:3`). On a 16 GB RAM workstation already running WSL2, Docker (`n8n` workflow automation and `qdrant` vector database), and Ollama, this stack adds substantial memory pressure and swap activity.

Naive alternatives also fail under scrutiny:

*   **Local neural embedding RAG (`ort`/`fastembed-rs`/`candle`):** Small English models consume 150–600 MiB RSS per invocation, while bilingual models covering Traditional Chinese and English (`BGE-M3` / `multilingual-e5`) consume 1.5–3+ GiB RSS and add multi-second cold starts or require a resident daemon, recreating Hindsight's memory pressure and risking Linux OOM kills.
*   **Unfiltered zero-LLM-token raw transcript dumping and per-turn RAG injection:** Raw coding transcripts are dominated by dead ends, compiler output, and superseded hypotheses. Injecting dynamic chunks on every turn breaks provider prefix prompt caching (75%–90% discount), consuming more total tokens than manual Redis save/load.
*   **`SessionEnd`-only hooks and in-project storage:** `agy` does not expose `SessionEnd`, interactive Codex `/exit` does not emit `SessionEnd`, and abnormal exits (`Ctrl+C`, closed terminals) skip exit hooks across all harnesses. Storing database files or symlinks inside project folders breaks zero-repo-footprint hygiene and risks `git status` noise or accidental commits.

## Goals

*   **Low resource footprint on 16 GB RAM:** `0 MiB` daemon RAM when no agent session is open (`~3–15 MiB` transient RSS per CLI/hook call or active `stdio` MCP child process), `<=15 MiB` (`<=15360 KiB`) peak transient RSS per invocation, and `<=150 ms` p95 startup read-hook latency (`5–15 ms` typical).
*   **Prompt-cache-safe token budget vs. manual Redis:** Cap Turn-1 startup bootstrap at `<=500` tokens (CJK-aware estimator) on fresh sessions only, **skipping** `--resume`/`--continue`/`clear`/`compact` across all three harnesses. Reconciled 5-session workflow estimate: fixed Turn-1 overhead is `<=500` tokens bootstrap plus `~400–600` tokens for the 4 MCP tool schemas (`~4,500–5,500` tokens total across 5 sessions), plus variable on-demand tail searches (`<=800` tokens each; 0–3 searches = `0–2,400` tokens), yielding `~4,500–7,900` tokens total compared with `17,500–40,000` tokens for manual Redis save/load.
*   **Cross-agent continuity in v0.1.0 across three harnesses:** Share one local store across **Claude Code**, **Codex CLI**, and **Antigravity CLI (`agy`)** via live git state, explicit in-band MCP writes (`memory_handoff`, `memory_pin`), and operator CLI commands (`note`, `pin`, `forget`). Automated transcript parsing and `(error -> fix)` mining are deferred to v0.2 (see `## Future Improvements`).
*   **Zero project-directory footprint:** Never create files, directories, symlinks, or `.gitignore` entries inside any project folder; store all databases and logs out-of-tree under `$XDG_DATA_HOME/session-memory/` (default `~/.local/share/session-memory/`, `0700` dir / `0600` files).
*   **Worktree-aware scoping and deleted-folder cleanup:** Share `repo_durable` habits and gotchas across subdirectories and linked git worktrees via canonical `--git-common-dir`, isolate active branch handoffs per `(workspace_id, branch_name)`, demote deleted/merged branch state to `cold` during `Stop`/`gc`, and purge deleted-folder stores via two-phase tombstone garbage collection (`GC`) after a 14-day grace window.
*   **Bilingual and code-accurate local search:** Support Traditional Chinese, English, file paths, CLI flags, and error signatures natively via bundled SQLite `WAL` + `FTS5` (`tokenize='trigram'`) + negated `-bm25()` scoring, plus parameterized SQL `instr()` fallback for `<3`-character tokens (2-character Traditional Chinese terms such as `快取`, `權限`, `測試`, `金鑰`, `分支`, and short flags such as `-q`, `ci`, `pr`).
*   **Operational safety, trust, and observability:** Enforce fail-open `exit 0` hooks (catching unwinding Rust panics), mandatory pre-write secret redaction and unbalanced delimiter escaping, portable `SESSION_MEMORY_DISABLED=1` and `config.json` `ignore_paths` exemptions for unattended pipelines (`auto-improve` automated PR script and `multi-agents` local orchestrator), and fast operator inspection/curation CLI (`show`, `trace`, `search`, `note`, `pin`, `forget`, `doctor`, `gc`, `pause`, `hooks print`).
*   **Reclaim host RAM via decommission:** Retire Hindsight server, hooks, and MCP entries across all three harnesses, and remove `qdrant` from `docker-compose.yml` once confirmed unused by `n8n`.

## Non-Goals

*   **No local neural embeddings, local LLM daemons, or model training:** ONNX/Candle embedding runtimes (`ort`, `fastembed-rs`), Ollama calls inside hooks, Docker containers, and local fine-tuning/LoRA are excluded.
*   **No external or cloud API calls:** Memory processing, indexing, and storage remain local to the workstation.
*   **No standalone Gemini CLI adapter in v0.1.0:** Support targets Antigravity CLI (`agy`) only; standalone Gemini CLI (`~/.gemini/settings.json`) is out of scope.
*   **No legacy Redis importer:** Redis session memory exists only on a separate company machine, not on this workstation; v0.1.0 starts clean with shadow-mode validation.
*   **No replacement for global personal instruction files:** Cross-project preferences stay in static `CLAUDE.md`, `AGENTS.md`, and `GEMINI.md` files rather than being duplicated into per-folder databases.
*   **No in-repo files or symlinks:** Project working trees and `.gitignore` files remain untouched.
*   **No raw transcript parsing or large stdout indexing in v0.1.0:** Unredacted raw conversation transcripts and diagnostic snippets exceeding 512 bytes are never stored.

## Open Questions

*   **Question 1 (`qdrant` Usage in `n8n`):** Before removing the `qdrant` service from `docker-compose.yml` in Phase 0, verify inside the live `n8n` instance that no active workflow references `http://qdrant:6333`, `127.0.0.1:6333`, `localhost:6333`, or `host.docker.internal:6333`.

## Critical User Journeys (CUJs)

### CUJ 1: Cross-Agent Branch Handoff Without Manual Compact or Reload

*   **Given**: The developer is working on branch `feat/auth-retry` in Claude Code and saves a concise branch handoff via MCP `memory_handoff` (and optionally saves a repo gotcha via `memory_pin`).
*   **When**: The developer closes Claude Code (or hits `Ctrl+C` / switches terminals) and opens a fresh session in Antigravity CLI (`agy`) or Codex CLI inside the same repository.
*   **Then**: On Turn 1 only, the harness receives a `<=500`-token bootstrap block containing live git state, the `feat/auth-retry` handoff card, and active repo habits/gotchas—tagged with inline `[mem:<id>]` provenance—in `<=150 ms` with `<=15 MiB` transient RSS, zero manual save/load commands, and zero context injection on turns 2..N.

### CUJ 2: Zero-LLM-Token Curation and Bilingual On-Demand Recall

*   **Given**: The developer or agent records Traditional Chinese and English operational habits or gotchas via CLI `session-memory note` / `session-memory pin` or MCP `memory_pin`.
*   **When**: A new session in Claude Code, Codex CLI, or `agy` invokes MCP `memory_search` with 2-character Traditional Chinese terms (e.g. `快取`, `權限`), English keywords, file paths, or error tokens.
*   **Then**: `session-memory` runs a stateless SQLite `FTS5` (`trigram`) query merged with `<3`-character parameterized SQL `instr()` fallback in `<15 ms`, returning ranked matches as tail-appended tool output while scrubbing any sensitive tokens or `.env` values before persistence.

### CUJ 3: Multi-Worktree Sharing and Automatic Stale-Branch Demotion

*   **Given**: The developer opens two linked git worktrees of the same repository on branches `feat/a` and `feat/b`, and later merges and deletes `feat/a`.
*   **When**: Agents run concurrently in both worktrees and later run a `Stop` hook or `session-memory gc` on `main`.
*   **Then**: Both worktrees share `repo_durable` habits and gotchas via canonical `--git-common-dir`, keep `feat/a` and `feat/b` branch handoffs isolated under `WAL` + `BEGIN IMMEDIATE`, automatically demote `feat/a`'s handoff to `cold` once `feat/a` no longer appears in `git for-each-ref`, and tag gotchas referencing changed files with `[UNVERIFIED / FILES CHANGED]` (or `[UNVERIFIED / ANCHOR MISSING]` if `anchor_commit` is missing).

### CUJ 4: Zero Repo Footprint, Folder Deletion Cleanup, and Unattended Pipeline Exemption

*   **Given**: A project repository tracked out-of-tree under `$XDG_DATA_HOME/session-memory/` alongside unattended `auto-improve` and `multi-agents` runs operating in ephemeral worktrees under `~/.cache/auto-improve/wt-*`.
*   **When**: Unattended pipelines run continuously, or the developer deletes a linked worktree, or deletes a scratch project directory with `rm -rf`.
*   **Then**: Project directories contain zero tool files, symlinks, or `.gitignore` changes; unattended runs bypass all hooks and MCP I/O via `SESSION_MEMORY_DISABLED=1` and `config.json` `ignore_paths`; deleting a linked worktree does not tombstone the shared repo (because `registry.sqlite` stores `main_root` derived from `--git-common-dir`'s parent); and a deleted project's store is stamped `missing_since` during lazy GC and purged after 14 days (or immediately via `session-memory gc --prune`).

### CUJ 5: Transparent Debugging, Surgical Removal, and Fail-Open Reliability

*   **Given**: An agent produces an unexpected suggestion during a session, or concurrent sessions hit a transient lock timeout or a simulated corrupted database file.
*   **When**: The developer runs `session-memory trace --last` / `session-memory show` and removes an outdated item via `session-memory forget <id>`, or when a hook encounters `SQLITE_BUSY` or `SQLITE_CORRUPT`.
*   **Then**: The developer sees the exact injected record IDs, match scores, token estimate, and source harness; deleting the item takes effect immediately; delimiter escaping prevents previously injected text from escaping or self-amplifying; and any internal hook error logs one diagnostic JSONL entry, quarantines corrupt DBs (keeping up to 3 `.corrupt.*` snapshots), and exits `0` without blocking the agent session.

## Technical Plan (Architecture)

### 1. System Topology & Component Boundaries

The standalone Rust repository lives at `~/session-memory/` (`https://github.com/adombciha/session-memory`) and builds into a single binary installed at `~/.local/bin/session-memory` (`<=10 MiB`, built on the 16 GB host with `CARGO_BUILD_JOBS=2`). It has **no background daemon**, **no Docker container**, and **no ML/ONNX runtime**. Every invocation runs either as a short-lived CLI/hook command (`<=15 MiB` transient RSS, exits to `0 MiB`) or as a session-scoped `stdio` MCP child process spawned directly by the active harness.

```text
+--------------------+   +--------------------+   +------------------------+
|    Claude Code     |   |     Codex CLI      |   |  Antigravity CLI (agy) |
| SessionStart/Stop  |   | SessionStart/Stop  |   |  PreInvocation / Stop  |
|   + stdio MCP      |   |   + stdio MCP      |   |      + stdio MCP       |
+---------+----------+   +---------+----------+   +-----------+------------+
          |                        |                          |
          v                        v                          v
+--------------------------------------------------------------------------+
|  ~/.local/bin/session-memory  (Single Rust Binary, Zero Daemon)               |
|                                                                          |
|  [Harness Adapters]           [stdio MCP Server]      [Operator CLI]     |
|  claude | codex | agy         memory_bootstrap        show / trace / gc  |
|    -> HookEventV1             memory_search           search / note      |
|                               memory_handoff          pin / forget       |
|                               memory_pin              doctor / pause     |
|                                                       hooks print        |
|               \                      |                      /            |
|                v                     v                     v             |
|  [Exemption Gate] ----------> [Workspace & Git Resolver]                 |
|    (SESSION_MEMORY_DISABLED,         (canonical path, --git-common-dir,       |
|     paused, config.json          main_root, detached HEAD, batched git,  |
|     ignore_paths/pilot_paths)    for-each-ref in Stop/gc only)           |
|                                                 |                        |
|                                                 v                        |
|  [Pre-Write Hygiene Gate] <------------> [Two-Tier Query & Renderer]     |
|    (delimiter escaping,                  (CJK-aware <=500 tok bootstrap, |
|     owner_hooks secret regex,             FTS5 trigram + <3-char instr() |
|     sensitive paths, 512 B cap)           -bm25() ranking & witnesses)   |
|                 |                               |                        |
|                 v                               v                        |
|  [Storage Engine: bundled rusqlite WAL + FTS5 + PRAGMA user_version = 1] |
+-----------------------------+-----------------------------+--------------+
                              |                             |
                              v                             v
      ~/.local/share/session-memory/config.json         ~/.local/share/session-memory/
      ~/.local/share/session-memory/registry.sqlite       workspaces/<ws_id>/
      ~/.local/share/session-memory/diag.jsonl              └── memory.db (WAL)
      $XDG_RUNTIME_DIR/session-memory/seeded/
```

**Coexistence Boundary (Two-Phase Transition):** Existing workstation plugins remain visible across Phase 0–2: `context-mode` (sandbox execution and session continuity plugin), `TokenEconomizer` (tool-output compression and startup `envfacts` plugin), and `ecc_ecc-memory` / `ECC` (Everything Claude Code plugin suite). **Phase 0** retires Hindsight (server, hooks, and MCP entries across all three harnesses) and unused `qdrant`, while keeping those three plugins enabled in parallel during **Phase 1A** (Shadow Capture: `SESSION_MEMORY_INJECT=0` capture-only mode) and **Phase 1B** (Pilot -> Global, 7 days). **Phase 2** inspects combined Turn-1 token counts from harness session usage logs; if combined Turn-1 overhead exceeds `700` tokens, redundant startup memory hooks are disabled while keeping non-memory features (sandbox execution and output compression).

### 2. Out-of-Tree Storage Layout, Config & Workspace Lifecycle

All persistent state resides under `$XDG_DATA_HOME/session-memory/` (default `~/.local/share/session-memory/`), with `0700` directory permissions and `0600` file permissions. Ephemeral turn-2+ short-circuit markers live under `$XDG_RUNTIME_DIR/session-memory/seeded/` (fallback `/tmp/session-memory-<uid>/seeded/`, `0700`). Zero files, symlinks, or `.gitignore` changes are written inside project directories.

```text
~/.local/share/session-memory/                 (0700)
├── config.json                           (0600, JSON: ignore_paths, pilot_paths, gc_grace_days)
├── registry.sqlite                       (0600, WAL: workspaces & meta tables)
├── diag.jsonl                            (0600, active log + diag.jsonl.1 backup, 5 MiB max each)
├── paused                                (optional global pause marker file)
└── workspaces/
    └── <workspace_id>/                   (0700, first 8 bytes of sha256(scope_root) as 16 hex chars)
        └── memory.db                     (0600, SQLite WAL + FTS5 trigram)

$XDG_RUNTIME_DIR/session-memory/seeded/        (0700, fallback /tmp/session-memory-<uid>/seeded/)
└── <harness>-<session_id>                (0-byte marker file for turn-2+ stat() short-circuit)
```

**`config.json` Schema (parsed with `serde_json`, no TOML crate):**

```json
{
  "ignore_paths": ["*/.cache/auto-improve/*", "*/.ai-company/*"],
  "pilot_paths": [],
  "gc_grace_days": 14
}
```

#### Workspace Identity & Batched Git Resolution

1. Canonicalize `cwd` via `std::fs::canonicalize`. Stateless hooks do not pin `cwd` across turns because canonical `--git-common-dir` already unifies all subdirectories and linked worktrees of a repository.
2. Run bounded git subprocesses (`GIT_TIMEOUT_MS = 20`, enforced via `Child::try_wait` polling loop) with `-c core.fsmonitor=false --no-optional-locks` to avoid lock contention and fsmonitor stalls:
   *   `git -c core.fsmonitor=false rev-parse --git-common-dir --abbrev-ref HEAD --short HEAD`
   *   `git -c core.fsmonitor=false --no-optional-locks status --porcelain=v2 --branch` (Turn 1 / `show` only)
   *   `git -c core.fsmonitor=false log -3 --format=%s` (Turn 1 / `show` only)
   *   `git -c core.fsmonitor=false for-each-ref --format=%(refname:short) refs/heads` (`Stop` hook and `session-memory gc` only; never on Turn 1)
3. **Inside a git repository:** Resolve `--git-common-dir` to an absolute canonical path. `workspace_id` is the first 8 bytes of `sha256(canonical_git_common_dir)` rendered as 16 lowercase hex characters. `main_root` is the parent directory of `canonical_git_common_dir` (e.g. `/path/to/repo` from `/path/to/repo/.git`), so deleting a linked worktree never tombstones the active repository.
4. **Detached `HEAD`:** When `--abbrev-ref HEAD` returns `"HEAD"`, set `branch = format!("detached@{}", short_sha)` and skip `handoff_checkpoint` reads and writes so unrelated detached checkouts do not share branch handoffs.
5. **Outside git (plain directory):** Hash canonical `cwd` directly for `workspace_id`, set `main_root = canonical_cwd`, and set `branch = "_default"`.
6. Scope records inside `memory.db`:
   *   `repo_durable`: Habits and gotchas shared across all subdirectories and linked worktrees.
   *   `branch_ephemeral` and `handoff_checkpoint`: Scoped to `(workspace_id, branch_name)` so concurrent linked worktrees never overwrite each other's active task state.

#### Two-Phase Tombstone Folder GC

*   Runs only during `Stop` hooks (throttled to at most once per 24 hours via `registry.sqlite` `meta.last_gc_at`, capped at `<=100 stat()` calls) or manually via `session-memory gc [--dry-run|--prune]`.
*   **Phase 1 (Tombstone):** If `main_root` returns `ENOENT`, set `missing_since = now`. If the folder reappears before purge, clear `missing_since`.
*   **Phase 2 (Purge):** Once `now - missing_since >= gc_grace_days * 86400` (default 14 days) or `--prune` is passed, remove `workspaces/<workspace_id>/` and delete the row from `workspaces`.

### 3. SQLite Data Model, Concurrency & Recovery

Every SQLite connection sets these PRAGMAs immediately on open:

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 50;   -- Turn-1 startup read hooks (150 on Stop hooks and MCP writes)
PRAGMA mmap_size = 0;
```

Schema versioning uses SQLite's built-in `PRAGMA user_version = 1`.

#### `memory.db` Schema (4 Tables + Exact FTS5 Sync Triggers)

```sql
CREATE TABLE memories (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scope            TEXT NOT NULL CHECK(scope IN ('repo_durable','branch_ephemeral','handoff_checkpoint')),
    kind             TEXT NOT NULL CHECK(kind IN ('habit','gotcha','branch_state','note')),
    branch           TEXT NOT NULL DEFAULT '',
    content          TEXT NOT NULL,
    content_hash     TEXT NOT NULL, -- lowercase hex sha256 of trimmed, redacted content
    status           TEXT NOT NULL CHECK(status IN ('active','cold')),
    origin           TEXT NOT NULL CHECK(origin IN ('mcp_handoff','mcp_pin','cli_note')),
    source_harness   TEXT NOT NULL,
    source_session   TEXT,
    anchor_commit    TEXT,
    referenced_files TEXT NOT NULL DEFAULT '[]', -- JSON array of repo-relative paths
    seen_count       INTEGER NOT NULL DEFAULT 1,
    pinned           INTEGER NOT NULL DEFAULT 0, -- 1 reserved for human CLI only
    created_at       INTEGER NOT NULL,
    updated_at       INTEGER NOT NULL,
    last_verified_at INTEGER NOT NULL,
    UNIQUE(scope, branch, kind, content_hash)
);

CREATE VIRTUAL TABLE memories_fts USING fts5(
    content,
    referenced_files,
    content='memories',
    content_rowid='id',
    tokenize='trigram'
);

CREATE TRIGGER memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, referenced_files)
    VALUES (new.id, new.content, new.referenced_files);
END;

CREATE TRIGGER memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, referenced_files)
    VALUES ('delete', old.id, old.content, old.referenced_files);
END;

CREATE TRIGGER memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, referenced_files)
    VALUES ('delete', old.id, old.content, old.referenced_files);
    INSERT INTO memories_fts(rowid, content, referenced_files)
    VALUES (new.id, new.content, new.referenced_files);
END;

CREATE TABLE session_cursors (
    harness      TEXT NOT NULL,
    session_id   TEXT NOT NULL,
    seeded       INTEGER NOT NULL DEFAULT 0,
    last_seen_at INTEGER NOT NULL,
    PRIMARY KEY (harness, session_id)
);

CREATE TABLE injections (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         INTEGER NOT NULL,
    harness    TEXT NOT NULL,
    session_id TEXT NOT NULL,
    branch     TEXT NOT NULL DEFAULT '',
    trigger    TEXT NOT NULL CHECK(trigger IN ('bootstrap','mcp_search')),
    record_ids TEXT NOT NULL, -- JSON array of integer IDs
    scores     TEXT NOT NULL, -- JSON array of floats
    est_tokens INTEGER NOT NULL,
    latency_ms INTEGER NOT NULL
); -- pruned to latest 500 rows
```

#### `registry.sqlite` Schema (`PRAGMA user_version = 1`)

```sql
CREATE TABLE workspaces (
    workspace_id  TEXT PRIMARY KEY,
    main_root     TEXT NOT NULL,
    last_seen_at  INTEGER NOT NULL,
    missing_since INTEGER
);

CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL -- e.g. 'last_gc_at'
);
```

#### Concurrency, Checkpoints & Recovery Contracts

*   **Short `BEGIN IMMEDIATE` transactions:** Git calls, hashing, and secret redaction happen outside SQLite transactions. On `SQLITE_BUSY` after `busy_timeout`, hooks log a diagnostic line and fail open (`exit 0`); MCP writes return `isError: true`.
*   **Normalized upserts:** Concurrent writes upsert keyed by `(scope, branch, kind, content_hash)`, incrementing `seen_count` and updating `updated_at`. For `handoff_checkpoint`, a new handoff marks the prior `active` handoff on the same branch as `cold` and inserts/updates the new row inside one transaction.
*   **WAL checkpoints:** `Stop` hooks run `PRAGMA wal_checkpoint(PASSIVE)` when the `-wal` file exceeds `1 MiB` (`1_048_576` bytes); `session-memory gc` and `session-memory doctor` run `PRAGMA wal_checkpoint(TRUNCATE)`.
*   **Corruption quarantine & disk cap:** On `SQLITE_CORRUPT`/`SQLITE_NOTADB`, atomically rename `memory.db` (plus `-wal` and `-shm`) to `memory.db.corrupt.<ts>`, keep at most the `3` newest `.corrupt.*` snapshots (`MAX_CORRUPT_SNAPSHOTS = 3`), log a critical event, and initialize a fresh DB. Each workspace enforces a `25 MiB` (`26_214_400` bytes) soft cap by FIFO-evicting unpinned `cold` rows.

### 4. Capture Channels, Exemption Gate, Pre-Write Hygiene & Staleness Witnesses

#### v0.1.0 Capture Scope

*   **Live git snapshot (zero LLM tokens):** Read on demand during Turn 1 and `session-memory show` (branch, short `HEAD` SHA, dirty count and top paths, last 3 commit subjects). Never duplicated as stale DB rows.
*   **Explicit semantic writes (`stdio` MCP):**
    *   `memory_handoff`: Replaces the active `handoff_checkpoint / branch_state` card for the current branch (`MAX_HANDOFF_CHARS = 1200`, measured as the sum of trimmed `goal`, `completed`, `blockers`, and `next_steps` chars, excluding `referenced_files` which is capped at `<=20` paths / `<=256` chars each; serialized in `memories.content` as canonical JSON `{"goal","completed","blockers","next_steps"}`; `pinned = 0`). Over-limit calls return `isError: true`.
    *   `memory_pin`: Inserts/upserts an active `habit`, `gotcha`, or `note` (`MAX_PIN_CHARS = 800` on trimmed `content`; over-limit calls return `isError: true`), anchored to current `HEAD` SHA, with **`pinned = 0`** and `origin = 'mcp_pin'`. Setting `pinned = 1` is reserved strictly for human CLI commands (`session-memory pin <id>` and `session-memory note --pin`).
*   **Operator CLI:** `session-memory note`, `session-memory pin`, and `session-memory forget` write directly with `origin = 'cli_note'`.
*   *Deferred to v0.2:* Transcript-based JSONL parsing (`claude`, `codex`, `agy`), `command_observations`, 5-turn `(error -> fix)` mining, catch-up sweeps, prompt rolling capsules, and Claude `PreCompact` (see `## Future Improvements`).

#### Portable Exemption & Kill-Switch Gate

Two separate functions govern disabling vs. Phase 1A Shadow Capture (zero hardcoded host-specific paths or personal environment variable names):

*   **`is_exempt(cwd, env, cfg)`** — evaluated at the top of **both** `session-memory hook` and `session-memory mcp` (all 4 tools):
    1. `SESSION_MEMORY_DISABLED=1`.
    2. `<data_dir>/paused` marker file exists.
    3. Canonical `cwd` matches any glob in `config.json` `ignore_paths`. Globs compile to anchored regexes via `regex = "1"` (`*` → `.*`, `?` → `.`, regex metacharacters escaped, anchored `^...$`), so patterns such as `"*/.cache/auto-improve/*"` match nested worktree paths.
    *   When `is_exempt` is true: `hook` exits `0` with empty stdout (or `{}` on `agy` `PreInvocation`); inside `mcp`, write tools return `isError: true` (`"session-memory disabled"`) and read tools return empty advisory text with zero SQLite or git I/O.
*   **`should_inject_turn1(cwd, env, cfg)`** — evaluated only for Turn-1 hook injection (never blocks `Stop` maintenance or MCP writes):
    1. `SESSION_MEMORY_INJECT != "0"` (setting `SESSION_MEMORY_INJECT=0` enables Phase 1A capture-only Shadow Mode).
    2. `config.json` `pilot_paths` is empty OR canonical `cwd` matches at least one `pilot_paths` glob (same regex compiler as `ignore_paths`).
    *   Explicit MCP `memory_bootstrap` checks `is_exempt` only (not `SESSION_MEMORY_INJECT=0` or `pilot_paths`), logs an `injections` row (`trigger = 'bootstrap'`), and does not mutate `session_cursors.seeded`.

#### Pre-Write Hygiene Gate (Canonical Single Definition)

All records (MCP, CLI) and diagnostic snippets (`diag.jsonl`) pass through this gate before persistence, and rendered outputs re-apply delimiter escaping:

1. **Delimiter & sentinel escaping (all writes and renders):** Strip or escape all case-insensitive occurrences of `<session-memory-context`, `</session-memory-context>`, and `[mem:` — including unbalanced fragments — so stored text cannot break out of `<session-memory-context>` or self-amplify.
2. **Deterministic secret redaction mirroring `~/.config/owner-hooks/owner_hooks.py` (`L164–L166`):**
   *   `SECRET_ASSIGN`: `(?i)(api[_-]?key|_API_KEY|secret|access[_-]?token)\W{0,4}[:=]\s*\\?["']?[A-Za-z0-9_\-.]{16,}`
   *   `SECRET_SHAPE`: `\b(?:sk-[\w-]{20,}|gh[pousr]_\w{30,}|AKIA[0-9A-Z]{16}|AIza[\w-]{35}|AQ\.[\w-]{20,})`
   *   Sensitive path drop (mirroring `KEYS_READ` plus file guard): drop any snippet or `referenced_files` entry referencing `~/keys/`, `~/.ssh/`, `*.pem`, or `.env` / `.env.*` **except** `.env.example`, `.env.sample`, and `.env.template`.
   *   **Additions beyond `owner_hooks.py`:** `(?i)Bearer\s+\S+` and PEM private-key blocks (`-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----`).
3. **UTF-8-safe truncation & limits:** Truncate diagnostic snippets on UTF-8 char boundaries to `MAX_SNIPPET_BYTES = 512`, and truncate Tier-1 rendered handoffs on UTF-8 char boundaries to fit the bootstrap budget (`<=220` tokens). Explicit MCP write calls enforce `MAX_HANDOFF_CHARS = 1200` and `MAX_PIN_CHARS = 800` by rejecting over-limit input with `isError: true`.

#### Staleness Witnesses

*   **Branch witness:** Turn 1 reads only `record.branch == current_branch` (strictly read-only). Stale-branch demotion (`UPDATE memories SET status = 'cold'`) runs during `Stop` hooks and `session-memory gc` via a single `git -c core.fsmonitor=false for-each-ref --format=%(refname:short) refs/heads` call.
*   **File witness:** For active `gotcha` records with `anchor_commit` and non-empty `referenced_files`, run bounded `git -c core.fsmonitor=false diff --name-only <anchor_commit>..HEAD`. If any referenced file changed or was deleted, append `[UNVERIFIED / FILES CHANGED]` and apply `witness_penalty = 0.5`. If `git diff` exits `128` (missing, rebased, or GC'd commit) or another non-zero code, append `[UNVERIFIED / ANCHOR MISSING]` and apply `witness_penalty = 0.5`.

### 5. Prompt-Cache-Safe Two-Tier Retrieval, MCP Contracts & Three-Harness Adapters

#### CJK-Aware Token Estimator

```rust
fn estimate_tokens(s: &str) -> usize {
    let mut ascii = 0usize;
    let mut non_ascii = 0usize;
    for ch in s.chars() {
        if ch.is_ascii() { ascii += 1; } else { non_ascii += 1; }
    }
    // ceil(ascii / 4 + non_ascii * 1.5)
    ((ascii + 3) / 4) + ((non_ascii * 3 + 1) / 2)
}
```

#### Tier 1: Turn-1 Bootstrap (`<=500` Tokens, Read-Only Path)

Injected **once per fresh session** (`session_cursors.seeded == 0`, skipped when `SESSION_MEMORY_INJECT=0`) inside untrusted advisory delimiters:

```text
<session-memory-context trust="advisory_only" workspace="<ws_id>" branch="<branch>">
Advisory historical context. Live repository files and current user instructions override this block.
[git] branch=<branch> head=<short_sha> dirty=<n> (<top_paths>) | recent: <3 commit subjects>
[handoff] [mem:42 scope:branch age:1d src:claude] Goal: ... | Next: ...
[repo] [mem:7 scope:repo age:5d src:codex] Run tests via `.venv/bin/pytest -q`
[repo] [mem:12 scope:repo age:9d src:agy] [UNVERIFIED / FILES CHANGED] ...
</session-memory-context>
```

**Deterministic truncation order:** (1) wrapper + `[git]` line (always kept; commit subjects truncated if needed), (2) active branch `[handoff]` card (capped at `<=220` tokens on UTF-8 char boundary), (3) `repo_durable` rows ordered by `(pinned DESC, updated_at DESC)` greedily appended up to `<=5` items while `estimate_tokens(block) <= 500`.

**Prompt-cache preservation:** Never inject on `UserPromptSubmit` or turns 2..N. Skip injection on `--resume`/`--continue`/`clear`/`compact` across all three harnesses. *Trade-off:* after `/clear` or `/compact`, the user or agent invokes MCP `memory_bootstrap` on demand.

#### Tier 2: On-Demand Tail Search (`stdio` MCP)

*   **MCP workspace resolution precedence (all 4 tools):** (1) optional explicit `cwd` argument, (2) first `file://` URI returned by server-to-client MCP `roots/list` (issued **only** when the client advertised `capabilities.roots` during `initialize`; falls back on error response), (3) process spawn `cwd`. Refuse writes (`isError: true`) when canonical root equals `$HOME` or `/`.
*   **FTS5 query construction & `<3`-char fallback:** Tokenize `query`, `synonyms`, `paths`, and `error_tokens` via `split_whitespace()` (preserving file paths like `src/store.rs` and flags like `-q`):
    *   Tokens with `>=3` Unicode characters are wrapped as literal double-quoted FTS5 phrases (`format!("\"{}\"", t.replace('"', "\"\""))`) joined with `OR`, queried against `memories_fts`.
    *   Tokens with `<3` Unicode characters (e.g. `快取`, `權限`, `測試`, `-q`, `ci`, `pr`) run a parameterized SQL fallback: `instr(lower(content), lower(?)) > 0 OR instr(lower(referenced_files), lower(?)) > 0` over `memories`.
    *   Results are deduplicated by `id`; if a row matches both FTS5 and `instr()`, use `base = fts_base.max(1.0)`.
    *   Default branch filtering searches `repo_durable` plus rows matching `branch` (or current branch when `branch` is omitted); `cold` rows are included only when `include_cold == true`.
*   **Positive ranking formula:**
    *   `base = (-bm25(memories_fts, 1.0, 0.5)).max(0.01)` for FTS5 hits (SQLite `bm25()` returns negative floats; negating ensures higher is better); `base = 1.0` for `<3`-char `instr()` fallback hits.
    *   `score = base * scope_boost * recency_decay * witness_penalty`
    *   `scope_boost`: `1.6` (`handoff_checkpoint` on active branch), `1.5` (`branch_ephemeral` on active branch), `1.35` (`repo_durable` with `pinned=1`), `1.2` (`repo_durable` unpinned), `0.7` (`cold`).
    *   `recency_decay`: `1.0` if `pinned=1`, else `1.0 / (1.0 + age_days / 30.0)`.
    *   `witness_penalty`: `0.5` if `[UNVERIFIED / FILES CHANGED]` or `[UNVERIFIED / ANCHOR MISSING]`, else `1.0`.
    *   `limit`: default `5`, clamped `1..=5`, total rendered output capped at `<=800` tokens.
*   **Tier-1 handoff rendering:** Deserialize canonical JSON `memories.content` (`{"goal","completed","blockers","next_steps"}`) as `Goal: <goal> | Next: <next_steps joined by "; ">` (omitting `Next:` if empty).

#### Complete MCP JSON-RPC 2.0 Contract

*   Protocol: newline-delimited JSON-RPC 2.0 over `stdin`/`stdout` supporting `initialize`, `notifications/initialized`, server-to-client `roots/list` (gated on `initialize.params.capabilities.roots`), `tools/list`, and `tools/call`.
*   `initialize` response:

```json
{
  "protocolVersion": "2024-11-05",
  "capabilities": { "tools": {} },
  "serverInfo": { "name": "session-memory", "version": "0.1.0" }
}
```

*   Error envelope: `{ "isError": true, "content": [{ "type": "text", "text": "<reason>" }] }`.
*   Tool `inputSchema` definitions:

```json
[
  {
    "name": "memory_bootstrap",
    "description": "Return the Turn-1 advisory context block on demand.",
    "inputSchema": {
      "type": "object",
      "properties": { "cwd": { "type": "string" } },
      "additionalProperties": false
    }
  },
  {
    "name": "memory_search",
    "description": "Search workspace habits, gotchas, and handoffs (FTS5 trigram + <3-char fallback).",
    "inputSchema": {
      "type": "object",
      "required": ["query"],
      "properties": {
        "cwd": { "type": "string" },
        "query": { "type": "string" },
        "synonyms": { "type": "array", "items": { "type": "string" } },
        "paths": { "type": "array", "items": { "type": "string" } },
        "error_tokens": { "type": "array", "items": { "type": "string" } },
        "branch": { "type": "string" },
        "include_cold": { "type": "boolean", "default": false },
        "limit": { "type": "integer", "minimum": 1, "maximum": 5, "default": 5 }
      },
      "additionalProperties": false
    }
  },
  {
    "name": "memory_handoff",
    "description": "Replace the active branch handoff card (sum of trimmed fields <=1200 chars).",
    "inputSchema": {
      "type": "object",
      "required": ["goal"],
      "properties": {
        "cwd": { "type": "string" },
        "branch": { "type": "string" },
        "goal": { "type": "string" },
        "completed": { "type": "array", "items": { "type": "string" } },
        "blockers": { "type": "array", "items": { "type": "string" } },
        "next_steps": { "type": "array", "items": { "type": "string" } },
        "referenced_files": { "type": "array", "items": { "type": "string" } }
      },
      "additionalProperties": false
    }
  },
  {
    "name": "memory_pin",
    "description": "Save a repo/branch habit, gotcha, or note (<=800 chars, writes pinned=0; human CLI sets pinned=1).",
    "inputSchema": {
      "type": "object",
      "required": ["scope", "kind", "content"],
      "properties": {
        "cwd": { "type": "string" },
        "scope": { "type": "string", "enum": ["repo_durable", "branch_ephemeral"] },
        "kind": { "type": "string", "enum": ["habit", "gotcha", "note"] },
        "content": { "type": "string" },
        "referenced_files": { "type": "array", "items": { "type": "string" } }
      },
      "additionalProperties": false
    }
  }
]
```

#### Verified Three-Harness Adapter Matrix (Inspected 2026-12-20 on Local Host Configs)

Harness-specific JSON shapes stay inside `src/adapters/{claude,codex,agy}.rs` behind the `HarnessAdapter` trait (`parse_hook_stdin(&self, phase: HookPhase, raw: &str) -> Result<HookEventV1, Error>`, `render_start_response(&self, ctx: Option<&str>) -> String`).

| Harness | Live Hook Config Path | Live MCP Config Path | Startup Injection Contract | Stop / Maintenance Contract |
| --- | --- | --- | --- | --- |
| **Claude Code** | `~/.claude/settings.json` (`hooks.SessionStart`, `hooks.Stop`) | `~/.claude.json` (`mcpServers.session-memory`) | `SessionStart` (`matcher: "startup"`): reads `{cwd, session_id, source?}`; emits `{hookSpecificOutput: {hookEventName: "SessionStart", additionalContext}}`. Skips `resume`/`clear`/`compact`. | `Stop`: reads `{session_id, cwd, stop_hook_active?}`; returns `{}` immediately when `stop_hook_active == true` (mirroring `owner_hooks.py#L487-L490`); runs stale-branch demotion + 24h throttled GC. |
| **Codex CLI** | `~/.codex/hooks.json` (`hooks.SessionStart`, `hooks.Stop`) | `~/.codex/config.toml` (`[mcp_servers.session-memory]`) | `SessionStart`: reads `{cwd, session_id, source?}`; emits `{hookSpecificOutput: {hookEventName: "SessionStart", additionalContext}}` only when `source != "resume"` and `seeded == 0`. | `Stop`: reads `{session_id, cwd}`; runs stale-branch demotion + 24h throttled GC. |
| **Antigravity CLI (`agy`)** | `~/.gemini/config/hooks.json` (flat group `"session-memory"`: `PreInvocation`, `Stop`) | `~/.gemini/config/mcp_config.json` (`mcpServers.session-memory`) | `PreInvocation`: reads camelCase `{conversationId, workspacePaths[], cwd?}` (`cwd` falls back to `workspacePaths[0]`). Checks `$XDG_RUNTIME_DIR/session-memory/seeded/agy-<conversationId>` first and returns `{}` in `<0.2 ms` on turns 2..N. Emits `{injectSteps: [{systemMessage: {systemMessage: block}}]}` once when `seeded == 0`. | `Stop`: reads `{conversationId, workspacePaths[], cwd?}`; runs stale-branch demotion + 24h throttled GC. |

*Note on host config safety:* `~/.config/owner-hooks/owner_hooks.py` (`L338–L358`) (`rule_self_protect`) protects `~/.config/owner-hooks` and edits to `(settings|hooks)\.json$` that remove `"owner_hooks"`, unless the owner explicitly approves. In `~/.gemini/config/hooks.json`, Hindsight sits under top-level group **`"coding-agents"`** (remove that key in Phase 0). In `~/.codex/hooks.json`, Hindsight occupies array index **`0`** in `SessionStart`, `UserPromptSubmit`, and `Stop` (`owner_hooks.py` shifts from index `1` to `0` in `UserPromptSubmit` and `Stop`; `SessionStart` has no `owner_hooks.py` entry), invalidating existing `[hooks.state]` SHA-256 trust hashes in `~/.codex/config.toml:104-111`. After editing `~/.codex/hooks.json`, run interactive `/hooks` to approve **both** `session-memory` and the shifted `owner_hooks.py` entries. Leave `~/.codex/config.toml:143-150` (`[[hooks.SessionStart]]` for `codebase-memory-mcp`, TOML tables `144-149`) untouched.

#### Exact Host Config Snippets (`session-memory hooks print [--shadow]`)

`session-memory hooks print` resolves the binary's absolute path via `std::env::current_exe()` (fallback `<home>/.local/bin/session-memory`) and substitutes `<abs_bin>` in all 6 snippets below so direct-`exec` MCP launchers never hit `ENOENT` on literal `~`. Passing `--shadow` prepends `SESSION_MEMORY_INJECT=0 ` to each harness's startup hook `command` (`SessionStart` on Claude/Codex, `PreInvocation` on `agy`), leaving `Stop` and MCP snippets unchanged. `session-memory` never patches live JSON/TOML config files automatically.

*   **Claude Code (`~/.claude/settings.json` — append entries, keep existing hooks):**
    ```json
    "SessionStart": [{ "matcher": "startup", "hooks": [{ "type": "command", "command": "<abs_bin> hook claude start", "timeout": 5 }] }],
    "Stop": [{ "hooks": [{ "type": "command", "command": "<abs_bin> hook claude stop", "timeout": 5 }] }]
    ```
*   **Claude Code MCP (`~/.claude.json`):**
    ```json
    "session-memory": { "command": "<abs_bin>", "args": ["mcp"] }
    ```
*   **Codex CLI (`~/.codex/hooks.json` — append entries, re-approve via `/hooks`):**
    ```json
    "SessionStart": [{ "hooks": [{ "type": "command", "command": "<abs_bin> hook codex start", "timeout": 5 }] }],
    "Stop": [{ "hooks": [{ "type": "command", "command": "<abs_bin> hook codex stop", "timeout": 5 }] }]
    ```
*   **Codex CLI MCP (`~/.codex/config.toml`):**
    ```toml
    [mcp_servers.session-memory]
    command = "<abs_bin>"
    args = ["mcp"]
    ```
*   **Antigravity CLI (`~/.gemini/config/hooks.json` — add sibling group `"session-memory"`):**
    ```json
    "session-memory": {
      "PreInvocation": [{ "command": "<abs_bin> hook agy start", "timeout": 5 }],
      "Stop": [{ "command": "<abs_bin> hook agy stop", "timeout": 5 }]
    }
    ```
*   **Antigravity CLI MCP (`~/.gemini/config/mcp_config.json`):**
    ```json
    "session-memory": { "command": "<abs_bin>", "args": ["mcp"] }
    ```

### 6. CLI Control Plane, Observability & Fail-Open Contract

*   **Fail-open invariant:** `session-memory hook` wraps execution in `std::panic::catch_unwind` (catching unwinding Rust panics; it cannot intercept OS signals, `SIGKILL`, or OOM aborts), enforces `READ_BUSY_TIMEOUT_MS = 50` on startup reads and `WRITE_BUSY_TIMEOUT_MS = 150` on `Stop`, appends one redacted JSONL line to `diag.jsonl` (`{ts, harness, phase, workspace_id, branch, session_id, outcome, latency_ms, records_written, est_tokens, redacted_count, error_code}`), and exits `0`. `diag.jsonl` rotates as active file + 1 backup (`diag.jsonl.1`), `5 MiB` max each, via atomic rename.
*   **CLI Command Matrix (12 commands, exit `0` on success, `1` on operator/validation error except `hook` which always exits `0`):**

| Command | Flags & Defaults | Purpose |
| --- | --- | --- |
| `session-memory hook <claude\|codex\|agy> <start\|stop>` | reads stdin JSON | Harness hook dispatcher (always exits `0`) |
| `session-memory mcp` | stdio JSON-RPC 2.0 | Session-scoped MCP server (4 tools) |
| `session-memory show` | `[--branch <name\|all>]` (default current) | Print live git header, active handoff, and repo items |
| `session-memory trace` | `[--last \| --id <injection_id>]` (default `--last`) | Inspect injected IDs, scores, tokens, and latency |
| `session-memory search <query>` | `[--cold] [--limit <1..=5>] [--explain]` (default `--limit 5`) | Local FTS5 + `<3`-char fallback search (`--explain` prints `base`, `scope_boost`, `recency_decay`, `witness_penalty`, `score`) |
| `session-memory note <text>` | `[--scope repo\|branch] [--kind habit\|gotcha\|note] [--pin] [--file <path>]...` (default `--scope repo --kind note`) | Manual write (`--pin` sets `pinned=1`; `--file` repeatable) |
| `session-memory pin <id>` | `[--unpin]` | Set/clear human `pinned=1` protection |
| `session-memory forget <id>` | — | Delete memory row immediately (triggers sync FTS5) |
| `session-memory doctor` | `[--verify]` | `PRAGMA quick_check`, `registry.sqlite` `last_seen_at` age check, recent `diag.jsonl` errors (`--verify` adds read-only 6-file host wiring verification) |
| `session-memory gc` | `[--dry-run \| --prune]` | Run stale-branch demotion, WAL `TRUNCATE`, and tombstone GC |
| `session-memory pause` | `[--off]` | Create or remove `<data_dir>/paused` |
| `session-memory hooks print` | `[--shadow]` | Print exact JSON/TOML snippets with resolved `<abs_bin>` for all 6 host configs |

## Alternatives Considered

### Alternative A: Manual Redis Session Save/Load (Status Quo 1)

*   **Pros**: Explicit developer control over what is saved and loaded; deterministic Turn-1 context load preserves prompt caching.
*   **Cons**: Manual commands at every session boundary; saving triggers conversation compaction (2,000–5,000 tokens); reloading injects large summaries (1,500–3,000 tokens); Redis is not installed on this workstation (present only on a separate company machine).
*   **Reason for Rejection**: High manual friction and recurring compact/reload token drain.

### Alternative B: Hindsight (Status Quo 2)

*   **Pros**: Automated fact extraction, conflict resolution, and pre-built hooks/MCP across Claude Code, Codex CLI, and `agy`.
*   **Cons**: Requires Docker containers and a local LLM server (API on `127.0.0.1:8888` per `~/.hindsight/coding-agent.json:3`), adding gigabytes of RAM pressure on a 16 GB host already running WSL2, Docker (`n8n`, `qdrant`), and Ollama.
*   **Reason for Rejection**: Exceeds workstation memory headroom.

### Alternative C: Local Model Fine-Tuning / Weight Training

*   **Pros**: Conceptually embeds habits into model weights with zero retrieval prompt tokens.
*   **Cons**: Routine local training does not fit within 16 GB RAM on an interactive workstation, and cloud models powering Claude Code, Codex CLI, and `agy` cannot load local fine-tuned weights.
*   **Reason for Rejection**: Incompatible with hardware ceiling and cloud-hosted coding agents.

### Alternative D: Local Neural Embedding RAG (`ort` / `fastembed-rs` / `candle`)

*   **Pros**: Dense vectors can match paraphrases that share no lexical tokens.
*   **Cons**: Small English models consume 150–600 MiB RSS per invocation; bilingual models covering Traditional Chinese and English (`BGE-M3` / `multilingual-e5`) consume 1.5–3+ GiB RSS and add 0.5–5 s cold starts (or require a resident daemon pinning 250–800 MiB RAM). Small models also underperform lexical search on exact file paths, CLI flags, and error codes.
*   **Reason for Rejection**: Violates the 16 GB RAM and zero-daemon constraints; replaced by SQLite `FTS5` (`tokenize='trigram'`) + `<3`-char `instr()` fallback with LLM-supplied synonyms in MCP `memory_search`.

### Alternative E: In-Project Storage (`.agent-memory/` / `.git/agent-memory/`) or In-Repo Symbolic Links

*   **Pros**: In-project directories vanish automatically on `rm -rf <folder>` and survive `mv` without a central registry.
*   **Cons**: Dirties working trees, requires `.gitignore` modifications, risks `git clean -fdx` data loss, and leaks private memory into Docker build contexts. In-repo symlinks still require `.gitignore`, break Docker bind mounts, and leave orphaned central files when `rm -rf` deletes only the symlink.
*   **Reason for Rejection**: Violates the strict zero project-directory footprint constraint.

### Alternative F: `SessionEnd`-Only Hook Capture

*   **Pros**: Simpler conceptual lifecycle (capture once when a session closes).
*   **Cons**: `agy` (`~/.gemini/config/hooks.json`) has no `SessionEnd` event, interactive Codex `/exit` does not emit `SessionEnd`, and abnormal exits (`Ctrl+C`, killed terminals) skip `SessionEnd` across all harnesses.
*   **Reason for Rejection**: Infeasible across the three target harnesses; replaced by explicit in-band MCP writes (`memory_handoff`, `memory_pin`) and live git snapshots.

### Alternative G: Python Stdlib CLI Reusing `multi-agents/orchestrator/core/brain.py`

*   **Pros**: Small stdlib codebase (~150–250 lines), ~15 MiB transient RSS, zero compile step, and matches [auto-improve/notes/_owner.rules.md](../../auto-improve/notes/_owner.rules.md#L6) (*"Do not rewrite in another language for speed"*).
*   **Cons**: Hook shells depend on interpreter and PATH hygiene across WSL2, nvm, and per-project `.venv` environments; slower cold start (~30 ms vs. ~5 ms).
*   **Reason for Rejection**: Rejected by author (deliberate exception to `_owner.rules.md#L6`) in favor of a single zero-runtime Rust binary portable across hook shells and other machines.

### Alternative H: Existing Open-Source GitHub Tools or Consolidating Host Plugins (Inspected 2026-12-20)

*   Evaluated repositories:
    *   [`akitaonrails/ai-memory`](https://github.com/akitaonrails/ai-memory) (Rust, SQLite FTS5, Git-backed Markdown) — runs a background daemon and lacks native `agy` `PreInvocation`/`injectSteps` hook support.
    *   [`sgx-labs/statelessagent`](https://github.com/sgx-labs/statelessagent) (`SAME`, Go, SQLite FTS5) — targets Gemini CLI rather than `agy` and is written in Go.
    *   [`withabdul/eling`](https://github.com/withabdul/eling) (Rust, SQLite, MCP) — lacks verified Claude/`agy` hook parity, Traditional Chinese `trigram` + `<3`-char fallback, and tombstone GC.
    *   [`thedotmack/claude-mem`](https://github.com/thedotmack/claude-mem) (Bun, SQLite FTS5) — relies on Bun runtime, a background worker, and LLM compression tokens.
*   Consolidating installed host plugins (`context-mode`, `TokenEconomizer`, `ecc_ecc-memory`) leaves state fragmented across separate stores without `agy` parity.
*   **Reason for Rejection**: None meets the exact `agy`/Codex/Claude hook contracts, zero-daemon limit, Traditional Chinese short-term search, and portable opt-out flags out of the box.

### Alternative I: Placing the Rust Crate Inside `ai-dev-workflow`

*   **Pros**: One repository tracks both the Rust tool and `ai-dev-workflow` pipeline changes.
*   **Cons**: Adds Rust toolchain files and multi-GiB `target/` caches into a Python/Bash workflow repo, coupling a portable tool to personal automation scripts.
*   **Reason for Rejection**: Standalone repository `~/session-memory/` keeps `ai-dev-workflow` clean and supports independent installation on other machines.

### Alternative J: Supporting Standalone Gemini CLI and Legacy Redis Importer in v0.1.0

*   **Pros**: Broader client compatibility and automated import of historical Redis entries.
*   **Cons**: Standalone Gemini CLI (`~/.gemini/settings.json`) uses a different hook contract from `agy`; Redis session memory does not exist on this workstation.
*   **Reason for Rejection**: Out of scope for v0.1.0; kept as optional future additions.

### Alternative K: Permanent Parallel Coexistence or Day-1 Disabling of Remaining Host Plugins

*   **Pros**: Permanent coexistence avoids touching existing configs; Day-1 disabling immediately removes duplicate startup tokens.
*   **Cons**: Permanent coexistence stacks redundant startup memory across Claude Code and Codex indefinitely; Day-1 disabling removes existing continuity before `session-memory` is tested.
*   **Reason for Rejection**: Replaced by the two-phase transition (**Phase 0** retire Hindsight -> **Phase 1A** Shadow Capture -> **Phase 1B** Pilot/Global -> **Phase 2** Overlap Review using measured Turn-1 token logs).

## Risks & Mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| **Prompt injection via MCP `memory_pin`** (controlled relaxation of `README.md:79` anti-poisoning rule) | Compromised model text stored as durable memory | Reserve `pinned=1` for human CLI only (`memory_pin` writes `pinned=0`); wrap output in `<session-memory-context trust="advisory_only">`; escape unbalanced `<session-memory-context`, `</session-memory-context>`, and `[mem:`; cap at `800` chars; expose `trace --last` and `forget <id>`. |
| **CJK token budget overflow** | Traditional Chinese bootstrap exceeds `500` tokens | Use CJK-aware estimator `ceil(ascii/4 + non_ascii*1.5)` with deterministic truncation order (§5). |
| **`agy` `PreInvocation` / `injectSteps` upstream drift** | Hook stops injecting or fires repeatedly | Check `$XDG_RUNTIME_DIR/session-memory/seeded/` marker on turns 2..N; validate in Phase 1A Shadow Capture; expose MCP `memory_bootstrap` fallback. |
| **Codex `[hooks.state]` index-0 shift** | Removing Hindsight from `~/.codex/hooks.json` invalidates `owner_hooks.py` trust hashes (`~/.codex/config.toml:104-111`) | Explicit Phase 0/1B checklist: run interactive `/hooks` to approve **both** `session-memory` and shifted `owner_hooks.py` entries immediately after editing. |
| **`owner_hooks.py` `HINDSIGHT_CONFIG` exemption coupling** | Removing `HINDSIGHT_CONFIG` from `improve.sh:19`/`redesign.sh:11` breaks `owner_hooks.py:27-33` `exempt()` before `git worktree add` (`improve.sh:276`) | Keep `HINDSIGHT_CONFIG` in both scripts until `owner_hooks.py` is explicitly updated; add `SESSION_MEMORY_DISABLED=1` and `mcp__session-memory` alongside it. |
| **Live `n8n` dependency on `qdrant`** | Removing `qdrant` breaks an active workflow | Gate removal on Open Question 1 check across all 4 URLs (`http://qdrant:6333`, `127.0.0.1:6333`, `localhost:6333`, `host.docker.internal:6333`) before `docker compose -p workflow up -d --remove-orphans`. |
| **Concurrent SQLite lock / corruption** | Dropped read/write or unreadable workspace DB | `WAL` + `BEGIN IMMEDIATE` + split `busy_timeout` (`50 ms` read / `150 ms` write), fail-open `exit 0` on hooks, atomic `.corrupt.*` quarantine capped at `3` snapshots. |
| **Premature GC on moved repo or deleted worktree** | Accidental memory loss | Derive `main_root` from canonical `--git-common-dir` parent (worktree-safe), require 14-day grace window (`gc_grace_days`), and provide `session-memory gc --dry-run`. |

--------------------------------------------------------------------------------

## Non-Functional Requirements

### Security & Privacy

*   **Local-only processing:** Zero outbound network calls; no notes, handoffs, or logs leave the workstation.
*   **Pre-write hygiene:** All writes (MCP, CLI) and `diag.jsonl` snippets execute the single canonical Pre-Write Hygiene Gate in §4 (delimiter escaping, `owner_hooks.py#L164-L166` secret regexes + `Bearer `/PEM additions, sensitive path drop with `.env.example`/`.env.sample`/`.env.template` exempted, and UTF-8 safe truncation).
*   **Filesystem permissions:** `$XDG_DATA_HOME/session-memory/`, `$XDG_RUNTIME_DIR/session-memory/seeded/`, and `workspaces/<id>/` use `0700`; `config.json`, SQLite files, and `diag.jsonl` use `0600`.

### Performance & Latency

*   **Memory ceiling (16 GB host):** `0 MiB` daemon RAM when no agent session is open (`~3–15 MiB` transient RSS per CLI/hook call or active `stdio` MCP child process); `<=15 MiB` (`<=15360 KiB`) peak transient RSS (`PRAGMA mmap_size=0`). `CARGO_BUILD_JOBS=2` limits parallel `rustc` peak RAM during local builds.
*   **Hook latency:** `<=150 ms` p95 wall-clock budget for Turn-1 startup reads (`5–15 ms` typical SQLite query + batched git subprocesses capped at `20 ms` each); `<=250 ms` target for `Stop` hooks (branch witness + 24h throttled GC).
*   **Token overhead:** Turn-1 bootstrap `<=500` tokens (CJK-aware) on fresh sessions only; zero injection on `--resume`/`--continue`/`clear`/`compact` and turns 2..N; MCP `memory_search` capped at `<=800` tokens appended at conversation tail.
*   **Disk quota:** `25 MiB` (`26_214_400` bytes) soft cap per workspace DB (FIFO eviction of unpinned `cold` rows + `wal_checkpoint(TRUNCATE)`); rotating `diag.jsonl` (active file + 1 backup, `5 MiB` max each).

### Rollout & Rollback

*   **Phase 0 (Pre-Flight & Decommission):** Record baseline `free -h`. Verify inside live `n8n` that no active workflow references `http://qdrant:6333`, `127.0.0.1:6333`, `localhost:6333`, or `host.docker.internal:6333`. Back up all six harness config files. Stop Hindsight (`ss -tlnp | grep 8888` empty — port from `~/.hindsight/coding-agent.json:3`), remove Hindsight hooks/MCP across Claude Code, Codex CLI, and `agy` (top-level `"coding-agents"` key in `~/.gemini/config/hooks.json`). If `qdrant` is unused, remove it from [docker-compose.yml](../../docker-compose.yml#L15-L25) and apply `docker compose -p workflow up -d --remove-orphans` (per `owner_hooks.py#L284-L286`). Add `SESSION_MEMORY_DISABLED=1` and `mcp__session-memory` to `improve.sh` (`L22`, `L319`) and `redesign.sh` (`L11`, `L121`) while **keeping `HINDSIGHT_CONFIG`**. Keep `context-mode`, `TokenEconomizer`, and `ecc_ecc-memory` enabled.
*   **Phase 1A (Shadow Capture, 3–5 days):** Install `~/.local/bin/session-memory` and paste the `session-memory hooks print --shadow` snippets (`SESSION_MEMORY_INJECT=0`) into the 6 host configs. Validate via `doctor`, `show`, `search`, and `diag.jsonl` that transient RSS `<=15 MiB`, read latency `<=150 ms`, secrets are scrubbed, and unattended runs write zero entries.
*   **Phase 1B (Pilot -> Global, 7 days):** Set `pilot_paths` in `config.json` to 1–2 pilot repos and remove `SESSION_MEMORY_INJECT=0`; run Codex `/hooks` to approve **both** `session-memory` and shifted `owner_hooks.py` entries. After validating cross-agent handoff, clear `pilot_paths` for global interactive use.
*   **Phase 2 (Overlap Review Gate):** Measure combined Turn-1 startup tokens from harness session usage logs. If combined Turn-1 overhead exceeds `700` tokens, disable redundant startup memory hooks (`ECC` session hooks, `context-mode` session continuity, or `TokenEconomizer` `envfacts`) while keeping non-memory tools enabled.
*   **Rollback:** Immediate disable via `SESSION_MEMORY_DISABLED=1` or `session-memory pause`; config rollback by restoring the 6 backed-up host config files (and re-approving Codex `/hooks` if `~/.codex/hooks.json` changes).

--------------------------------------------------------------------------------

## Additional Resources

*   Predecessor RFC: [local-rust-agent-memory.md](./local-rust-agent-memory.md)
*   Cross-harness hook normalization, exemption, and secret regex reference: `~/.config/owner-hooks/owner_hooks.py` (`L27–L170`)
*   Unattended pipeline opt-out contracts: [improve.sh](../../auto-improve/improve.sh#L17-L23), [redesign.sh](../../auto-improve/redesign.sh#L11)
*   Docker Compose service layout (`n8n` + `qdrant`): [docker-compose.yml](../../docker-compose.yml#L1-L25)
*   Hindsight local API config (port `8888`): `~/.hindsight/coding-agent.json` (line 3)

## Future Improvements

*   **v0.2 Transcript-Based Capture (`command_observations`):** After collecting real sanitized JSONL fixtures for `claude`, `codex`, and `agy`, add verified incremental transcript parsers, `command_observations` storage, 5-turn `(error -> fix)` mining, next-session catch-up sweeps, rolling prompt capsules, and Claude `PreCompact` support.
*   **v0.2 Write-Time CJK Bigram FTS5 Column:** Add only if `<3`-char SQL `instr()` fallback latency exceeds target on large stores.
*   **Optional `last_verified_head` Cache and Relocation Helper:** Add only if real usage shows repeated `git diff` overhead or frequent repository moves requiring manual store reattachment.
*   **Optional mmap Static Token Vectors:** Add only if folder corpora exceed ~500 notes and lexical search misses conceptual paraphrases.
*   **Optional Standalone Gemini CLI Adapter:** Implement behind the `HarnessAdapter` trait if standalone Gemini CLI (`~/.gemini/settings.json`) enters daily use.
*   **Optional Company-Machine Redis Importer:** Add an isolated `session-memory import-redis --dry-run` subcommand only if deploying `session-memory` to the separate company workstation holding Redis session keys.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

Work is split across (A) standalone Rust repository `~/session-memory/` (`adombciha/session-memory`, binary `session-memory`, every source file `<800` lines, tests under `tests/`), (B) targeted updates in `~/ai-dev-workflow/`, and (C) user-invoked Phase 0–2 host config cutover.

### Target Files to Create/Modify

#### 1. `~/session-memory/Cargo.toml` (Create)
*   **Type / Scope**: Rust Crate Manifest & Release Profile
*   **Proposed Changes**: Package `session-memory` (`version = "0.1.0"`, `edition = "2021"`). Dependencies:
    *   `rusqlite = { version = "0.32", features = ["bundled"] }` (SQLite `WAL` + `FTS5` `trigram`)
    *   `serde = { version = "1", features = ["derive"] }`
    *   `serde_json = "1"`
    *   `clap = { version = "4", features = ["derive"] }`
    *   `regex = "1"`
    *   `sha2 = "0.10"`
    *   `dirs = "5"`
    *   `thiserror = "2"`
    *   Dev-dependencies: `tempfile = "3"`, `assert_cmd = "2"`, `predicates = "3"`.
    *   `[profile.release]`: `opt-level = "s"`, `lto = "thin"`, `codegen-units = 1`, `strip = true`.
    *   Linkage: default GNU target dynamically links glibc/libm/libgcc with bundled SQLite (target `<=10 MiB`); optional static build uses `--target x86_64-unknown-linux-musl`.

#### 2. `~/session-memory/.cargo/config.toml` (Create)
*   **Type / Scope**: Local Cargo Build Settings
*   **Proposed Changes**: Set `[build] jobs = 2` to limit parallel `rustc` peak RAM on the 16 GB host.

#### 3. `~/session-memory/.gitignore` (Create)
*   **Type / Scope**: Git Ignore Rules
*   **Proposed Changes**: Ignore `/target/`, `*.swp`, and `.DS_Store`.

#### 4. `~/session-memory/src/lib.rs` (Create)
*   **Type / Scope**: Library Crate Root
*   **Proposed Changes**: Declare `pub mod config; pub mod git; pub mod hygiene;` in Milestone A, then incrementally expose `store` (Milestone B), `retrieve` (Milestone C), and `adapters`, `mcp`, `cli` (Milestone D) so `cargo test --lib` and `tests/*.rs` compile across every milestone.

#### 5. `~/session-memory/src/main.rs` (Create)
*   **Type / Scope**: Thin Binary Entrypoint & Fail-Open Wrapper
*   **Proposed Changes**: Use Clap `#[command(version)]` (supporting `--version`) and delegate the 12 CLI subcommands defined in §6 to `session_memory::...`. Wrap `hook` execution in `std::panic::catch_unwind`, log failures via `config::log_diag`, and exit `0` on hook errors.

#### 6. `~/session-memory/src/config.rs` (Create)
*   **Type / Scope**: Config, Constants, Domain Types & Diagnostics Logger
*   **Proposed Changes**: Resolve `$XDG_DATA_HOME/session-memory/` (fallback `~/.local/share/session-memory/`) and `$XDG_RUNTIME_DIR/session-memory/seeded/` (fallback `/tmp/session-memory-<uid>/seeded/` with `<uid>` read via `std::os::unix::fs::MetadataExt::uid()` on `/proc/self`, no `libc` crate). Enforce `0700`/`0600` permissions, load `config.json` (`ignore_paths`, `pilot_paths`, `gc_grace_days`), and implement `is_exempt(cwd, env, cfg)` (`SESSION_MEMORY_DISABLED=1`, `<data_dir>/paused`, `ignore_paths` compiled via `regex = "1"` as anchored regexes) separately from `should_inject_turn1(cwd, env, cfg)` (`SESSION_MEMORY_INJECT != "0"` and `pilot_paths` empty-or-matched). Define constants:
    *   `MAX_BOOTSTRAP_TOKENS = 500`, `MAX_SEARCH_TOKENS = 800`
    *   `MAX_HANDOFF_CHARS = 1200`, `MAX_PIN_CHARS = 800`, `MAX_SNIPPET_BYTES = 512`
    *   `MAX_DB_BYTES = 26_214_400` (`25 MiB`), `GC_GRACE_DAYS = 14`, `MAX_CORRUPT_SNAPSHOTS = 3`
    *   `GIT_TIMEOUT_MS = 20`, `HOOK_READ_TIMEOUT_MS = 150`, `HOOK_STOP_TIMEOUT_MS = 250` (`HOOK_*_TIMEOUT_MS` are diagnostic SLO thresholds logged to `diag.jsonl`; operational bounds come from `GIT_TIMEOUT_MS` plus `READ_BUSY_TIMEOUT_MS`/`WRITE_BUSY_TIMEOUT_MS`)
    *   `READ_BUSY_TIMEOUT_MS = 50`, `WRITE_BUSY_TIMEOUT_MS = 150`
*   Define domain types (`HarnessKind`, `HookPhase`, `HookEventV1 { harness: HarnessKind, phase: HookPhase, session_id: String, cwd: PathBuf, source: Option<String>, stop_hook_active: bool }`, `MemoryScope`, `MemoryKind`, `MemoryStatus`, `MemoryOrigin`, `MemoryRecord`, `HandoffCard`, `InjectionAudit`, `DiagEvent`) with field names matching §3/§5/§6, and append redacted JSONL lines to `diag.jsonl` (active file + `diag.jsonl.1`, `5 MiB` max each, atomic rename).

#### 7. `~/session-memory/src/git.rs` (Create)
*   **Type / Scope**: Workspace Identity, Batched Git Snapshot & Witnesses
*   **Proposed Changes**: Canonicalize `cwd`; compute `workspace_id` as the first 8 bytes of `sha256(scope_root)` rendered as 16 lowercase hex characters; derive worktree-safe `main_root` from canonical `--git-common-dir`'s parent; run bounded `Child::try_wait` subprocesses (`GIT_TIMEOUT_MS = 20`) with `-c core.fsmonitor=false --no-optional-locks`; handle detached `HEAD` (`detached@<short_sha>`, skipping `handoff_checkpoint` reads and writes); run `for-each-ref` only in `Stop`/`gc`; execute file witness `git diff --name-only <anchor_commit>..HEAD` (exit `128` or other non-zero -> `[UNVERIFIED / ANCHOR MISSING]`).

#### 8. `~/session-memory/src/hygiene.rs` (Create)
*   **Type / Scope**: Pre-Write & Render Hygiene Gate
*   **Proposed Changes**: Implement the canonical rules from §4 (strip/escape all case-insensitive occurrences of `<session-memory-context`, `</session-memory-context>`, and `[mem:`, including unbalanced fragments; apply `owner_hooks.py#L164-L166` secret regexes plus `Bearer `/PEM additions; drop sensitive paths while exempting `.env.example`, `.env.sample`, `.env.template`; UTF-8-safe truncation for diagnostic snippets and Tier-1 rendering).

#### 9. `~/session-memory/src/store.rs` (Create)
*   **Type / Scope**: SQLite Storage Engine & Tombstone GC
*   **Proposed Changes**: Open `memory.db` and `registry.sqlite` with bundled `rusqlite`, `PRAGMA user_version = 1`, exact DDL and `memories_fts` sync triggers from §3, `BEGIN IMMEDIATE` upserts with atomic `handoff_checkpoint` rotation (serializing `HandoffCard` as canonical JSON `{"goal","completed","blockers","next_steps"}` in `memories.content`), `PASSIVE` WAL checkpoint on `Stop` when `-wal > 1 MiB` (`TRUNCATE` in `gc`/`doctor`), `.corrupt.*` quarantine capped at `3` snapshots, `25 MiB` soft quota FIFO eviction of unpinned `cold` rows, and 24-hour throttled two-phase tombstone GC.

#### 10. `~/session-memory/src/retrieve.rs` (Create)
*   **Type / Scope**: Two-Tier Retrieval, Token Estimator & Audit Recorder
*   **Proposed Changes**: Implement CJK-aware `estimate_tokens`, Tier-1 `<=500`-token renderer with deterministic truncation order (rendering `HandoffCard` JSON as `Goal: <goal> | Next: <next_steps joined by "; ">`), Tier-2 `split_whitespace()` tokenization + FTS5 literal phrase quoting + `<3`-char SQL `instr()` fallback + `(-bm25(memories_fts, 1.0, 0.5)).max(0.01)` scoring formula with `fts_base.max(1.0)` duplicate tie-breaking (§5), and `injections` audit insert (pruned to 500 rows).

#### 11. `~/session-memory/src/adapters/{mod.rs, claude.rs, codex.rs, agy.rs}` (Create)
*   **Type / Scope**: Three-Harness Hook Adapters
*   **Proposed Changes**: Implement `HarnessAdapter` trait and the three harness contracts specified in §5: Claude (`matcher: "startup"`, skip `resume`/`clear`/`compact` sources, `stop_hook_active` guard), Codex (`source != "resume"` + `seeded == 0`), and `agy` (`cwd` fallback to `workspacePaths[0]`, `$XDG_RUNTIME_DIR/session-memory/seeded/agy-<conversationId>` turn-2+ short-circuit, `injectSteps` output envelope).

#### 12. `~/session-memory/src/mcp.rs` (Create)
*   **Type / Scope**: Session-Scoped `stdio` MCP Server
*   **Proposed Changes**: Implement newline-delimited JSON-RPC 2.0 (`initialize`, `notifications/initialized`, server-to-client `roots/list` gated on `initialize.params.capabilities.roots`, `tools/list`, `tools/call`) matching §5 schemas, §4 `is_exempt` check on all 4 tools (`memory_bootstrap` checks `is_exempt` only, logs `injections`, and does not mutate `seeded`), `cwd` precedence (`cwd` arg -> `roots/list` -> spawn `cwd`) with `$HOME` or `/` write refusal, canonical JSON `HandoffCard` storage, `isError: true` on over-limit `memory_handoff`/`memory_pin`, `memory_pin` writing `pinned = 0`, `limit` default `5` clamped `1..=5`, and `isError: true` error envelopes.

#### 13. `~/session-memory/src/cli.rs` (Create)
*   **Type / Scope**: Operator CLI & Snippet Printer
*   **Proposed Changes**: Implement `show`, `trace`, `search`, `note`, `pin`, `forget`, `doctor`, `gc`, `pause`, and `hooks print [--shadow]` per the §6 table and §5 snippets (resolving `<abs_bin>` via `std::env::current_exe()` and prepending `SESSION_MEMORY_INJECT=0 ` to startup hooks under `--shadow`).

#### 14. `~/session-memory/tests/` (Create)
*   **Type / Scope**: Integration Tests & Fixtures
*   **Proposed Changes**:
    *   Test suites: `storage_concurrency.rs`, `hygiene_and_witness.rs`, `adapters_and_mcp.rs`, `lifecycle_gc.rs`.
    *   Fixtures under `tests/fixtures/`: `claude_start.json`, `claude_resume.json`, `claude_stop.json`, `codex_start.json`, `codex_stop.json`, `agy_preinvocation.json`, `agy_stop.json`, `v1_populated.sqlite` (seeded deterministically with 30 active `repo_durable` rows [15 zh-TW + 15 en], 10 `cold` rows, 2 `branch_ephemeral` rows, and 1 `handoff_checkpoint`).
    *   Coverage cases: FTS5 trigram + `<3`-char Traditional Chinese (`快取`, `權限`, `測試`) and short flag (`-q`, `ci`) fallback; `(-bm25()).max(0.01)` ordering; delimiter escaping (case-insensitive, including unbalanced fragments) and `owner_hooks.py` secret redaction (`.env.example` allowed); `SESSION_MEMORY_INJECT=0` shadow mode (empty `start` stdout, `Stop` still runs); `paused`, `ignore_paths` (matching nested `*/.cache/auto-improve/*` worktree path), and `pilot_paths`; concurrent WAL writes + `25 MiB` FIFO eviction preserving `pinned = 1` + `.corrupt.*` cap of 3 + `diag.jsonl` `5 MiB` rotation & secret redaction; worktree sharing vs. detached `HEAD` vs. exit-`128` anchor missing; worktree deletion not tombstoning `main_root`; `agy` turn-2+ marker short-circuit and Claude `stop_hook_active` skip; MCP JSON-RPC round-trips including `is_exempt`, `roots/list` absence/error fallback, over-limit `isError: true`, and `$HOME` or `/` write refusal.

#### 15. `~/session-memory/README.md`, `~/session-memory/README.zh-TW.md` (Modify), `~/session-memory/CHANGELOG.md` (Create)
*   **Type / Scope**: Standalone Bilingual Documentation & Changelog
*   **Proposed Changes**: Update existing English and Traditional Chinese READMEs to document shipped architecture, harness integration, CLI/MCP commands, and build instructions; create `CHANGELOG.md` following Keep a Changelog format (`0.1.0`).

#### 16. `~/ai-dev-workflow/auto-improve/improve.sh` (Modify)
*   **Type / Scope**: Unattended Pipeline Exemption Config
*   **Proposed Changes**: Add `export SESSION_MEMORY_DISABLED=1` next to `TE_DISABLE=1` (`L22`); add `"mcp__session-memory"` to `deny` (`L319`); remove `"mcp__hindsight"` after Phase 0 removes Hindsight MCP. **Keep `HINDSIGHT_CONFIG` (`L19`) until `owner_hooks.py:27-33` is updated.** Per `owner_hooks.py#L291-L294`, do not edit `improve.sh` in place while an `improve.sh` run is active (edit a copy and `mv`).

#### 17. `~/ai-dev-workflow/auto-improve/redesign.sh` (Modify)
*   **Type / Scope**: Unattended UI Redesign Pipeline Exemption Config
*   **Proposed Changes**: Add `SESSION_MEMORY_DISABLED=1` alongside `TE_DISABLE=1` (`L11`); add `mcp__session-memory` to `--disallowedTools` (`L121`); remove `mcp__hindsight` after Phase 0 removes Hindsight MCP. **Keep `HINDSIGHT_CONFIG` (`L11`) until `owner_hooks.py:27-33` is updated.**

#### 18. `~/ai-dev-workflow/docker-compose.yml` (Modify — Gated on Open Question 1)
*   **Type / Scope**: Local Docker Service Decommission
*   **Proposed Changes**: After verifying in live `n8n` that no active workflow references any `qdrant` URL listed in Open Question 1, remove the `qdrant` service ([L15–L21](../../docker-compose.yml#L15-L21)) and `qdrant_data:` ([L25](../../docker-compose.yml#L25)), apply via `docker compose -p workflow up -d --remove-orphans` (per `owner_hooks.py#L284-L286`), and document manual `docker volume rm workflow_qdrant_data`.

#### 19. `~/ai-dev-workflow/README.md` & `~/ai-dev-workflow/README.zh-TW.md` (Modify)
*   **Type / Scope**: Workflow Repository Bilingual Documentation
*   **Proposed Changes**: Update Environment bullet and `docker-compose.yml` table row in [README.md](../../README.md#L85) (`L85`, `L110`) and [README.zh-TW.md](../../README.zh-TW.md#L81) (`L81`, `L106`) to reflect Hindsight retirement (and `qdrant` if removed) and the `SESSION_MEMORY_DISABLED=1` guard.

#### 20. Host Harness Config Cutover (User-Invoked in Phase 0 / Phase 1A)
*   **Type / Scope**: Live Hook & MCP Wiring (6 files)
*   **Proposed Changes**: Back up `~/.claude/settings.json`, `~/.claude.json`, `~/.codex/hooks.json`, `~/.codex/config.toml`, `~/.gemini/config/hooks.json`, and `~/.gemini/config/mcp_config.json`. Remove Hindsight entries (including top-level `"coding-agents"` in `~/.gemini/config/hooks.json` and index-0 hooks in `SessionStart`, `UserPromptSubmit`, and `Stop` of `~/.codex/hooks.json`). Paste the snippets printed by `session-memory hooks print --shadow` (Phase 1A) and later replace them with `session-memory hooks print` (Phase 1B). After editing `~/.codex/hooks.json`, run Codex `/hooks` to approve **both** `session-memory` and shifted `owner_hooks.py` entries. Leave `~/.codex/config.toml:143-150` (`[[hooks.SessionStart]]` for `codebase-memory-mcp`) untouched.

### Incremental Coding Milestones (Milestone A -> Milestone E)

*   **Milestone A (Core Utils):** `Cargo.toml`, `.cargo/config.toml`, `.gitignore`, `src/lib.rs`, `src/config.rs`, `src/hygiene.rs`, `src/git.rs` -> verify with `CARGO_BUILD_JOBS=2 cargo test --lib`.
*   **Milestone B (Storage & GC):** expose `store` in `src/lib.rs`; add `src/store.rs`, `tests/storage_concurrency.rs`, `tests/lifecycle_gc.rs` -> verify with `CARGO_BUILD_JOBS=2 cargo test --test storage_concurrency --test lifecycle_gc`.
*   **Milestone C (Retrieval & Witnesses):** expose `retrieve` in `src/lib.rs`; add `src/retrieve.rs`, `tests/hygiene_and_witness.rs`, `tests/fixtures/v1_populated.sqlite` -> verify with `CARGO_BUILD_JOBS=2 cargo test --test hygiene_and_witness`.
*   **Milestone D (Adapters, MCP & CLI):** expose `adapters`, `mcp`, `cli` in `src/lib.rs`; add `src/adapters/*`, `src/mcp.rs`, `src/cli.rs`, `src/main.rs`, `tests/adapters_and_mcp.rs`, and hook JSON fixtures -> verify with `CARGO_BUILD_JOBS=2 cargo test --test adapters_and_mcp`.
*   **Milestone E (Build, Install & Cutover):** Release build, `install -m 0755`, `ai-dev-workflow` edits, and Phase 0–2 rollout.

### Verification Plan

*   **Compilation & Install:**
    ```bash
    cd ~/session-memory \
      && CARGO_BUILD_JOBS=2 cargo build --release \
      && mkdir -p ~/.local/bin \
      && install -m 0755 target/release/session-memory ~/.local/bin/session-memory \
      && ~/.local/bin/session-memory --version \
      && ls -lh ~/.local/bin/session-memory
    ```
    Pass criteria: zero warnings, binary size `<=10 MiB`.
*   **Static Analysis & Unit Tests:** `cargo fmt --check`, `CARGO_BUILD_JOBS=2 cargo clippy --all-targets -- -D warnings`, `CARGO_BUILD_JOBS=2 cargo test --lib`.
*   **Coverage:** `CARGO_BUILD_JOBS=2 cargo llvm-cov --summary-only` targeting `>=85%` line coverage across `hygiene.rs`, `store.rs`, `retrieve.rs`, `adapters/`, and `mcp.rs` (fallback if `cargo-llvm-cov` is not installed: run `CARGO_BUILD_JOBS=2 cargo test` and check every case listed in Item 14).
*   **Resource & Latency Gate:**
    1. Place `tests/fixtures/v1_populated.sqlite` at `$TMP_XDG/session-memory/workspaces/<ws_id>/memory.db` (where `<ws_id>` is the first 8 bytes of SHA-256 of the fixture JSON's canonical `cwd` as 16 lowercase hex chars).
    2. Run `/usr/bin/time -v env XDG_DATA_HOME="$TMP_XDG" ~/.local/bin/session-memory hook <claude|codex|agy> <start|stop> < tests/fixtures/<fixture>.json` and confirm `Maximum resident set size <= 15360` KiB (`15 MiB`), wall-clock `<=150 ms` on `start`, and `<=250 ms` on `stop`.
    3. Run `printf '%s\n%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"bench","version":"0"}}}' '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"memory_search","arguments":{"query":"快取"}}}' | /usr/bin/time -v env XDG_DATA_HOME="$TMP_XDG" ~/.local/bin/session-memory mcp` and confirm `Maximum resident set size <= 15360` KiB.
*   **Numbered Cross-Harness Smoke Test (Phase 1B):**
    1. Call MCP `memory_handoff` in Claude Code -> returns success without `isError`.
    2. Start fresh `agy` session -> Turn 1 `PreInvocation` injects `<=500` tokens containing the handoff; Turn 2 `PreInvocation` returns `{}`.
    3. Start fresh Codex session -> Turn 1 `SessionStart` injects the same handoff.
    4. Run `git status --porcelain` in the repo -> empty output.
    5. Run `session-memory trace --last` and `session-memory doctor --verify` -> zero errors.
    6. Run `SESSION_MEMORY_DISABLED=1 ~/.local/bin/session-memory hook claude start < tests/fixtures/claude_start.json` -> empty output and exit `0`.
*   **Decommission Check (Phase 0):**
    1. Record baseline `free -h` before Phase 0.
    2. Confirm Hindsight listener is stopped: `ss -tlnp | grep -E ':8888\b'` empty (port `8888` configured in `~/.hindsight/coding-agent.json:3` `apiUrl`).
    3. If Open Question 1 confirms `qdrant` is unused and it is removed via `docker compose -p workflow up -d --remove-orphans`, verify `n8n` workflows still run and compare `free -h` available memory against the Phase 0 baseline.

--------------------------------------------------------------------------------

*Drafted with EGM*

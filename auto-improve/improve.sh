#!/usr/bin/env bash
# auto-improve: one autonomous improvement PR per run, using `claude -p` on the claude.ai subscription.
#   1. plan    — Opus 5.5 (high), read-only: picks ONE task (or hunts a bug) and rates it easy/medium/hard
#   2. execute — model chosen by difficulty (see pick_executor); TDD + commit
#   3. script  — independent test run, push auto/<ts>, open PR
#   4. merge   — automatically when automerge_blockers finds nothing; otherwise the PR waits for a human
# Runs continuously (n8n triggers every few minutes): touch PAUSE to stop; idle/failing repos cool down.
# Usage: improve.sh <destiny-calculator|stockMCP|multi-agents|gitMCPApplication>
# stdout: exactly one JSON summary line (read by n8n). Real runs log to logs/; quiet skips don't.
set -euo pipefail
# Fixed PATH (SSH forced commands get no login shell), plus every nvm node bin, newest first: `node` is the newest
# (tests that drive JS skip without it); global CLIs installed under an older version, e.g. prettier for multi-agents'
# pre-commit hook, are still found (without it the docs commit fails and the worktree reset discards the manuals).
NODE_BINS="$(ls -d "$HOME"/.nvm/versions/node/*/bin 2>/dev/null | sort -rV | paste -sd: || true)"
export PATH="$HOME/.local/bin:${NODE_BINS:+$NODE_BINS:}/usr/local/bin:/usr/bin:/bin"
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN # never bill the API; use the subscription login
# Unattended runs stay out of Hindsight memory: its hooks and MCP server read this file instead of
# ~/.hindsight/coding-agent.json. (Path/bank opt-outs can't work: worktrees inherit the main checkout's bank.)
export HINDSIGHT_CONFIG="$(cd "$(dirname "$0")" && pwd)/hindsight-off.json"
# context-mode and TokenEconomizer are for interactive sessions only (owner, 2026-12-16): unattended runs keep
# the behaviour the pipeline was measured with. TE_DISABLE also reaches agy's TokenEconomizer hooks.
export TE_DISABLE=1
export SESSION_MEMORY_DISABLED=1 # unattended runs stay out of interactive session-memory stores
PLUGINS_OFF='{"enabledPlugins":{"context-mode@context-mode":false,"tokeneconomizer@tokeneconomizer":false,"impeccable@impeccable":false}}'

PLAN_MODEL="claude-opus-5-5"; PLAN_EFFORT="high"
REVIEW_MODEL="claude-opus-5-5"; REVIEW_EFFORT="high" # adversarial AI review before any auto-merge
COORD_MODEL="claude-opus-5-5"; COORD_EFFORT="high" # product lead: steers direction via issues after every PR
TRANSLATE_MODEL="claude-haiku-5-5"; TRANSLATE_EFFORT="medium" # syncs README_<lang>.md from README.md (user, 2026-12-05)
MAX_OPEN_COORD_ISSUES=5 # the coordinator may open new issues only while fewer [協調者] issues are open
IDEAS_EVERY_RUNS=20 # feature brainstorm + issue consolidation every N model-using runs per repo (owner, 2026-12-20)
MAX_WAITING_IDEAS=2 # no new brainstorm while this many [協調者][構想] issues still wait for the owner's 「核准」
HUMANIZER_MD="$(ls "$HOME"/.claude/plugins/cache/humanizer/humanizer/*/SKILL.md 2>/dev/null | sort -V | tail -1 || true)"
CONVERGE_AFTER=3 # planner NO_CHANGE answers in a row (each probing other modules) that mean "converged" (user, 2026-12-06)
MAX_RUNS_PER_DAY=9 # per repo (user, 2026-12-06: repos no longer share the cap); only runs that reach a model count
pick_executor() { # <difficulty> -> sets EXEC_MODEL / EXEC_EFFORT (never Fable)
  case "$1" in
    easy)   EXEC_MODEL="claude-sonnet-5-5"; EXEC_EFFORT="medium" ;;
    medium) EXEC_MODEL="claude-sonnet-5-5"; EXEC_EFFORT="high" ;;
    hard)   EXEC_MODEL="claude-opus-5-5";   EXEC_EFFORT="high" ;;
    *) return 1 ;;
  esac
}
pick_roles() { # <difficulty> <coder: claude|agy> -> CODER / TESTER = (backend model effort). The planner picks the coder
  # per task and the other family writes the independent tests (user, 2026-12-05). Any model but the top tier:
  # no Fable, no Gemini 4 Carbon, no xhigh; effort rises with difficulty. Gemini tiers, weakest and cheapest first:
  # Helium (replaced Hydrogen 2026-12-18; owner: 「換成 gemini-helium-high」) < Neon (the best of them at coding) < Carbon.
  local agy_coder agy_tester
  pick_executor "$1" || return 1 # the Claude model for this difficulty; it also writes the docs
  case "$1" in
    easy)   agy_coder="gemini-4-neon-medium"; agy_tester="gemini-helium-high" ;;
    medium) agy_coder="gemini-4-neon-high";   agy_tester="gemini-4-neon-medium" ;;
    hard)   agy_coder="gemini-4-neon-high";   agy_tester="gemini-4-neon-high" ;;
  esac
  if [ "$2" = agy ]; then
    CODER=(agy "$agy_coder" -); TESTER=(claude "$EXEC_MODEL" "$EXEC_EFFORT")
  else
    CODER=(claude "$EXEC_MODEL" "$EXEC_EFFORT"); TESTER=(agy "$agy_tester" -)
  fi
  local left; left="$(agy_weekly_left)"
  if [ -n "$left" ] && [ "$left" -lt "$AGY_MIN_WEEKLY" ]; then # keep runs going on Claude until the weekly reset
    local other="claude-opus-5-5"; [ "$EXEC_MODEL" = claude-opus-5-5 ] && other="claude-sonnet-5-5"
    CODER=(claude "$EXEC_MODEL" "$EXEC_EFFORT"); TESTER=(claude "$other" "$EXEC_EFFORT") # tests by another model
    echo "== agy Gemini weekly quota ${left}% < ${AGY_MIN_WEEKLY}%: coder and tester run on Claude"
  fi
}
AGY_MIN_WEEKLY=10 # % of agy's Gemini weekly limit below which Gemini stages go to Claude (user, 2026-12-09: 「可以」)
agy_weekly_left() { # Gemini weekly limit remaining in %; empty when agy can't tell (then nothing changes)
  timeout 60 "${AGY_BIN:-agy}" usage 2>/dev/null |
    awk -F'\t' '$1 == "Gemini Models" && $2 == "Weekly Limit Remaining" { sub("%", "", $3); print $3 + 0; exit }' || true
}
label() { if [ "$1" = agy ]; then echo "agy $2"; else echo "$2/$3"; fi; } # <backend> <model> <effort>

# Per-stage model settings (owner, 2026-12-19; stage_config.py, set from the n8n page). Read once per run, so a change
# made mid-run waits for the next run. Nothing set, or an unreadable file, keeps every stage on its default below.
declare -A STAGE_SET=() PICK=() DEF=()
declare -A STAGE_ZH=([plan]=規劃 [exec]=實作 [tester]=測試 [docs]=文件 [translate]=翻譯 [review]=審查 [coord]=協調者)
STAGE_NOTES="" # what the settings changed this run; appended to MODELS, so a run with nothing set reads as before
stage_note() { STAGE_NOTES+="；$1"; echo "== stage config: $1"; }
load_stage_choices() {
  local stage rest
  while read -r stage rest; do
    if [ "$stage" = warning ]; then echo "== stage config: $rest"; else STAGE_SET[$stage]="$rest"; fi
  done < <(python3 -I "$HERE/stage_config.py" all 2>/dev/null || true)
}
apply_choice() { # <stage> <backend> <model> <effort> (this run's default) -> PICK[stage], DEF[stage] = "backend model effort"
  local stage="$1" b m e d decided cmd input left
  DEF[$stage]="$2 $3 $4"; PICK[$stage]="$2 $3 $4"
  read -r b m e d <<<"${STAGE_SET[$stage]:-default - - -}"
  if [ "$b" = default ]; then return 0; fi
  if [ "$b" = agy ]; then
    left="$(agy_weekly_left)"
    if [ -n "$left" ] && [ "$left" -lt "$AGY_MIN_WEEKLY" ]; then
      stage_note "${STAGE_ZH[$stage]} 設定 agy $m，但 Gemini 週額度剩 ${left}%，改用預設"; return 0
    fi
  fi
  if [ "$e" = auto ]; then # Decision 1 or 2 picks medium or high; when it can't answer, the stage's default effort
    case "$stage" in
      plan) cmd=plan-effort; input="$open_json" ;;
      review) cmd=review-effort; input="$(git diff "origin/$BASE...HEAD")" ;;
      *) cmd=task-effort; input="$PLAN" ;;
    esac
    if decided="$(DECISION_MODEL="$d" python3 -I "${DECISION_PY:-$HERE/decision.py}" "$cmd" <<<"$input")"; then
      e="$(sed -n 1p <<<"$decided")"; echo "== $stage effort $e: $(sed -n 2p <<<"$decided")"
    else
      e="$4"; case "$e" in low | medium | high) ;; *) e=high ;; esac
    fi
  fi
  if [ "$b" = agy ]; then PICK[$stage]="agy $m-$e -"; else PICK[$stage]="claude $m $e"; fi
  stage_note "${STAGE_ZH[$stage]} 依設定用 $(label ${PICK[$stage]})"
}
# How a CLI fails before doing anything (checked 2026-12-19 with an unknown model): claude exits 1 with "is_error": true
# and "duration_api_ms": 0; agy exits 1 with "status": "ERROR" and an empty "conversation_id". A quota refusal is assumed
# to look the same. A timeout (124), a commit or an edit means the stage ran: no second try.
did_not_start() { # <rc> <json_out> <HEAD before>
  [ "$1" -ne 124 ] && [ "$(git rev-parse HEAD)" = "$3" ] && [ -z "$(git status --porcelain)" ] || return 1
  python3 -c '
import json, sys
rc = int(sys.argv[2])
try:
    d = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    sys.exit(0 if rc else 1)
started = (d.get("duration_api_ms") or 0) > 0 or bool(d.get("conversation_id"))
failed = rc != 0 or d.get("is_error") or d.get("status") == "ERROR"
sys.exit(0 if failed and not started else 1)' "$2" "$1"
}
run_stage() { # <stage> <mode> <timeout> <template> <json_out> — runs PICK[stage]; a pinned pick that could not start
  local rc=0 before b m e # runs once more on the default (DEF[stage]), and the PR footer says so
  before="$(git rev-parse HEAD)"
  read -r b m e <<<"${PICK[$1]}"
  run_agent "$b" "$2" "$m" "$e" "$3" "$4" "$5" || rc=$?
  if [ "${PICK[$1]}" != "${DEF[$1]}" ] && did_not_start "$rc" "$5" "$before"; then
    stage_note "${STAGE_ZH[$1]} $(label "$b" "$m" "$e") 沒跑起來，改用預設 $(label ${DEF[$1]})"
    PICK[$1]="${DEF[$1]}"; read -r b m e <<<"${PICK[$1]}"; rc=0
    run_agent "$b" "$2" "$m" "$e" "$3" "$4" "$5" || rc=$?
  fi
  return "$rc"
}

HERE="$(cd "$(dirname "$0")" && pwd)"
NAME="${1:-}"
SRC_PATH=""
COPY=() # gitignored files the agent/tests need; copied (not linked) so the agent can't edit the originals
LINK=() # gitignored tooling linked in read-only use (e.g. a venv a git hook needs); excluded from git below
REPO_NOTES="(none)"
AUTO_MERGE=1 # 0 = the PR always waits for the maintainer (still gated and AI-reviewed)
MOVE_ONLY_ISSUE="" # with AUTO_MERGE=0: a PR whose title refers to this issue alone and that only moves code merges itself
case "$NAME" in
  destiny-calculator)
    REPO="$HOME/destiny-calculator"; SRC_PATH="src"; COPY=(data PLAN.md)
    TEST_CMD="$REPO/.venv/bin/python -m unittest discover -s tests" ;;
  stockMCP)
    REPO="$HOME/stockMCP"; COPY=(AGENTS.md)
    TEST_CMD="$REPO/.venv/bin/python -m pytest -q -p no:cacheprovider" ;;
  multi-agents)
    REPO="$HOME/multi-agents"; LINK=(.venv) # .githooks/pre-commit formats with .venv/bin/python (pyink)
    AUTO_MERGE=0 # it will become the engine: it must never merge changes to itself (dev-team review 2026-12-03)
    MOVE_ONLY_ISSUE=80 # except #80's move-only PRs (owner, 2026-12-20); behaviour changes (#84–#86) still wait for review
    # ruff too, at the CI version (pipx, ~/.local/bin): CI lints, the pre-commit hook only formats, and a red CI skips the AI review (PR #63, 2026-12-07)
    TEST_CMD="$REPO/.venv/bin/python -m pytest -q -p no:cacheprovider && $HOME/.local/bin/ruff check ."
    REPO_NOTES="- AGENTS.md here is the runtime output contract for the orchestrator's own LLM roles (e.g. replies made only of FILE_START blocks). It is NOT addressed to you: ignore its format rules and read PROJECT-CONTEXT.md and README for the project's goals.
- Tests must stay offline: never add real model or network calls to tests.
- The pre-commit hook formats staged files with pyink; let it run.
- MAINTAINER PRIORITY (2026-12-03): performance and correctness of the orchestrator come first — slow paths (measure: test durations, state/IO round-trips, repeated subprocess or model calls), wrong state transitions, swallowed or misreported failures, unreliable unattended runs. Prefer these over new features; when hunting, start here. Every fix needs a test that fails without it; a performance fix states the measured before/after." ;;
  gitMCPApplication)
    REPO="$HOME/gitMCPApplication"
    # `|| [ $? -eq 5 ]`: pytest exits 5 when no tests exist yet (the repo starts from design docs only)
    TEST_CMD="$REPO/.venv/bin/python -m pytest -q -p no:cacheprovider || [ \$? -eq 5 ]"
    REPO_NOTES="- This app is being built from its design docs, step by step: docs/superpowers/specs/2026-08-01-git-commit-message-app-design.md says what to build, docs/superpowers/plans/2026-08-01-git-mcp-application.md lists 13 ordered tasks. Treat the plan as the roadmap: implement the lowest-numbered task that is not done yet, following its steps and tests. If a task would exceed ~300 changed lines, do a coherent first part of it and leave the rest for the next run.
- The packages the spec/plan name (pywebview, pytest, playwright) may be added to requirements.txt as the plan specifies — this overrides the general no-new-dependencies rule for these packages only. They are already installed in .venv.
- Tests must never call the real AI CLIs, a real git remote or the network: mock subprocess or use local fixtures (scratch repo, local bare remote), as the spec requires.
- Ignore .ai-company-*/ directories: an earlier orchestrator draft, not part of the codebase." ;;
  video-dubbing) # added 2026-12-07 (user: 「video-dubbing 也加入改善計畫」); public repo
    REPO="$HOME/video-dubbing"
    TEST_CMD="$REPO/.venv/bin/python -m pytest -q -p no:cacheprovider && node --test tests/*.test.mjs"
    REPO_NOTES="- Local video dubbing: faster-whisper ASR, a local Ollama model for translation, CosyVoice 3 TTS in its own .venv-cosyvoice, ffmpeg; Gradio UI (app.py) and live captions (live/, live_bar.py).
- Tests must never load real models, call a real Ollama, start CosyVoice, use the GPU, download weights or need ffmpeg: mock them, as the existing tests do. The models/, vendor/, data/ and .venv-cosyvoice/ folders are not available to you or the tests.
- README.md is Traditional Chinese (Taiwan usage); README.en.md and README.ja.md are its translations.
- Personal media or transcripts never go into the repo: it is public." ;;
  session-memory) # added 2026-12-20 (user: 「加入session-memory改善」); public repo, Rust
    REPO="$HOME/session-memory"
    # no shared CARGO_TARGET_DIR: tests bake their worktree path in (env!("CARGO_MANIFEST_DIR")); a fresh build + tests takes ~25 s
    export PATH="$HOME/.cargo/bin:$PATH" CARGO_BUILD_JOBS=2
    # tests drop the switch this script exports to keep agents out of the live store: it turns the MCP tools off (2026-12-20)
    TEST_CMD="cargo fmt --check && cargo clippy -q --all-targets -- -D warnings && env -u SESSION_MEMORY_DISABLED cargo test -q"
    REPO_NOTES="- A local memory store shared by coding-agent harnesses (Claude Code, Codex, agy): hooks, a stdio MCP server, a CLI, SQLite with FTS5. GLOSSARY.md defines the project's terms; use them.
- Open issues #1–#5 are the owner's architecture plan (work them in order #1 → #2 → #3; #1 records owner decisions). Prefer them over new ideas.
- Tests must never touch the real store or real harness config: point XDG_DATA_HOME and HOME at tempfile dirs, as the existing tests do. Never run the installed ~/.local/bin/session-memory.
- This pipeline exports SESSION_MEMORY_DISABLED=1, which some tests inherit and then fail: run tests as \`env -u SESSION_MEMORY_DISABLED cargo test\`. Making each test clear SESSION_MEMORY_* itself (env_remove) is a welcome fix.
- Hooks must always exit 0 and stay fast (150 ms budget): a failing hook must never break a harness.
- Keep every .rs file under 800 lines. Fixtures hold no real transcripts or personal data: the repo is public.
- Merging does not deploy: the owner rebuilds and installs the binary by hand." ;;
  *) echo '{"status":"error","detail":"usage: improve.sh <destiny-calculator|stockMCP|multi-agents|gitMCPApplication|video-dubbing|session-memory>"}'; exit 2 ;;
esac

TS="$(date +%Y%m%d-%H%M%S)"
STATE="$HOME/.cache/auto-improve"
LOGDIR="$HERE/logs"
mkdir -p "$STATE" "$LOGDIR"
LOG="$LOGDIR/$NAME-$TS.log"
LOGGING=0 # becomes 1 once the run passes the quiet gates below and gets its own log file
BRANCH="auto/$TS"
WT="$STATE/wt-$NAME-$TS"
COOLDOWN_FILE="$STATE/$NAME.cooldown-until" # epoch seconds; n8n triggers every few minutes (continuous mode)
RUNS_FILE="$STATE/runs-$NAME-$(date +%F)" # this repo's model-using runs today, for MAX_RUNS_PER_DAY
CONVERGE_DIR="$STATE" # dry runs (smoke-test.sh) keep their own streak and never touch the real one
if [ "${DRY_RUN:-0}" = 1 ]; then CONVERGE_DIR="${SMOKE_STATE:-$LOGDIR/dry-run-state}"; mkdir -p "$CONVERGE_DIR"; fi
STREAK_FILE="$CONVERGE_DIR/$NAME.no-change-streak" # planner NO_CHANGE answers in a row
CONVERGED_FILE="$CONVERGE_DIR/$NAME.converged"     # written at CONVERGE_AFTER; the repo is skipped until it is removed
NOTES_FILE="$HERE/notes/$NAME.md" # the repo's research notebook: what was probed, found, tried
if [ "${DRY_RUN:-0}" = 1 ]; then NOTES_FILE="$LOGDIR/$NAME-$TS.notes-preview.md"; fi
RUN_NOTES=""; COORD_NOTES=""; COORD_CAN_OPEN=no
REVIEW_VERDICT="(not reviewed)"; REVIEW_TEXT=""

exec 3>&1 >/dev/null 2>&1 # fd 3 = caller's stdout, reserved for the summary line; gate noise is dropped
summary() { # <status> [pr_url] [detail] — one JSON line to the caller (n8n), and the same line into the log
  local line logref=""
  if [ "$LOGGING" = 1 ]; then logref="$LOG"; fi
  line="$(python3 -c 'import json,sys; k=("repo","status","pr_url","detail","log"); print(json.dumps(dict(zip(k,sys.argv[1:])),ensure_ascii=False))' \
    "$NAME" "$1" "${2:-}" "${3:-}" "$logref")"
  echo "$line" >&3
  if [ "$LOGGING" = 1 ]; then
    echo "== result $line"
    record_notes "$1" "${2:-}" "${3:-}"
  fi
  case "$1" in # back off so an idle or failing repo doesn't burn quota on every trigger
    no_change) cooldown "6 hours" ;;
    error | tests_failed | baseline_failed) cooldown "1 hour" ;;
  esac
}
cooldown() { if [ "${DRY_RUN:-0}" != 1 ]; then date -d "+$1" +%s >"$COOLDOWN_FILE"; fi; }
record_notes() { # <status> <url> <detail> — one notebook entry per real run: planner's findings + outcome
  mkdir -p "$(dirname "$NOTES_FILE")"
  {
    printf '\n## %s · %s\n' "$(date '+%F %H:%M')" "$1"
    if [ -n "$RUN_NOTES" ]; then printf '%s\n' "$RUN_NOTES"; fi
    printf -- '→ %s %s\n' "$2" "$3"
    if [ -n "$COORD_NOTES" ]; then printf '%s\n' "$COORD_NOTES"; fi
  } >>"$NOTES_FILE"
}
trap 'summary error "" "failed at line $LINENO (see log)"' ERR

# Quiet gates: no log file for these, or continuous triggering would flood logs/.
if [ "${DRY_RUN:-0}" != 1 ] && [ -e "$HERE/PAUSE" ]; then
  summary skipped "" "paused — rm $HERE/PAUSE to resume"; exit 0
fi
if [ -f "$CONVERGED_FILE" ]; then
  summary skipped "" "converged on $(cat "$CONVERGED_FILE") — rm $CONVERGED_FILE to resume"; exit 0
fi
if [ "${DRY_RUN:-0}" != 1 ] && [ -f "$COOLDOWN_FILE" ] && [ "$(date +%s)" -lt "$(cat "$COOLDOWN_FILE")" ]; then
  summary skipped "" "cooling down until $(date -d "@$(cat "$COOLDOWN_FILE")" '+%m-%d %H:%M')"; exit 0
fi
# ponytail: one global lock, so runs never overlap and burn subscription quota in parallel
exec 9>"$STATE/lock"
if ! flock -n 9; then summary skipped "" "another auto-improve run is in progress"; exit 0; fi
if [ "${DRY_RUN:-0}" != 1 ] && [ "$(cat "$RUNS_FILE" 2>/dev/null || echo 0)" -ge "$MAX_RUNS_PER_DAY" ]; then
  summary skipped "" "daily cap reached: $MAX_RUNS_PER_DAY runs of $NAME today (MAX_RUNS_PER_DAY, per repo); continues tomorrow"; exit 0
fi

cd "$REPO"
git fetch --quiet origin
BASE="$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)" # local origin/HEAD may be unset
PUBLIC_REPO=1 # unknown visibility counts as public: the privacy check (step 5) then runs
if [ "$(gh repo view --json visibility -q .visibility 2>/dev/null || true)" = PRIVATE ]; then PUBLIC_REPO=0; fi
export PUBLIC_REPO GH_POST="$HERE/gh-post"

open_auto="$(gh pr list --state open --json headRefName -q '[.[] | select(.headRefName | startswith("auto/"))] | length')"
if [ "${DRY_RUN:-0}" != 1 ] && [ "$open_auto" -gt 0 ]; then summary skipped "" "an auto/ PR is still open; review it first"; exit 0; fi

exec >>"$LOG" 2>&1
LOGGING=1

IN_PROGRESS="$(
  for b in $(git for-each-ref --format='%(refname:short)' refs/heads); do
    case "$b" in auto/*) continue ;; esac
    git log --format="- [branch $b] %s" "origin/$BASE..$b"
  done
  git status --short | sed 's/^/- [uncommitted] /'
)"
[ -n "$IN_PROGRESS" ] || IN_PROGRESS="(none)"

cleanup() { # the local branch is never needed afterwards: pushed work lives on origin
  git -C "$REPO" worktree remove --force "$WT" 2>/dev/null || true
  [ "${KEEP_BRANCH:-0}" = 1 ] || git -C "$REPO" branch -D "$BRANCH" 2>/dev/null || true # kept when the privacy check held it back
  # the worktree's codebase-memory index is useless once the worktree is gone (owner, 2026-12-16: 256 of them, 3.5 GB)
  codebase-memory-mcp cli delete_project --project "$(sed 's|^/||; s|/|-|g' <<<"$WT")" >/dev/null 2>&1 || true
}
trap cleanup EXIT
git worktree add --quiet -b "$BRANCH" "$WT" "origin/$BASE"
for f in "${COPY[@]}"; do
  if [ -e "$REPO/$f" ]; then cp -a "$REPO/$f" "$WT/$f"; fi
done
EXCLUDE="$(git rev-parse --path-format=absolute --git-common-dir)/info/exclude"
for f in "${LINK[@]}"; do
  if [ -e "$REPO/$f" ]; then ln -s "$REPO/$f" "$WT/$f"; fi
  mkdir -p "$(dirname "$EXCLUDE")"
  grep -qxF "/$f" "$EXCLUDE" 2>/dev/null || echo "/$f" >>"$EXCLUDE" # a symlink dodges "dir/" ignore rules
done
# Byproducts of running Python and its tests: the commits below use `git add -A`, and a repo without a .gitignore
# would get them committed (gitMCPApplication PR #5, 2026-12-06: six __pycache__/*.pyc files).
mkdir -p "$(dirname "$EXCLUDE")"
for f in "__pycache__/" "*.py[cod]" ".pytest_cache/"; do grep -qxF "$f" "$EXCLUDE" 2>/dev/null || echo "$f" >>"$EXCLUDE"; done
cd "$WT"
if [ -n "$SRC_PATH" ]; then export PYTHONPATH="$WT/$SRC_PATH"; fi # beat the editable install pointing at $REPO

# Baseline gate: if origin/$BASE itself is red or too slow, no change could be verified, so spend no model quota.
BASELOG="$LOGDIR/$NAME-$TS.baseline.txt"
rc=0; timeout 15m bash -c "$TEST_CMD" >"$BASELOG" 2>&1 || rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -ne 124 ]; then # one rerun, as for the independent run: a flaky test on master
  mv "$BASELOG" "${BASELOG%.txt}.first.txt"     # must not cost the run and an hour of cooldown (2026-12-05)
  rc=0; timeout 15m bash -c "$TEST_CMD" >"$BASELOG" 2>&1 || rc=$?
fi
if [ "$rc" -ne 0 ]; then
  summary baseline_failed "" "tests on origin/$BASE fail (twice) or exceed 15 min before any change (see $BASELOG)"
  exit 0
fi
export REPO BRANCH BASE TEST_CMD IN_PROGRESS REPO_NOTES DIFFICULTY="" PLAN=""
# standing rules: read in full by every stage, unlike the notebook (only its last 150 lines reach the planner)
RULES="$(cat "$HERE/notes/_owner.rules.md" "$HERE/notes/$NAME.rules.md" 2>/dev/null || true)"
export RULES="${RULES:-(none yet)}"

READ_TOOLS=("Read" "Glob" "Grep" "TodoWrite" "mcp__codebase-memory-mcp"
  "Bash(git status:*)" "Bash(git diff:*)" "Bash(git log:*)" "Bash(git show:*)"
  "Bash(gh issue list:*)" "Bash(gh issue view:*)" "Bash(gh pr list:*)" "Bash(gh pr view:*)"
  "Bash($REPO/.venv/bin/python:*)" "Bash(ls:*)" "Bash(cat:*)" "Bash(grep:*)" "Bash(find:*)" "Bash(wc:*)"
  "Bash($HOME/.local/bin/ruff check:*)" "Bash(ruff check:*)" # multi-agents' TEST_CMD lints: denied ruff = no commit (2026-12-08)
  "Bash(cargo test:*)" "Bash(cargo check:*)" "Bash(cargo build:*)" "Bash(cargo clippy:*)" "Bash(cargo fmt --check:*)" "Bash(env -u SESSION_MEMORY_DISABLED cargo test:*)") # session-memory's TEST_CMD

render_prompt() { python3 -c 'import os,string,sys; print(string.Template(open(sys.argv[1]).read()).safe_substitute(os.environ))' "$1"; }
run_claude() { # <plan|exec|fix|tester|docs|translate|review|coord> <model> <effort> <timeout> <template> <json_out>
  local mode="$1" model="$2" effort="$3" limit="$4" tmpl="$5" out="$6" prompt rc=0 perm="default"
  # no subagents (could pick other models, e.g. Fable), no skills (e.g. archify pages), no session-memory
  local -a tools=("${READ_TOOLS[@]}") deny=("Agent" "Workflow" "NotebookEdit" "Skill" "mcp__session-memory")
  case "$mode" in
    exec | fix | docs | translate) tools+=("Edit" "Write" "Bash(git add:*)" "Bash(git mv:*)" "Bash(git commit:*)" "Bash(cargo fmt:*)"); perm="acceptEdits" ;;
    tester) tools+=("Edit" "Write"); perm="acceptEdits" ;; # leaves its tests uncommitted: the script keeps only test files
    coord) # reads code; writes only GitHub issues/comments (never in a dry run)
      deny+=("Edit" "Write")
      if [ "${DRY_RUN:-0}" != 1 ]; then
        # writes only through gh-post, which runs the privacy check first (user, 2026-12-14)
        tools+=("Bash($GH_POST issue comment:*)" "Bash($GH_POST issue close:*)" "Bash($GH_POST pr comment:*)")
        if [ "$COORD_CAN_OPEN" = yes ]; then tools+=("Bash($GH_POST issue create:*)"); fi
      fi ;;
    *) deny+=("Edit" "Write") ;;
  esac
  prompt="$(render_prompt "$tmpl")"
  echo "== $mode: $model/$effort start $(date -Is)"
  timeout "$limit" "${CLAUDE_BIN:-claude}" -p "$prompt" --model "$model" --effort "$effort" --permission-mode "$perm" \
    --output-format json --settings "$PLUGINS_OFF" --allowedTools "${tools[@]}" --disallowedTools "${deny[@]}" >"$out" || rc=$?
  echo "== $mode end $(date -Is) rc=$rc"
  return "$rc"
}
AGY_DENY='{"permissions":{"deny":["command(git push)","command(gh)","command(curl)","command(wget)","command(ssh)","command(scp)","command(sudo)","command(docker)","command(agy)","command(claude)","command(codex)"]}}'
# plan, review and coord on agy (owner, 2026-12-19: 全部開放): no command at all and no file writes, like the Claude
# read-only stages. Proved 2026-12-19 with real agy (gemini-4-hydrogen-low) and a fake gh first on PATH: a file edit, a
# new file, gh issue create, gh api -X POST, sh -c 'gh ...', gh by absolute path, python writing a file and git commit
# were all refused, while a permissive control did edit and did call gh. The deny rules alone did it (agy's --mode plan
# has no effect together with --disable-slash-commands, so it is not used). improve.sh hands these stages the GitHub data their prompts would fetch (agy_readonly_context), and
# coord_actions.py posts the coordinator's actions under the same limits the Claude coordinator has.
AGY_READONLY='{"permissions":{"deny":["command(*)","write_file(*)"]}}'
AGY_MAX_PROMPT=120000 # bytes: Linux caps one argument at 128 KiB (MAX_ARG_STRLEN) and agy takes the prompt as -p
stage_pinned() { local s="${STAGE_SET[$1]:-default}"; [ "${s%% *}" != default ]; } # <stage>: the owner picked a model
agy_readonly_context() { # <plan|review|coord> — what the stage's steps would fetch with commands it may not run here
  echo "## This run has no shell"
  echo "You cannot run any command or write any file in this run; your file reading tools still work. Skip every step that says to run a command: what those commands would print is below."
  case "$1" in
    plan)
      echo "### gh issue list --state open --limit 20"
      gh issue list --state open --limit 20 --json number,title,body 2>&1 | head -c 25000 || true
      echo "### gh pr list --state all --limit 30"
      gh pr list --state all --limit 30 --json number,title,state,headRefName,url 2>&1 | head -c 12000 || true
      echo "### Comments on the 5 latest auto/ PRs"
      local n
      for n in $(gh pr list --state all --limit 30 --json number,headRefName -q '[.[]|select(.headRefName|startswith("auto/"))|.number][:5][]' 2>/dev/null || true); do
        echo "#### PR #$n"; gh pr view "$n" --json comments -q '.comments[].body' 2>&1 | head -c 4000 || true
      done ;;
    review)
      echo "### git log --stat origin/$BASE..HEAD"; git log --stat "origin/$BASE..HEAD" | head -c 8000 || true
      echo "### git diff origin/$BASE...HEAD"; git diff "origin/$BASE...HEAD" | head -c 60000 || true
      echo "(The test command already passed; you cannot re-run it here.)" ;;
    coord)
      echo "### gh pr list --state all --limit 15"
      gh pr list --state all --limit 15 --json number,title,state,headRefName,mergedAt 2>&1 | head -c 12000 || true
      echo "### gh issue list --state all --limit 50"
      gh issue list --state all --limit 50 --json number,title,state,author 2>&1 | head -c 25000 || true
      echo "### Posting without \$GH_POST"
      echo "You cannot post. After ACTIONS, end your final reply with one more line listing every GitHub action, which the pipeline posts under the same limits:"
      echo 'ACTIONS_JSON: [{"op":"issue_create","title":"[協調者] ...","body":"..."},{"op":"issue_comment","number":12,"body":"..."},{"op":"pr_comment","number":5,"body":"..."},{"op":"issue_close","number":7,"comment":"..."}]'
      echo "All on that one line; write ACTIONS_JSON: [] when there is nothing to post." ;;
  esac
  true
}
run_agy() { # <mode> <model> <timeout> <template> <json_out> — Antigravity CLI. Headless agy ends its turn on any command
  # that is not allow-listed, so prompts are skipped and these deny rules (which still apply) hold back pushing, GitHub,
  # network tools, sudo, docker and other agents. Its terminal sandbox stays off: it broke 5 multi-agents tests and stopped
  # neither writes outside the worktree nor network access (tested 2026-12-05). Same trust as the Claude stages' python.
  local mode="$1" model="$2" limit="$3" tmpl="$4" out="$5" prompt rc=0 settings="$AGY_DENY" before="" room
  prompt="$(render_prompt "$tmpl")"
  case "$mode" in
    plan | review | coord)
      settings="$AGY_READONLY"; before="$(git rev-parse HEAD)"
      room=$((AGY_MAX_PROMPT - $(printf '%s' "$prompt" | wc -c))); [ "$room" -gt 2000 ] || room=2000
      prompt+=$'\n\n'"$(agy_readonly_context "$mode" | head -c "$room" || true)" ;;
  esac
  echo "== $mode: agy $model start $(date -Is)"
  timeout "$limit" "${AGY_BIN:-agy}" -p "$prompt" --model "$model" --dangerously-skip-permissions \
    --disable-slash-commands --settings "$settings" --output-format json </dev/null >"$out" || rc=$?
  echo "== $mode end $(date -Is) rc=$rc"
  if [ -n "$before" ] && { [ -n "$(git status --porcelain)" ] || [ "$(git rev-parse HEAD)" != "$before" ]; }; then
    echo "== agy $mode left changes; reverted" # a read-only stage must leave the worktree as it found it
    git reset --hard --quiet "$before" && git clean -fdq
  fi
  return "$rc"
}
run_agent() { # <claude|agy> <mode> <model> <effort> <timeout> <template> <json_out>
  if [ "$1" = agy ]; then run_agy "$2" "$3" "$5" "$6" "$7"; else run_claude "$2" "$3" "$4" "$5" "$6" "$7"; fi
}
result_of() { # final text of a claude ("result") or agy ("response") JSON reply
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("result") or d.get("response") or "")' "$1" 2>/dev/null || true
}
commit_leftovers() { # <message> — agy may leave edits uncommitted; commit them (a formatting hook may fail the first try)
  git add -A
  if git diff --cached --quiet; then return 0; fi
  git commit -q -m "$1" || { git add -A && git commit -q -m "$1"; } || echo "== commit of leftover edits failed"
}
ideas_waiting() { # open [協調者][構想] issues the repo owner has not approved, as "#12 #15"; fails if GitHub cannot be read
  local owner
  owner="$(gh repo view --json owner -q .owner.login)" || return 1
  # approved = the repo owner commented a message starting with 核准 (so 不核准 does not count)
  OWNER_LOGIN="$owner" gh issue list --state open --limit 50 --search "構想 in:title" --json number,title,comments --jq '
    [.[] | select(.title | startswith("[協調者][構想]"))
         | select([.comments[] | select(.author.login == $ENV.OWNER_LOGIN and (.body | ltrimstr(" ") | ltrimstr("\n") | startswith("核准")))] | length == 0)
         | "#\(.number)"] | join(" ")'
}
open_ideas() { # Gemini Decision picks from the coordinator's IDEAS_JSON; each pick becomes an issue the owner approves or not
  local reply cands picked n title body
  reply="$(result_of "$LOGDIR/$NAME-$TS.coord.json")"
  cands="$(sed -n 's/^IDEAS_JSON: *//p' <<<"$reply" | tail -1)"
  if [ -z "$cands" ] || [ "$cands" = "[]" ]; then echo "== ideas: the coordinator proposed none"; return 0; fi
  if ! picked="$(python3 -I "${DECISION_PY:-$HERE/decision.py}" pick-ideas <<<"$cands")"; then
    echo "== ideas: Gemini Decision unavailable, none opened"; return 0
  fi
  echo "== ideas picked: $(sed -n 1p <<<"$picked") ($(sed -n 2p <<<"$picked"))"
  for n in $(sed -n 1p <<<"$picked"); do
    [ "$n" != none ] || continue
    title="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])[int(sys.argv[2])]["title"])' "$cands" "$n")" || continue
    body="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])[int(sys.argv[2])].get("body") or "")' "$cands" "$n")" || continue
    body="$body

---
AI 先想了幾個構想，Gemini Decision 從中選出這一個（$(sed -n 2p <<<"$picked")）。
這是 AI 提的構想，維護者在這裡留言「核准」之後 pipeline 才會開始做；不要的話直接關掉這個 issue。"
    if [ "${DRY_RUN:-0}" = 1 ]; then echo "== ideas (dry run) would open: $title"; continue; fi
    "$GH_POST" issue create --title "[協調者][構想] $title" --body "$body" || echo "== ideas: posting '$title' failed"
  done
}
coordinate() { # <status> <pr_url> <title> — product-direction pass: corrections + next ideas as issues
  local rc=0 open_coord ideas_count waiting stamp="$STATE/$NAME.coordinated-on" health="$STATE/$NAME.health-on" cap="$MAX_OPEN_COORD_ISSUES"
  if [ "${DRY_RUN:-0}" != 1 ] && [ "$(cat "$stamp" 2>/dev/null)" = "$(date +%F)" ]; then
    COORD_NOTES="DIRECTION: (今天已經跑過協調者，省 token：每個 repo 每天一次)"; return 0
  fi
  if [ "${DRY_RUN:-0}" != 1 ]; then date +%F >"$stamp"; fi
  # health check: once a week per repository (owner 2026-12-19: the pipeline should find structural problems itself)
  HEALTH_CHECK=""
  if [ ! -e "$health" ] || [ -n "$(find "$health" -mtime +6 2>/dev/null)" ]; then
    HEALTH_CHECK="$(cat "$HERE/health-check.md")"; cap=$((cap + 2))
    if [ "${DRY_RUN:-0}" != 1 ]; then date +%F >"$health"; fi
  fi
  export HEALTH_CHECK
  # issue consolidation + feature brainstorm every IDEAS_EVERY_RUNS runs (owner 2026-12-20: Gemini Decision picks, the owner approves)
  IDEAS="" ideas_count="$STATE/$NAME.runs-since-ideas"
  if [ "$(cat "$ideas_count" 2>/dev/null || echo 0)" -ge "$IDEAS_EVERY_RUNS" ] && waiting="$(ideas_waiting)" \
    && [ "$(wc -w <<<"$waiting")" -lt "$MAX_WAITING_IDEAS" ]; then
    IDEAS="$(cat "$HERE/ideas.md")"
    if [ "${DRY_RUN:-0}" != 1 ]; then echo 0 >"$ideas_count"; fi
  fi
  export IDEAS
  export PR_STATUS="$1" PR_URL="${2:-(no PR)}" PR_TITLE="${3:-}"
  open_coord="$(gh issue list --state open --search "協調者 in:title" --json number -q length 2>/dev/null || echo "$MAX_OPEN_COORD_ISSUES")"
  if [ "$open_coord" -lt "$cap" ]; then COORD_CAN_OPEN=yes; else COORD_CAN_OPEN=no; fi
  export COORD_CAN_OPEN REVIEW_VERDICT REVIEW_TEXT
  apply_choice coord claude "$COORD_MODEL" "$COORD_EFFORT"
  run_stage coord coord 30m "$HERE/coordinator-prompt.md" "$LOGDIR/$NAME-$TS.coord.json" || rc=$?
  if [ "${PICK[coord]%% *}" = agy ]; then python3 -I "$HERE/coord_actions.py" "$LOGDIR/$NAME-$TS.coord.json" || true; fi
  if [ -n "$IDEAS" ]; then open_ideas; fi
  COORD_NOTES="$(result_of "$LOGDIR/$NAME-$TS.coord.json" | sed -n '/^DIRECTION:/,$p' | grep -v '^IDEAS_JSON:' || true)"
  [ -n "$COORD_NOTES" ] || COORD_NOTES="DIRECTION: (協調者沒有完成，rc=$rc)"
}

# 1. plan — from here on the run uses model quota, so it counts toward MAX_RUNS_PER_DAY
if [ "${DRY_RUN:-0}" != 1 ]; then
  echo $(($(cat "$RUNS_FILE" 2>/dev/null || echo 0) + 1)) >"$RUNS_FILE"
  echo $(($(cat "$STATE/$NAME.runs-since-ideas" 2>/dev/null || echo 0) + 1)) >"$STATE/$NAME.runs-since-ideas"
fi
NOTES="$(tail -n 150 "$HERE/notes/$NAME.md" 2>/dev/null || true)"
[ -n "$NOTES" ] || NOTES="(empty — no earlier runs recorded yet)"
export NOTES
# Open issues are planned first. When every open issue already names its cause and fix, plan at medium effort.
# Trial (user, 2026-12-07): keep it only if PR quality holds; the PR footer shows the effort. Since 2026-12-14
# (user) Gemini Decision 1 judges each non-[審查] issue (decision.py); without it, only all-[審查] means medium.
load_stage_choices
open_json="$(gh issue list --state open --limit 50 --json title,body 2>/dev/null || echo '[]')"
if ! stage_pinned plan && decided="$(python3 -I "${DECISION_PY:-$HERE/decision.py}" plan-effort <<<"$open_json")"; then
  PLAN_EFFORT="$(sed -n 1p <<<"$decided")"
  echo "== plan effort $PLAN_EFFORT: $(sed -n 2p <<<"$decided")"
else
  open_issues="$(python3 -c 'import json,sys; print("\n".join(i["title"] for i in json.load(sys.stdin)))' <<<"$open_json" 2>/dev/null || true)"
  if [ -n "$open_issues" ] && ! grep -qv '^\[審查\]' <<<"$open_issues"; then PLAN_EFFORT="medium"; fi
fi
# feature ideas wait for the owner's 「核准」; if GitHub cannot be read, skip all of them (fail closed)
IDEAS_WAITING="$(ideas_waiting)" || IDEAS_WAITING="every issue whose title starts with [協調者][構想]"
export IDEAS_WAITING="${IDEAS_WAITING:-none}"
rc=0
apply_choice plan claude "$PLAN_MODEL" "$PLAN_EFFORT"
run_stage plan plan 60m "$HERE/plan-prompt.md" "$LOGDIR/$NAME-$TS.plan.json" || rc=$?
plan_out="$(result_of "$LOGDIR/$NAME-$TS.plan.json")"
RUN_NOTES="$(sed -n '/^NOTES:/,/^\(DIFFICULTY\|NO_CHANGE\):/p' <<<"$plan_out" | sed '1d;/^\(DIFFICULTY\|NO_CHANGE\):/d' || true)"
DIFFICULTY="$(sed -n 's/^DIFFICULTY: *//p' <<<"$plan_out" | head -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]' || true)"
CODER_CHOICE="$(sed -n 's/^CODER: *//p' <<<"$plan_out" | head -1 | tr -d '[:space:]`' | tr '[:upper:]' '[:lower:]' || true)"
if ! pick_roles "$DIFFICULTY" "$CODER_CHOICE"; then
  why="$(sed -n 's/^NO_CHANGE: *//p' <<<"$plan_out" | head -1 || true)"
  if [ "$rc" -ne 0 ]; then summary error "" "planner exited with rc=$rc"; exit 0; fi
  if [ -z "$why" ]; then summary no_change "" "${plan_out:0:300}"; exit 0; fi # an unreadable reply is no verdict: it doesn't count
  # No coordinator here: its job includes proposing new work, so asking it now would keep the repo from converging.
  streak=$(($(cat "$STREAK_FILE" 2>/dev/null || echo 0) + 1)); echo "$streak" >"$STREAK_FILE"
  if [ "$streak" -ge "$CONVERGE_AFTER" ]; then
    date '+%F %H:%M' >"$CONVERGED_FILE"
    summary converged "" "收斂：規劃者連續 $streak 輪都沒找到值得開 PR 的事（最後一輪：$why）。之後跳過這個 repo；rm $CONVERGED_FILE 可恢復"
  else
    summary no_change "" "$why（連續第 $streak 輪沒事可做，$CONVERGE_AFTER 輪即收斂）"
    cooldown "20 minutes" # overrides no_change's 6 hours: the next run probes other modules soon
  fi
  exit 0
fi
rm -f "$STREAK_FILE" # the planner found work: the streak starts over
PLAN="$(sed '0,/^PLAN:/d' <<<"$plan_out" || true)"
apply_choice exec "${CODER[@]}" # a pinned coder overrides the planner's CODER: pick; the default tester stays the other family
if [ "${PICK[exec]%% *}" != "${CODER[0]}" ]; then pick_roles "$DIFFICULTY" "${PICK[exec]%% *}"; fi
read -ra CODER <<<"${PICK[exec]}"
apply_choice tester "${TESTER[@]}"
read -ra TESTER <<<"${PICK[tester]}"

# 2. execute
rc=0
run_stage exec exec 2h "$HERE/execute-prompt.md" "$LOGDIR/$NAME-$TS.exec.json" || rc=$?
read -ra CODER <<<"${PICK[exec]}" # the default, when the pinned coder could not start
if stage_pinned exec && ! stage_pinned tester && [ "${CODER[0]}" = "${TESTER[0]}" ]; then
  pick_roles "$DIFFICULTY" "${CODER[0]}" # the coder fell back to the tester's family: the default tester switches sides
  read -ra CODER <<<"${PICK[exec]}"; apply_choice tester "${TESTER[@]}"; read -ra TESTER <<<"${PICK[tester]}"
fi
result="$(result_of "$LOGDIR/$NAME-$TS.exec.json")"
models_line() { MODELS="規劃 $(label ${PICK[plan]}) → 實作 $(label "${CODER[@]}") → 測試 $(label "${TESTER[@]}")（難度 $DIFFICULTY）$STAGE_NOTES"; }
models_line; export MODELS
if grep -q '^NO_CHANGE:' <<<"$result"; then # its verdict wins over a commit it left behind (2026-12-05: one became PR #13)
  summary no_change "" "$(sed -n 's/^NO_CHANGE: *//p' <<<"$result" | head -1) · $MODELS"
  exit 0
fi
if [ "${CODER[0]}" = agy ]; then
  commit_leftovers "$(sed -n 's/^PR_TITLE: *//p' <<<"$result" | head -1 | grep . || echo 'feat: auto-improve change')"
fi

commits="$(git rev-list --count "origin/$BASE..HEAD")"
if [ "$commits" -eq 0 ]; then
  if [ "$rc" -ne 0 ]; then summary error "" "executor exited with rc=$rc · $MODELS"; else summary no_change "" "${result:0:300} · $MODELS"; fi
  exit 0
fi

# 2a. independent tests (user, 2026-12-05): the family that did not write the code writes tests for the plan. Only its
# test-file changes are kept. A red suite goes back once to the tester (its test may be wrong), then once to the coder,
# who may not touch those tests and may answer that a test is wrong instead (the PR and the reviewer then see why).
FLAKY="" # tests that failed a first run but passed the rerun on the same commit
run_suite() { # <log> — rerun once on failure: a failure that does not repeat is a flaky test, not proof the change is bad
  local log="$1" failed # (2026-12-03 a 3 s subprocess timeout in an untouched multi-agents test threw a good run away)
  if timeout 30m bash -c "$TEST_CMD" >"$log" 2>&1; then return 0; fi
  mv "$log" "${log%.txt}.first.txt"
  timeout 30m bash -c "$TEST_CMD" >"$log" 2>&1 || return 1
  failed="$(grep -E '^(FAIL|FAILED|ERROR):? ' "${log%.txt}.first.txt" | awk '$2 !~ /^\(/ {print $2}' | sort -u | paste -sd' ' || true)"
  FLAKY="${FLAKY:+$FLAKY }${failed:-see ${log%.txt}.first.txt}"
}
TEST_PATHS='(^|/)(tests?|__tests__)/|(^|/)test_[^/]*\.py$|_test\.(py|go)$|\.(test|spec)\.[cm]?[jt]sx?$'
keep_tester_tests() { # one commit with the tester's edits to test files; everything else it did is thrown away
  local msg="test: independent tests ($(label "${TESTER[@]}"))" kept dropped
  local -a files
  git reset -q --soft "$before_tester" # fold in anything it committed itself, and the previous round's commit
  git add -A
  kept="$(git -c core.quotepath=false diff --cached --name-only | grep -E "$TEST_PATHS" || true)"
  dropped="$(git -c core.quotepath=false diff --cached --name-only | grep -vE "$TEST_PATHS" || true)"
  git reset -q
  if [ -n "$kept" ]; then
    mapfile -t files <<<"$kept"
    git add -A -- "${files[@]}" # a formatting pre-commit hook may rewrite the files and fail the first attempt
    git commit -q -m "$msg" || { git add -A -- "${files[@]}" && git commit -q -m "$msg"; } || echo "== tester commit failed"
  fi
  echo "== tester kept: $(paste -sd' ' <<<"${kept:-(none)}") · dropped: $(paste -sd' ' <<<"${dropped:-(none)}")"
  git reset --hard --quiet HEAD && git clean -fdq
}
run_tester() { # <round>
  local rc=0 out
  run_stage tester tester 30m "$HERE/test-prompt.md" "$LOGDIR/$NAME-$TS.tester$1.json" || rc=$?
  read -ra TESTER <<<"${PICK[tester]}" # the default, when the pinned tester could not start
  out="$(result_of "$LOGDIR/$NAME-$TS.tester$1.json" | grep -m1 -E '^(TESTED|BUG):' || true)"
  TESTER_REPORT="${out:-測試者沒有完成（rc=$rc）}"
  keep_tester_tests
}
CHANGED_FILES="$(git -c core.quotepath=false diff --name-only "origin/$BASE...HEAD" | paste -sd' ')"
# || true: head exits at 40000 bytes, a longer diff then dies of SIGPIPE and pipefail ended the run (194 KB README-table diff, 2026-12-08)
CODE_DIFF="$(git diff "origin/$BASE...HEAD" | head -c 40000 || true)"
export CHANGED_FILES CODE_DIFF TEST_FEEDBACK="(first round: nothing has run yet)" TESTER_REPORT="" TESTER_FILES=""
TESTER_LOG="$LOGDIR/$NAME-$TS.tester-tests.txt"
before_tester="$(git rev-parse HEAD)"
run_tester 1
if [ "$(git rev-parse HEAD)" = "$before_tester" ]; then
  TESTER_REPORT="沒有留下測試（$TESTER_REPORT）"
elif ! run_suite "$TESTER_LOG"; then
  TEST_FEEDBACK="The full suite FAILED (twice) with your tests added. Tail of its output:
$(tail -c 6000 "$TESTER_LOG")"
  run_tester 2
  if [ "$(git rev-parse HEAD)" != "$before_tester" ] && ! run_suite "$TESTER_LOG"; then
    before_fix="$(git rev-parse HEAD)"
    mapfile -t tester_files < <(git -c core.quotepath=false diff --name-only "$before_tester..$before_fix")
    TESTER_FILES="${tester_files[*]}"
    TEST_FEEDBACK="$(tail -c 6000 "$TESTER_LOG")"
    run_stage exec fix 1h "$HERE/fix-prompt.md" "$LOGDIR/$NAME-$TS.fix.json" || true
    read -ra CODER <<<"${PICK[exec]}"
    fix_out="$(result_of "$LOGDIR/$NAME-$TS.fix.json")"
    if [ "${CODER[0]}" = agy ]; then # put the tester's files back as they were, then commit what agy left uncommitted
      git checkout -q "$before_fix" -- "${tester_files[@]}" 2>/dev/null || true
      commit_leftovers "fix: address the independent tests"
    fi
    if [ -n "$(git diff --name-only "$before_fix..HEAD" -- "${tester_files[@]}")" ]; then
      echo "== fix round edited the tester's tests; dropping its commits"
      git reset --hard --quiet "$before_fix"
    fi
    git reset --hard --quiet HEAD && git clean -fdq
    if grep -q '^TEST_WRONG:' <<<"$fix_out"; then
      git reset --hard --quiet "$before_tester"
      TESTER_REPORT+="；實作者認為測試寫錯，已撤下測試者的測試：$(sed -n 's/^TEST_WRONG: *//p' <<<"$fix_out" | head -1)"
    elif grep -q '^FIXED:' <<<"$fix_out"; then
      TESTER_REPORT+="；實作者據此修正：$(sed -n 's/^FIXED: *//p' <<<"$fix_out" | head -1)"
    fi
  fi
fi

# 2b. docs — CHANGELOG + Traditional Chinese manuals, humanized. Docs-only: a commit touching anything else is dropped.
export HUMANIZER="$(cat "$HUMANIZER_MD" 2>/dev/null || echo '(humanizer guidelines not found — write plainly and specifically)')"
before_docs="$(git rev-parse HEAD)"
apply_choice docs claude "$EXEC_MODEL" "$EXEC_EFFORT"
run_stage docs docs 30m "$HERE/docs-prompt.md" "$LOGDIR/$NAME-$TS.docs.json" || true
if [ "${PICK[docs]%% *}" = agy ]; then commit_leftovers "docs: update the changelog and manuals"; fi
if git -c core.quotepath=false diff --name-only "$before_docs..HEAD" | grep -qv '\.md$'; then
  echo "== docs step touched non-markdown files; dropping its commits"
  git reset --hard --quiet "$before_docs"
fi
# 2c. README translations: when README.md changed, Haiku brings the README_<lang>.md copies in line in the same PR
readme_translations() { ls README[_.][a-z][a-z].md README[_.][a-z][a-z]-*.md 2>/dev/null | paste -sd' ' || true; } # README_en.md or README.en.md
export README_TRANSLATIONS="$(readme_translations)"
if [ -n "$README_TRANSLATIONS" ] && ! git diff --quiet "origin/$BASE...HEAD" -- README.md; then
  before_tr="$(git rev-parse HEAD)"
  apply_choice translate claude "$TRANSLATE_MODEL" "$TRANSLATE_EFFORT"
  run_stage translate translate 20m "$HERE/translate-prompt.md" "$LOGDIR/$NAME-$TS.translate.json" || true
  if [ "${PICK[translate]%% *}" = agy ]; then commit_leftovers "docs: sync the README translations"; fi
  if git -c core.quotepath=false diff --name-only "$before_tr..HEAD" | grep -qvE '^README[_.][^/]*\.md$'; then
    echo "== translate step touched other files; dropping its commits"
    git reset --hard --quiet "$before_tr"
  fi
fi
git reset --hard --quiet HEAD && git clean -fdq # test exactly what the PR contains (keeps ignored copies/links)
models_line # with what the tester, docs and translate settings changed

# 3. independent check: never trust the agent's own "tests pass"
TESTLOG="$LOGDIR/$NAME-$TS.tests.txt"
if ! run_suite "$TESTLOG"; then
  summary tests_failed "" "agent commits failed the independent test run twice (see $TESTLOG) · 測試者：$TESTER_REPORT · $MODELS"
  exit 0
fi
if [ -n "$FLAKY" ]; then
  RUN_NOTES+=$'\n'"- Flaky test: a test run failed once and passed on a rerun of the same commit: $FLAKY. If it shows up again, make it deterministic."
fi
test_line="$(grep -E 'passed|failed|^OK|^FAILED|^Ran [0-9]+ tests' "$TESTLOG" | tail -2 | tr '\n' ' ' || true)"

title="$(sed -n 's/^PR_TITLE: *//p' <<<"$result" | head -1 || true)"
[ -n "$title" ] || title="$(git log -1 --format=%s)"
body="$(sed '0,/^PR_TITLE:/d' <<<"$result" || true)"
[ -n "$body" ] || body="$(git log --format='- %s' "origin/$BASE..HEAD")"
body+=$'\n\n---\n'"auto-improve \`$TS\` · $MODELS · 獨立測試：$test_line"
if [ -n "$FLAKY" ]; then body+=$'\n\n'"⚠️ 獨立測試第一次失敗、重跑才通過（不穩定的測試）：$FLAKY"; fi
body+=$'\n\n'"🧪 獨立測試者（$(label "${TESTER[@]}")）：$TESTER_REPORT"

# 4. auto-merge gate (user's choice 2026-12-03): merge without review only when all of these hold.
# Prints one reason per line; no output = safe to merge.
MAX_DIFF_LINES=300
CI_POLL_SECONDS="${CI_POLL_SECONDS:-30}"
ci_passed() { # <pr_url> — poll until no check is pending; only a check in the fail bucket is a failure
  # (`gh pr checks --watch` exits non-zero at once when the checks are not registered yet: PR #9 2026-12-03)
  local url="$1" rc out unsure=0
  for _ in $(seq 1 60); do # 60 polls x 30 s = 30 min
    rc=0; out="$(gh pr checks "$url" 2>&1)" || rc=$?
    case "$rc" in
      0) return 0 ;;
      8) unsure=0 ;; # still pending
      *)
        if grep -q $'\tfail\t' <<<"$out"; then return 1; fi
        unsure=$((unsure + 1)) # no checks registered yet, or an API hiccup
        [ "$unsure" -lt 10 ] || return 1
        ;;
    esac
    sleep "$CI_POLL_SECONDS"
  done
  return 1
}
automerge_blockers() { # [pr_url] — with a URL, also waits for the repo's own GitHub CI
  local url="${1:-}" changed
  # size counts production code only: the manuals are long the first time, and tests grow with the independent
  # tester (user, 2026-12-06: tests must not push a PR past the limit and skip the AI review); the review reads both
  changed="$(git -c core.quotepath=false diff --no-renames --numstat "origin/$BASE...HEAD" -- . ':(exclude)*.md' |
    TEST_PATHS="$TEST_PATHS" awk -F'\t' '$3 !~ ENVIRON["TEST_PATHS"] {s += $1 + $2} END {print s + 0}')"
  if [ "$changed" -gt "$MAX_DIFF_LINES" ]; then echo "程式 diff ${changed} 行（不含 .md 和測試檔），超過 ${MAX_DIFF_LINES}"; fi
  if ! git diff --name-only "origin/$BASE...HEAD" | grep -qx 'CHANGELOG.md'; then echo "沒有更新 CHANGELOG.md"; fi
  if [ ! -f docs/zh-TW/操作說明.md ] || [ ! -f docs/zh-TW/軟體手冊.md ]; then echo "缺少中文操作說明或軟體手冊（docs/zh-TW/）"; fi
  if [ -n "$README_TRANSLATIONS" ] && ! git diff --quiet "origin/$BASE...HEAD" -- README.md &&
    git diff --quiet "origin/$BASE...HEAD" -- $README_TRANSLATIONS; then
    echo "README.md 改了，但翻譯版（$README_TRANSLATIONS）沒有同步"
  fi
  # the change itself could be the race: a pass on rerun is enough to open the PR, not to merge it unseen
  if [ -n "$FLAKY" ]; then echo "獨立測試第一次失敗、重跑才通過：$FLAKY"; fi
  if git diff --diff-filter=D --name-only "origin/$BASE...HEAD" | grep -qE '(^|/)(tests?/|test_[^/]*$|[^/]*_test\.py$)'; then
    echo "刪除了測試檔"
  fi
  if git diff -U0 "origin/$BASE...HEAD" -- '*test*.py' |
    grep -qE '^\+[^+].*(mark\.skip(\(|$)|mark\.xfail|unittest\.skip\()'; then # unconditional only: a skip that fires here raises the skip count below
    echo "測試裡新增了 skip/xfail"
  fi
  python3 - "$BASELOG" "$TESTLOG" <<'EOF'
import re, sys
def counts(path):  # (tests actually executed, skipped) from a unittest or pytest summary
    text = open(path, errors="replace").read()
    if "no tests ran" in text:
        return 0, 0
    skips = re.findall(r"(\d+) skipped|skipped=(\d+)", text)
    skip = int(next(a or b for a, b in reversed(skips))) if skips else 0
    ran = re.findall(r"Ran (\d+) tests?", text)
    if ran:
        return int(ran[-1]) - skip, skip
    passed = re.findall(r"(\d+) passed", text)
    return (int(passed[-1]) if passed else None), skip
(before, sb), (after, sa) = counts(sys.argv[1]), counts(sys.argv[2])
if before is None or after is None:
    print("讀不到測試數量")
elif after < before or sa > sb:
    print(f"測試變少或 skip 變多（{before}→{after} 個，skip {sb}→{sa}）")
EOF
  if [ -n "$url" ] && ls .github/workflows/*.y*ml >/dev/null 2>&1; then
    if ! ci_passed "$url"; then echo "GitHub CI 沒有通過"; fi
  fi
}
one_line() { sed -z 's/\n$//; s/\n/；/g'; }

# 5. AI review (only when the mechanical gate passed — no point paying for a review that can't merge anyway)
ai_review() { # sets REVIEW_VERDICT (APPROVE|BLOCK) and REVIEW_TEXT
  local rc=0 out decided
  # Docs/tests-only or clearly low-risk diffs get a medium-effort review (user, 2026-12-14: Gemini Decision 1
  # judges the diff in decision.py); without Decision 1 the review stays at REVIEW_EFFORT.
  if ! stage_pinned review && decided="$(git diff "origin/$BASE...HEAD" | python3 -I "${DECISION_PY:-$HERE/decision.py}" review-effort)"; then
    REVIEW_EFFORT="$(sed -n 1p <<<"$decided")"
    echo "== review effort $REVIEW_EFFORT: $(sed -n 2p <<<"$decided")"
  fi
  apply_choice review claude "$REVIEW_MODEL" "$REVIEW_EFFORT"
  run_stage review review 30m "$HERE/review-prompt.md" "$LOGDIR/$NAME-$TS.review.json" || rc=$?
  read -r _ REVIEW_MODEL REVIEW_EFFORT <<<"${PICK[review]}" # the comment names the model that reviewed
  out="$(result_of "$LOGDIR/$NAME-$TS.review.json")"
  REVIEW_VERDICT="$(sed -n 's/^VERDICT: *//p' <<<"$out" | head -1 | tr -d '[:space:]' | tr '[:lower:]' '[:upper:]' || true)"
  REVIEW_TEXT="$(sed '0,/^VERDICT:/d' <<<"$out" | head -8 || true)"
  if [ "$rc" -ne 0 ] || [ "$REVIEW_VERDICT" != APPROVE ]; then
    REVIEW_VERDICT=BLOCK
    [ -n "$REVIEW_TEXT" ] || REVIEW_TEXT="AI 審查沒有完成（rc=$rc）"
  fi
}
review_gate() { # [pr_url] — appends the AI verdict to $blockers; posts the review on the PR when there is one
  [ -z "$blockers" ] || return 0
  ai_review
  if [ -n "${1:-}" ]; then
    local comment short who rc=0
    who="$REVIEW_MODEL / $REVIEW_EFFORT"; [ "$REVIEW_EFFORT" != - ] || who="agy $REVIEW_MODEL"
    comment="$(printf '### AI 審查（%s）：%s\n\n%s' "$who" "$REVIEW_VERDICT" "$REVIEW_TEXT")"
    "$GH_POST" pr comment "$1" --body "$comment" || rc=$?
    if [ "$rc" -eq 10 ] || [ "$rc" -eq 11 ]; then
      printf '%s\n' "$comment" >"$LOGDIR/$NAME-$TS.review-comment.md"
      short="$(printf '### AI 審查（%s）：%s\n\n留言內容被隱私檢查擋下，全文留在本機日誌。' "$who" "$REVIEW_VERDICT")"
      "$GH_POST" pr comment "$1" --body "$short" || true
    fi
  fi
  if [ "$REVIEW_VERDICT" != APPROVE ]; then blockers="AI 審查不通過：$(printf '%s\n' "$REVIEW_TEXT" | one_line)"; fi
}

# 5. publish: privacy check, push and PR creation all live inside gh-post (DRY_RUN=1 checks only)
PR_ERR="$LOGDIR/$NAME-$TS.gh-post.err"
rc=0
url="$("$GH_POST" pr create --base "$BASE" --head "$BRANCH" --title "$title" --body "$body" 2>"$PR_ERR")" || rc=$?
if [ -s "$PR_ERR" ]; then cat "$PR_ERR"; fi
if [ "$rc" -eq 10 ] || [ "$rc" -eq 11 ]; then
  KEEP_BRANCH=1
  reason="$(one_line <"$PR_ERR")"
  summary privacy_blocked "" "$title · 隱私檢查擋下（${reason:-rc=$rc}），沒有 push；本機分支 $BRANCH 留給 maintainer 檢查"
  exit 0
fi
if [ "$rc" -ne 0 ]; then
  KEEP_BRANCH=1 # a failed push must not delete the finished work
  reason="$(one_line <"$PR_ERR")"
  summary error "" "$title · gh-post failed (rc=$rc${reason:+: $reason})"
  exit "$rc"
fi

move_only() { # the title names MOVE_ONLY_ISSUE and no other issue, and the diff only moves code (move_only.py)
  [ -n "$MOVE_ONLY_ISSUE" ] && [ "$(grep -o '#[0-9]\+' <<<"$title" | sort -u)" = "#$MOVE_ONLY_ISSUE" ] &&
    git diff -M "origin/$BASE...HEAD" | python3 -I "$HERE/move_only.py"
}
if [ "$AUTO_MERGE" = 0 ] && move_only; then AUTO_MERGE=1; fi

if [ "${DRY_RUN:-0}" = 1 ]; then # smoke-test.sh: stop before anything leaves this machine
  printf '%s\n%s\n' "$title" "$body" >"$LOGDIR/$NAME-$TS.pr-preview.md"
  blockers="$(automerge_blockers | one_line)"
  review_gate
  if [ "$AUTO_MERGE" = 0 ]; then blockers="${blockers:+$blockers；}此 repo 設定為人工 merge"; fi
  if [ -n "$blockers" ]; then verdict="不自動 merge：$blockers"; else verdict="可自動 merge"; fi
  coordinate dry_run "" "$title"
  summary dry_run "" "$title · $MODELS · $verdict"
  exit 0
fi
blockers="$(automerge_blockers "$url" | one_line)"
review_gate "$url"
merge_pr() { # repos allow different methods (stockMCP: rebase only) — use the first one accepted
  gh pr merge "$1" --merge || gh pr merge "$1" --squash || gh pr merge "$1" --rebase
}
if [ "$AUTO_MERGE" = 0 ]; then blockers="${blockers:+$blockers；}此 repo 設定為人工 merge"; fi
if [ -z "$blockers" ] && merge_pr "$url"; then
  coordinate merged "$url" "$title"
  summary merged "$url" "$title · $MODELS"
else
  coordinate pr_created "$url" "$title"
  summary pr_created "$url" "$title · $MODELS · 未自動 merge：${blockers:-gh pr merge 失敗}"
fi

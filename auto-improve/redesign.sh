#!/usr/bin/env bash
# redesign: one UI-overhaul PR per manual n8n trigger (owner, 2026-12-16). agy (Gemini Neon) works in a worktree
# with the Stitch MCP and the impeccable skill; this script then tests, privacy-checks, pushes and opens the PR.
# It never merges: a redesign always waits for the owner.
# Usage: redesign.sh <destiny-calculator|stockMCP>   (DRY_RUN=1 stops before anything leaves this machine)
set -euo pipefail
NODE_BINS="$(ls -d "$HOME"/.nvm/versions/node/*/bin 2>/dev/null | sort -rV | paste -sd: || true)"
export PATH="$HOME/.local/bin:${NODE_BINS:+$NODE_BINS:}/usr/local/bin:/usr/bin:/bin"
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN
HERE="$(cd "$(dirname "$0")" && pwd)"
export HINDSIGHT_CONFIG="$HERE/hindsight-off.json" TE_DISABLE=1 SESSION_MEMORY_DISABLED=1 # same as improve.sh: unattended runs stay out of all three

NAME="${1:-}"
COPY=() # gitignored files the tests need (copied, never linked)
case "$NAME" in
  destiny-calculator)
    REPO="$HOME/destiny-calculator"; COPY=(data) # ephemeris tables only; PLAN.md stays out
    TEST_CMD="$REPO/.venv/bin/python -m unittest discover -s tests"
    UI_NOTES="A Streamlit app (app.py, app_ui/) that computes Chinese destiny charts (八字 and related schools).
- Streamlit limits what you can change: page config and layout (st.columns, st.tabs, st.expander, st.container,
  st.sidebar), theme in .streamlit/config.toml (colours, font, radius), components and their order, copy, and
  small CSS through st.markdown(unsafe_allow_html=True) or st.html. Stitch returns HTML: translate its direction
  into those means; do not embed its HTML as the app.
- Users enter a birth date/time/place and read the resulting chart and interpretations. Traditional Chinese UI.
- You cannot open a browser here, so judge the result from the code and the Stitch screens." ;;
  stockMCP)
    REPO="$HOME/stockMCP"; COPY=(AGENTS.md)
    TEST_CMD="$REPO/.venv/bin/python -m pytest -q -p no:cacheprovider"
    UI_NOTES="A PySide (Qt Widgets) desktop app in gui/ (window.py, chart.py, analysis.py, ...); gui/theme.py builds
  the application-wide QSS (app.setStyleSheet).
- Change the look through QSS in gui/theme.py, layouts (QVBoxLayout/QGridLayout/QSplitter, spacing, margins),
  widget choice and order, fonts, icons that ship with Qt, and copy. Stitch returns HTML: translate its direction
  into QSS and Qt layouts; do not embed a web view.
- Screenshots work headless: QT_QPA_PLATFORM=offscreen with $REPO/.venv/bin/python, build a window with sample
  data, widget.grab().save(path). Take before/after shots into the scratch folder and give them to impeccable
  critique, and to Stitch (a screenshot is a valid Stitch input)." ;;
  *) echo '{"status":"error","detail":"usage: redesign.sh <destiny-calculator|stockMCP>"}'; exit 2 ;;
esac
ENGINE="${2:-agy}" # n8n picks the agent: agy (Gemini Neon) or claude (Opus, Max subscription)
case "$ENGINE" in
  agy)
    MODEL="${REDESIGN_MODEL:-gemini-4-neon-high}"
    IMPECCABLE_HOWTO="skill folder ~/.gemini/config/skills/impeccable: read its SKILL.md first, then the reference file of each command you use" ;;
  claude)
    MODEL="${REDESIGN_MODEL:-claude-opus-5-5}"; EFFORT=high # never xhigh or Fable (owner rule)
    IMPECCABLE_HOWTO="Skill tool, skill name impeccable:impeccable (pass the command and target as its argument, e.g. \"critique the results page\")" ;;
  *) echo '{"status":"error","detail":"usage: redesign.sh <destiny-calculator|stockMCP> [agy|claude]"}'; exit 2 ;;
esac
LIMIT="${REDESIGN_TIMEOUT:-90m}"

TS="$(date +%Y%m%d-%H%M%S)"
STATE="$HOME/.cache/auto-improve"
LOGDIR="$HERE/logs"
mkdir -p "$STATE" "$LOGDIR"
LOG="$LOGDIR/$NAME-redesign-$TS.log"
SHOTS_DIR="$LOGDIR/$NAME-redesign-$TS-shots"
BRANCH="redesign/$TS"
WT="$STATE/wt-$NAME-redesign-$TS"
LOGGING=0

exec 3>&1 >/dev/null 2>&1 # fd 3 = n8n's stdout, one JSON summary line
summary() { # <status> [pr_url] [detail]
  local logref="" line
  if [ "$LOGGING" = 1 ]; then logref="$LOG"; fi
  line="$(python3 -c 'import json,sys; k=("repo","status","pr_url","detail","log"); print(json.dumps(dict(zip(k,sys.argv[1:])),ensure_ascii=False))' \
    "$NAME" "$1" "${2:-}" "${3:-}" "$logref")"
  echo "$line" >&3
  if [ "$LOGGING" = 1 ]; then echo "== result $line"; fi
}
trap 'summary error "" "failed at line $LINENO (see log)"' ERR

if [ "${DRY_RUN:-0}" != 1 ] && [ -e "$HERE/PAUSE" ]; then summary skipped "" "paused — rm $HERE/PAUSE to resume"; exit 0; fi
exec 9>"$STATE/lock" # the auto-improve lock: never runs beside improve.sh, so agy/Claude quota is never spent in parallel
if ! flock -n 9; then summary skipped "" "an auto-improve or redesign run is in progress"; exit 0; fi

cd "$REPO"
git fetch --quiet origin
BASE="$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)"
PUBLIC_REPO=1
if [ "$(gh repo view --json visibility -q .visibility 2>/dev/null || true)" = PRIVATE ]; then PUBLIC_REPO=0; fi
export PUBLIC_REPO GH_POST="$HERE/gh-post"
open_redesign="$(gh pr list --state open --json headRefName -q '[.[] | select(.headRefName | startswith("redesign/"))] | length')"
if [ "${DRY_RUN:-0}" != 1 ] && [ "$open_redesign" -gt 0 ]; then summary skipped "" "a redesign PR is still open; review it first"; exit 0; fi

exec >>"$LOG" 2>&1
LOGGING=1
KEEP_BRANCH=0
cleanup() {
  git -C "$REPO" worktree remove --force "$WT" 2>/dev/null || true
  [ "$KEEP_BRANCH" = 1 ] || git -C "$REPO" branch -D "$BRANCH" 2>/dev/null || true
  # the worktree's codebase-memory index is useless once the worktree is gone (it grew to 3.5 GB by 2026-12-16)
  codebase-memory-mcp cli delete_project --project "$(sed 's|^/||; s|/|-|g' <<<"$WT")" >/dev/null 2>&1 || true
}
trap cleanup EXIT
git worktree add --quiet -b "$BRANCH" "$WT" "origin/$BASE"
for f in "${COPY[@]}"; do
  if [ -e "$REPO/$f" ] && [ ! -e "$WT/$f" ]; then cp -a "$REPO/$f" "$WT/$f"; fi
done
mkdir -p "$SHOTS_DIR"
cd "$WT"

echo "== baseline tests $(date -Is)"
if ! bash -c "$TEST_CMD"; then summary baseline_failed "" "tests fail on $BASE before any change"; exit 0; fi

export REPO_NAME="$NAME" UI_NOTES TEST_CMD TS SHOTS_DIR IMPECCABLE_HOWTO
prompt="$(python3 -c 'import os,string,sys; print(string.Template(open(sys.argv[1]).read()).safe_substitute(os.environ))' "$HERE/redesign-prompt.md")"
prompt="${prompt//"$HOME"\//"~/"}" # the agent copies paths into REDESIGN.md; a home path tripped the privacy scan (2026-12-16)
OUT="$LOGDIR/$NAME-redesign-$TS.$ENGINE.json"
echo "== $ENGINE $MODEL start $(date -Is)"
rc=0
if [ "$ENGINE" = agy ]; then
  AGY_DENY='{"permissions":{"deny":["command(git push)","command(gh)","command(curl)","command(wget)","command(ssh)","command(scp)","command(sudo)","command(docker)","command(agy)","command(claude)","command(codex)"]}}'
  timeout "$LIMIT" "${AGY_BIN:-agy}" -p "$prompt" --model "$MODEL" --dangerously-skip-permissions --disable-slash-commands \
    --settings "$AGY_DENY" --output-format json </dev/null >"$OUT" || rc=$?
else
  # impeccable stays on here (it is the point); context-mode and TokenEconomizer stay off as in improve.sh.
  # No Agent tool: subagents could pick other models (improve.sh denies it for the same reason).
  timeout "$LIMIT" "${CLAUDE_BIN:-claude}" -p "$prompt" --model "$MODEL" --effort "$EFFORT" --permission-mode acceptEdits \
    --output-format json --settings '{"enabledPlugins":{"context-mode@context-mode":false,"tokeneconomizer@tokeneconomizer":false}}' \
    --allowedTools Read Glob Grep Edit Write Bash TodoWrite Skill mcp__stitch \
    --disallowedTools Agent Workflow mcp__session-memory "Bash(git push:*)" "Bash(gh:*)" "Bash(curl:*)" "Bash(wget:*)" "Bash(ssh:*)" \
      "Bash(scp:*)" "Bash(sudo:*)" "Bash(docker:*)" "Bash(agy:*)" "Bash(claude:*)" "Bash(codex:*)" </dev/null >"$OUT" || rc=$?
fi
echo "== $ENGINE end $(date -Is) rc=$rc"
reply="$(python3 -c 'import json,sys
try: d=json.load(open(sys.argv[1])); print(d.get("response") or d.get("result") or "")
except Exception: print("")' "$OUT")"

if [ -n "$(git status --porcelain)" ]; then # work the agent left uncommitted is still part of the redesign
  git add -A && git commit --quiet -m "feat: redesign leftovers the agent did not commit"
fi
if [ "$(git rev-list --count "origin/$BASE..HEAD")" = 0 ]; then summary no_change "" "$ENGINE rc=$rc made no commit: ${reply:0:200}"; exit 0; fi

echo "== tests after redesign $(date -Is)"
if ! bash -c "$TEST_CMD"; then
  KEEP_BRANCH=1
  summary tests_failed "" "tests fail after the redesign; local branch $BRANCH kept for the owner"
  exit 0
fi

title="feat: redesign the $NAME UI ($MODEL + Stitch + impeccable)"
redesign_md="$(cat REDESIGN.md 2>/dev/null || echo '(the agent wrote no REDESIGN.md)')"
body="$(printf '%s\n\n---\n**%s final reply:** %s\n\nTests: pass (`%s`). Screenshots, if any, stay local: %s\n\n此 PR 由 redesign.sh 產生，**不會自動 merge**，等 owner 審。' \
  "$redesign_md" "$MODEL" "$reply" "$TEST_CMD" "$SHOTS_DIR")"

PR_ERR="$LOGDIR/$NAME-redesign-$TS.gh-post.err"
rc=0
url="$("$GH_POST" pr create --base "$BASE" --head "$BRANCH" --title "$title" --body "$body" 2>"$PR_ERR")" || rc=$?
if [ -s "$PR_ERR" ]; then cat "$PR_ERR"; fi
if [ "$rc" -eq 10 ] || [ "$rc" -eq 11 ]; then
  KEEP_BRANCH=1
  reason="$(sed -z 's/\n$//; s/\n/；/g' <"$PR_ERR")"
  summary privacy_blocked "" "隱私檢查擋下（${reason:-rc=$rc}），沒有 push；本機分支 $BRANCH 留給 owner 檢查"
  exit 0
fi
if [ "$rc" -ne 0 ]; then
  KEEP_BRANCH=1 # a failed push must not delete the finished work
  reason="$(sed -z 's/\n$//; s/\n/；/g' <"$PR_ERR")"
  summary error "" "gh-post failed (rc=$rc${reason:+: $reason})"
  exit "$rc"
fi

if [ "${DRY_RUN:-0}" = 1 ]; then
  printf '%s\n%s\n' "$title" "$body" >"$LOGDIR/$NAME-redesign-$TS.pr-preview.md"
  summary dry_run "" "$title"
  exit 0
fi
summary pr_opened "$url" "$title · never auto-merged"
